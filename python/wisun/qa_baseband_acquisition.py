#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Acquisition tests for the whole baseband chain, driven by modulated samples.

Unlike qa_uncoded_receive.py, which starts at the bit level, this feeds complex samples
through squelch, DC correction, AGC and symbol synchronization, so it covers what the
receiver has to get done inside the preamble before the sync word arrives.

The frames carry a carrier offset larger than the frequency deviation, which puts the
whole discriminator output on one side of zero. Until the DC estimate is applied the
slicer therefore reads a constant, and those symbols are lost to the sync word
correlator - which is what makes the length of the estimation window a limit on how
short a preamble the receiver can still acquire.
"""

import numpy as np
import pmt
from gnuradio import blocks, gr, gr_unittest

try:
    from gnuradio import wisun
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio import wisun
from gnuradio.wisun import fec
from gnuradio.wisun.baseband_channel_receiver import frequency_offset_scale
from gnuradio.wisun.parameters import SUN_FSK_SFD_UNCODED

# the lowest samples per symbol the receiver is used at, and the hardest to acquire in
SAMPLES_PER_SYMBOL = 5
# modulation index 0.5, i.e. a deviation of a quarter of the symbol rate, in rad/sample
DEVIATION = 2 * np.pi / (4 * SAMPLES_PER_SYMBOL)
# a carrier offset beyond the deviation: both symbols land on the same side of zero
CARRIER_OFFSET = 1.3 * DEVIATION
NOISE_AMPLITUDE = 0.01  # the level the squelch tracks as its noise floor
NOISE_SAMPLES = 4000


def frame_bits(psdu, preamble_octets):
    """Build an uncoded frame as it appears on air, with a preamble of the given length."""
    preamble = fec.octets_to_bits([fec.PREAMBLE_OCTET] * preamble_octets)
    sfd = fec.bits_msb_first(SUN_FSK_SFD_UNCODED, 16)
    phr = fec.bits_msb_first(fec.phr_value(len(psdu), whitened=True), 16)
    psdu_bits = fec.octets_to_bits(psdu)
    mask = fec.pn9_sequence(len(psdu_bits))
    return preamble + sfd + phr + [bit ^ m for bit, m in zip(psdu_bits, mask, strict=True)]


def noise(rng, n):
    """Return n samples of complex Gaussian noise at the level the squelch tracks."""
    return (rng.normal(0, NOISE_AMPLITUDE, n) + 1j * rng.normal(0, NOISE_AMPLITUDE, n)).astype(np.complex64)


def burst(bits, carrier_offset=CARRIER_OFFSET):
    """Modulate bits as 2-FSK at unit amplitude."""
    symbols = np.repeat([DEVIATION if bit else -DEVIATION for bit in bits], SAMPLES_PER_SYMBOL)
    return np.exp(1j * np.cumsum(symbols + carrier_offset)).astype(np.complex64)


def modulate(bits, carrier_offset=CARRIER_OFFSET, seed=1):
    """Modulate bits as 2-FSK, framed by noise so the squelch sees a burst."""
    rng = np.random.default_rng(seed)
    return np.concatenate([noise(rng, NOISE_SAMPLES), burst(bits, carrier_offset), noise(rng, NOISE_SAMPLES)])


class baseband_receiver(gr.top_block):
    """The whole baseband receive chain, fed from a vector of samples."""

    def __init__(self, samples, rssi_offset=0, ppm_scale=0):
        """Build the flow graph."""
        gr.top_block.__init__(self, "baseband_receiver")
        self.source = blocks.vector_source_c(samples.tolist())
        self.receiver = wisun.baseband_channel_receiver(SAMPLES_PER_SYMBOL, rssi_offset=rssi_offset,
                                                        ppm_scale=ppm_scale)
        self.sink = blocks.message_debug()

        self.connect(self.source, self.receiver)
        self.msg_connect((self.receiver, 'pdus'), (self.sink, 'store'))

    def packets(self):
        """Return the payload of every received packet."""
        return [bytes(pmt.u8vector_elements(pmt.cdr(self.sink.get_message(i))))
                for i in range(self.sink.num_messages())]

    def metadata(self, index, key):
        """Return a metadata value of the packet with the given index."""
        entry = pmt.dict_ref(pmt.car(self.sink.get_message(index)), pmt.string_to_symbol(key), pmt.PMT_NIL)
        return None if pmt.is_null(entry) else pmt.to_python(entry)


class qa_baseband_acquisition(gr_unittest.TestCase):
    """GNU Radio test case class."""

    def receive(self, payload, preamble_octets, carrier_offset=CARRIER_OFFSET):
        """Run a single frame through the chain and return it for inspection."""
        bits = frame_bits(fec.append_fcs(payload), preamble_octets)
        tb = baseband_receiver(modulate(bits, carrier_offset))
        tb.run()
        return tb

    def test_001_a_frame_with_a_five_octet_preamble_is_acquired(self):
        """40 preamble symbols must be enough to acquire a frame carrying a carrier offset.

        The estimation window takes the first symbols of the burst, and the correlator
        needs 16 alternating symbols plus the 16 sync word symbols after that, so a
        window of 30 symbols leaves this frame undetectable while 20 does not.
        """
        payload = bytes(range(40))
        tb = self.receive(payload, preamble_octets=5)

        packets = tb.packets()
        self.assertEqual(len(packets), 1)
        self.assertEqual(packets[0][4:], fec.append_fcs(payload))
        self.assertTrue(tb.metadata(0, 'wisun-fcs-valid'))

    def test_002_the_estimation_window_leaves_most_of_the_preamble(self):
        """A standard preamble must still be mostly usable once the estimate is applied.

        The run the correlator measures is what is left of the preamble after the window,
        so it puts a number on the margin the receiver acquires with: 45 of the 64 symbols
        here, against 35 with an estimation window of 30 symbols.
        """
        tb = self.receive(bytes(range(40)), preamble_octets=8)

        self.assertEqual(len(tb.packets()), 1)
        self.assertGreaterEqual(tb.metadata(0, 'wisun-preamble-length'), 40)

    def test_003_a_short_preamble_without_a_carrier_offset(self):
        """Without an offset the uncorrected symbols still slice correctly.

        The control for the two tests above: it is the offset, not the preamble length on
        its own, that makes the estimation window cost symbols.
        """
        payload = bytes(range(40))
        tb = self.receive(payload, preamble_octets=4, carrier_offset=0.0)

        packets = tb.packets()
        self.assertEqual(len(packets), 1)
        self.assertEqual(packets[0][4:], fec.append_fcs(payload))

    def test_003_an_acknowledgement_right_after_a_frame_is_received(self):
        """A second frame shortly after the first, from another device, must be received.

        The two carry opposite carrier offsets, as two devices with different crystals do,
        so the second is only received if the squelch closes in the gap and the DC
        correction estimates again. The gap is 100 symbols, the 1 ms turnaround time at
        100 ksym/s, and the bursts are 47 dB above the noise: a squelch time constant of 10
        symbols closes after some 80 symbols, while the earlier fixed 100 samples took some
        120 symbols at this rate.
        """
        rng = np.random.default_rng(1)
        frame, ack = fec.append_fcs(bytes(range(40))), fec.append_fcs(bytes(range(3)))
        amplitude = np.sqrt(2 * NOISE_AMPLITUDE ** 2 * 10 ** (47 / 10))
        samples = np.concatenate([noise(rng, NOISE_SAMPLES), amplitude * burst(frame_bits(frame, 8)),
                                  noise(rng, 100 * SAMPLES_PER_SYMBOL),
                                  amplitude * burst(frame_bits(ack, 8), -CARRIER_OFFSET), noise(rng, NOISE_SAMPLES)])
        tb = baseband_receiver(samples)
        tb.run()

        self.assertEqual([packet[4:] for packet in tb.packets()], [frame, ack])

    def test_004_a_weak_frame_opens_the_squelch(self):
        """A frame 16 dB above the noise in its bandwidth must be received.

        At that ratio the bits are still clean, and what decides whether the frame is
        received at all is whether the squelch opens. A threshold of 20 dB does not, since
        the noise floor estimate is a minimum, below the mean noise power. The noise is
        limited to the signal bandwidth (Carson's rule), as the channel filter ahead of
        this chain limits it, so that it does not reach the discriminator as clicks.
        """
        rng = np.random.default_rng(1)
        payload = bytes(range(40))
        cutoff = DEVIATION / (2 * np.pi) + 0.5 / SAMPLES_PER_SYMBOL  # one side, in cycles per sample
        n = np.arange(-31, 32)
        taps = 2 * cutoff * np.sinc(2 * cutoff * n) * np.hamming(len(n))
        silence = np.zeros(NOISE_SAMPLES, dtype=np.complex64)
        signal = np.concatenate([silence, burst(frame_bits(fec.append_fcs(payload), 8)), silence])
        band_noise = np.convolve(noise(rng, len(signal)), taps, mode="same").astype(np.complex64)
        amplitude = np.sqrt(np.mean(np.abs(band_noise) ** 2) * 10 ** (16 / 10))
        tb = baseband_receiver(amplitude * signal + band_noise)
        tb.run()

        self.assertEqual([packet[4:] for packet in tb.packets()], [fec.append_fcs(payload)])

    def test_005_every_burst_start_phase_acquires_the_preamble(self):
        """Wherever a burst starts within a symbol, the preamble must be acquired in full.

        Left to itself, the symbol synchronizer can settle on the zero crossings of the
        alternating preamble - the equilibrium of its timing error detector where the error
        is zero - and slice it as a constant until the data arrives. Which start phase does
        that depends on the loop, so the burst is shifted in half-sample steps across a
        whole symbol, and every shift must leave the correlator most of the preamble.
        """
        payload = bytes(range(40))
        # a few symbols past the frame, so that shifting does not cut into its last one
        bits = frame_bits(fec.append_fcs(payload), 8) + [0, 1] * 4
        symbols = np.repeat([DEVIATION if bit else -DEVIATION for bit in bits], SAMPLES_PER_SYMBOL)
        phase = np.cumsum(symbols + CARRIER_OFFSET)
        lengths = []
        for shift in np.arange(0, SAMPLES_PER_SYMBOL, 0.5):
            shifted = np.interp(np.arange(len(phase)) - shift, np.arange(len(phase)), phase)
            rng = np.random.default_rng(1)
            samples = np.concatenate([noise(rng, NOISE_SAMPLES), np.exp(1j * shifted).astype(np.complex64),
                                      noise(rng, NOISE_SAMPLES)])
            tb = baseband_receiver(samples)
            tb.run()
            self.assertEqual([packet[4:] for packet in tb.packets()], [fec.append_fcs(payload)], msg=f"shift {shift}")
            lengths.append(tb.metadata(0, 'wisun-preamble-length'))
        self.assertGreaterEqual(min(lengths), 40, msg=f"preamble lengths {lengths}")

    def test_006_packet_rssi_includes_the_offset(self):
        """The packet RSSI is the burst's level, 0 dBFS here, plus the RSSI offset of a calibration."""
        bits = frame_bits(fec.append_fcs(bytes(range(20))), preamble_octets=8)
        for offset in (0, -57.5):
            tb = baseband_receiver(modulate(bits), rssi_offset=offset)
            tb.run()
            self.assertEqual(len(tb.packets()), 1)
            self.assertAlmostEqual(tb.metadata(0, 'packet-rssi'), offset, delta=0.1)

    def test_007_packet_frequency_offset(self):
        """Each packet gets the carrier offset of its burst in ppm, plus the correction.

        The estimate covers the burst's first symbols, where the post-detection filter is
        still filling, which takes a few percent off it: within 5 % plus 0.2 ppm.
        """
        # 50 ksym/s at 868 MHz: the deviation of h = 0.5 is 14.4 ppm
        scale = frequency_offset_scale(SAMPLES_PER_SYMBOL * 50_000, 868e6)
        bits = frame_bits(fec.append_fcs(bytes(range(20))), preamble_octets=8)
        for factor in (-1.3, 0, 0.5, 1.3):
            expected = factor * DEVIATION * scale
            for correction in (0, 2.5):
                tb = baseband_receiver(modulate(bits, factor * DEVIATION), ppm_scale=scale)
                tb.receiver.set_ppm_correction(correction)
                tb.run()
                self.assertEqual(len(tb.packets()), 1)
                self.assertAlmostEqual(tb.metadata(0, 'packet-frequency-offset-ppm'), expected + correction,
                                       delta=0.05 * abs(expected) + 0.2)

    def test_008_no_frequency_offset_without_scale(self):
        """Without a scale, as by default, packets carry no frequency offset."""
        tb = self.receive(bytes(range(20)), preamble_octets=8)
        self.assertEqual(len(tb.packets()), 1)
        self.assertIsNone(tb.metadata(0, 'packet-frequency-offset-ppm'))


if __name__ == '__main__':
    gr_unittest.run(qa_baseband_acquisition)
