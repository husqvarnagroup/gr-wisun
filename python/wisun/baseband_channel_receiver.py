#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Hierarchical block to receive a single channel on baseband."""

import math

import pmt
from gnuradio import analog, blocks, digital, filter, gr, pdu, wisun
from gnuradio.wisun.parameters import SUN_FSK_SFD_CODED, SUN_FSK_SFD_UNCODED

RSSI_TAG_SYMBOLS = 20  # number of symbols to evaluate per RSSI-tag; should be < preamble length

# Number of symbols the DC correction estimates over. The estimate can only be applied
# once it is complete, so these symbols reach the slicer uncorrected: with an offset
# beyond the frequency deviation they slice to a constant and are lost to the sync word
# correlator, which needs 16 alternating symbols before the 16 of the sync word. The
# preamble is 64 symbols, so the window directly bounds the margin acquisition has.
#
# Measured against gr-wisun-test-suite over all five recordings: 20 symbols leaves 45 of
# the 64 usable where 30 leaves 35, and is equal or better on all three impairment axes
# (0.73 to 0.75 aggregated at 13 to 10 dB, 0.80 to 0.82 over the carrier offset sweep,
# 0.82 to 0.84 over the clock error sweep). It also ends a knife edge: at 30 symbols the
# first packet of a burst at 5 samples per symbol was decided by rounding noise, so the
# clean-sample tests failed about one run in six. Shorter windows are worse again - at 10
# symbols the estimate catches the squelch's rising edge and the same tests collapse.
DC_CORRECTION_SYMBOLS = 20

# Number of symbols after the DC correction's estimate over which the carrier frequency
# offset reported for a packet is measured. The DC correction has to estimate right at the
# start of the burst, where a transmitter's frequency is often still settling: on a
# gr-wisun-test-suite recording, the first 20 symbols read 2 to 10 ppm away from the rest
# of the preamble, whose symbols 20 to 50 give each device's offset to 0.01 ppm. 24 more
# symbols stay within a 64-symbol preamble with some margin for a late squelch.
FREQUENCY_OFFSET_SYMBOLS = 24

# Squelch threshold above the noise floor, in dB; the squelch closes 3 dB below it again.
# Below the threshold a burst is not received at all, however clean its bits, so the
# threshold sets the sensitivity: measured against gr-wisun-test-suite's noise sweeps, 14
# dB moves the point where packets start to be lost some 4 to 6 dB lower than 20 dB did.
# Much lower lets in more than bursts - at 6 dB, a clean coded recording already produces a
# frame that fails its check sequence.
SQUELCH_THRESHOLD_DB = 14

# Time constant of the squelch's power estimate, in symbols. It is set in symbols rather
# than samples because it decides how quickly the squelch closes after a burst: a frame and
# the acknowledgement that follows it are from different devices, whose carrier offsets
# can differ by more than the frequency deviation, so the squelch has to close in the gap
# between them for the DC correction to estimate the second one afresh. A fixed 100 samples
# took anywhere from 5 to 25 symbols depending on the rate the chain ran at, and at the
# multi-channel receiver's default 4 samples per symbol it merged acknowledgements into
# the frames before them. Measured on gr-wisun-test-suite's wideband recordings, 10 symbols
# receives every packet at that rate; 5 is too short and loses frames instead.
SQUELCH_TIME_CONSTANT_SYMBOLS = 10

# Limit on the discriminator output ahead of the post-detection filter, as a multiple of the
# frequency deviation of a modulation index of 1. A clipped or faded burst makes the phase
# jump, which the discriminator turns into a spike of up to pi; unfiltered, a spike only
# costs a bit if the symbol synchronizer happens to sample it, but the filter spreads it
# over a whole symbol. Twice the deviation of h = 1 leaves room for that signal plus a
# carrier offset of half the symbol rate; 1.5 times already clips the signal itself.
DISCRIMINATOR_LIMIT = 2

# Number of leading bits of a packet that data whitening does not cover: the SFD, plus the
# PHY header. For a coded packet the PHY header is the first interleaver block, twice as
# long on air, and it is the one part of the frame that is not whitened.
HEADER_BITS_UNCODED = 16 + 16
HEADER_BITS_CODED = 16 + 32


def frequency_offset_scale(sample_rate, carrier_frequency):
    """Return the ppm of carrier frequency offset per rad/sample at the discriminator output.

    The discriminator (gain 1) puts out the phase step per sample; a carrier offset of f Hz is
    a step of 2 pi f / sample_rate.
    """
    return sample_rate / (2 * math.pi * carrier_frequency) * 1e6


class baseband_channel_receiver(gr.hier_block2):
    """Block to receive Wi-SUN packets on a single baseband channel (i.e. already filtered and centered to 0 Hz)."""

    def __init__(self, samples_per_symbol, sfd=None, fec=False, gated_power_squelch=False, metadata=None,
                 outside_channel_mask=False, rssi_offset=0, ppm_scale=0):
        """Initialize block.

        Set `outside_channel_mask` for a channel the regulatory channel mask excludes, so that
        packets received on it are reported as a warning.

        `rssi_offset` [dB] is added to the RSSI values, which are dBFS without it; see
        `set_rssi_offset`.

        With `ppm_scale` (see `frequency_offset_scale`), each packet gets the carrier
        frequency offset of its burst as `packet-frequency-offset-ppm`; see
        `set_ppm_correction` and `set_max_frequency_offset_ppm`.

        If `fec` is set, packets are expected to be FEC-coded (Wi-SUN PHY type 1). A coded mode changes
        nothing below the bits, so the receive chain up to and including the bit slicer is the same; what
        differs is the SFD to correlate against, the span data whitening covers, and the decoding of the
        packet data. Note that a receiver locked to one SFD is deaf to the other.
        """
        gr.hier_block2.__init__(self,
                                "baseband_channel_receiver",
                                gr.io_signature(1, 1, gr.sizeof_gr_complex),  # Input signature
                                gr.io_signature(0, 0, 0))  # Output signature

        self._samples_per_symbol = samples_per_symbol
        self._fec = fec
        if sfd is None:
            sfd = SUN_FSK_SFD_CODED if fec else SUN_FSK_SFD_UNCODED
        self._sfd = sfd
        self._metadata = {} if metadata is None else metadata

        ##################################################
        # Blocks
        ##################################################
        squelch_alpha = 1 / (SQUELCH_TIME_CONSTANT_SYMBOLS * self._samples_per_symbol)
        if gated_power_squelch:
            self.power_squelch_block = wisun.gated_power_squelch_relative_cc(SQUELCH_THRESHOLD_DB, squelch_alpha, 1000)
        else:
            self.power_squelch_block = wisun.power_squelch_relative_cc(SQUELCH_THRESHOLD_DB, squelch_alpha)
        self.rssi_tag_block = wisun.rssi_tag_cc(self._samples_per_symbol * RSSI_TAG_SYMBOLS, rssi_offset)
        self.fm_demod_block = analog.quadrature_demod_cf(1)
        # Post-detection filter: a moving average over one symbol, i.e. integrate and dump
        # with the dump left to the symbol synchronizer. Measured against
        # gr-wisun-test-suite's noise sweeps, it receives packets 1 to 3 dB further down.
        limit = DISCRIMINATOR_LIMIT * math.pi / self._samples_per_symbol
        self.limiter_block = analog.rail_ff(-limit, limit)
        self.post_detection_filter_block = filter.fir_filter_fff(
            1, [1 / self._samples_per_symbol] * self._samples_per_symbol)
        self.dc_correction_block = wisun.tag_based_dc_correction_ff('squelch_sob', 'squelch_eob',
                                                                    self._samples_per_symbol * DC_CORRECTION_SYMBOLS,
                                                                    ppm_scale, 0,
                                                                    self._samples_per_symbol * FREQUENCY_OFFSET_SYMBOLS)
        self.agc_block = analog.agc_ff(1e-4, 1.0, 1.0, 1.5)
        # starts the symbol synchronizer on the timing of each preamble, right where the
        # burst starts: the estimate is not affected by the carrier offset the DC correction
        # has yet to remove, and a reset any later breaks a run of preamble symbols the
        # correlator is already counting. Left to itself, the loop can sit on the zero
        # crossings of the preamble until the data arrives.
        self.preamble_timing_block = wisun.preamble_timing_estimator_ff('squelch_sob', self._samples_per_symbol)
        # loop bandwidth and damping, measured against gr-wisun-test-suite's SNR,
        # carrier-offset and clock-error sweeps rather than taken from a textbook: 0.18/1.0
        # beat the previous 0.045/1 in aggregate on all three, on a plateau spanning
        # loop_bw 0.15 to 0.25, and recovers a clock-error point that collapsed entirely
        self.symbol_sync_block = digital.symbol_sync_ff(
            digital.TED_ZERO_CROSSING,
            self._samples_per_symbol,
            0.18,
            1.0,
            1.0,
            0.05,  # maximum deviation
            1,
            digital.constellation_bpsk().base(),
            digital.IR_MMSE_8TAP,
            128,
            [])
        self.binary_slicer_block = digital.binary_slicer_fb()
        self.correlate_sync_word_block = wisun.correlate_sync_word_bb(self._sfd, self._fec)
        self.packet_data_gate_block = wisun.packet_data_gate_bb('wisun-packet')
        self.data_whitening_block = wisun.data_whitening_bb(
            'wisun-packet', HEADER_BITS_CODED if self._fec else HEADER_BITS_UNCODED)
        self.unpacked_to_packed_block = blocks.unpacked_to_packed_bb(1, gr.GR_LSB_FIRST)
        self.tagged_stream_to_pdu_block = pdu.tagged_stream_to_pdu(gr.types.byte_t, 'wisun-packet')
        # both branches validate the frame check sequence before metadata tagging;
        # the coded one as a side effect of decoding, the uncoded one as its only job
        self.fcs_block = wisun.pdu_fec_decode() if self._fec else wisun.pdu_fcs_check()
        self.metadata_blocks = []

        for key in self._metadata:
            value = self._metadata[key]
            pmt_key = pmt.string_to_symbol(key)
            pmt_value = pmt.from_long(value)
            block = pdu.pdu_set(pmt_key, pmt_value)
            self.metadata_blocks.append(block)

        self.correlate_sync_word_block.set_outside_channel_mask(outside_channel_mask)

        # if available, provide channel information to blocks
        # (this is only relevant for logging)
        if metadata is not None and 'packet-channel-number' in metadata:
            channel = metadata['packet-channel-number']
            self.correlate_sync_word_block.set_channel(channel)
            self.packet_data_gate_block.set_channel(channel)
            self.power_squelch_block.set_channel(channel)

        ##################################################
        # Connections
        ##################################################
        self.connect((self, 0), (self.power_squelch_block, 0))
        self.connect((self.power_squelch_block, 0), (self.rssi_tag_block, 0))
        self.connect((self.rssi_tag_block, 0), (self.fm_demod_block, 0))
        self.connect((self.fm_demod_block, 0), (self.limiter_block, 0))
        self.connect((self.limiter_block, 0), (self.post_detection_filter_block, 0))
        self.connect((self.post_detection_filter_block, 0), (self.dc_correction_block, 0))
        self.connect((self.dc_correction_block, 0), (self.agc_block, 0))
        self.connect((self.agc_block, 0), (self.preamble_timing_block, 0))
        self.connect((self.preamble_timing_block, 0), (self.symbol_sync_block, 0))
        self.connect((self.symbol_sync_block, 0), (self.binary_slicer_block, 0))
        self.connect((self.binary_slicer_block, 0), (self.correlate_sync_word_block, 0))
        self.connect((self.correlate_sync_word_block, 0), (self.packet_data_gate_block, 0))
        self.connect((self.packet_data_gate_block, 0), (self.data_whitening_block, 0))
        self.connect((self.data_whitening_block, 0), (self.unpacked_to_packed_block, 0))
        self.connect((self.unpacked_to_packed_block, 0), (self.tagged_stream_to_pdu_block, 0))
        self.message_port_register_hier_out('pdus')
        # FEC decoding and FCS checking happen per packet in the message domain, which
        # keeps them off the path that acquires the next packet
        message_blocks = [self.fcs_block, *self.metadata_blocks]
        previous_block = self.tagged_stream_to_pdu_block
        for block in message_blocks:
            self.msg_connect((previous_block, 'pdus'), (block, 'pdus'))
            previous_block = block
        self.msg_connect((previous_block, 'pdus'), (self, 'pdus'))

    def set_rssi_offset(self, offset):
        """Set the offset [dB] added to the RSSI values, e.g. from an RSSI calibration."""
        self.rssi_tag_block.set_offset(offset)

    def set_ppm_correction(self, ppm_correction):
        """Set the correction [ppm] added to the frequency offsets, e.g. the receiver's own offset."""
        self.dc_correction_block.set_ppm_correction(ppm_correction)

    def set_max_frequency_offset_ppm(self, max_frequency_offset_ppm):
        """Report packets beyond this frequency offset [ppm] as a warning; 0: none."""
        self.packet_data_gate_block.set_max_frequency_offset_ppm(max_frequency_offset_ppm)
