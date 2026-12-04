#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for the passband gain of the channel filters.

The RSSI calibration is measured on the SDR's samples, so the RSSI values are only right
if a channel keeps the level of a signal in it: a tone has to come out of either channel
filter at the level it went in.
"""

import math

from gnuradio import analog, blocks, filter, gr, gr_unittest
from gnuradio.filter import pfb

try:
    from gnuradio.wisun.multi_channel_receiver import channelizer_taps
    from gnuradio.wisun.single_channel_receiver import channel_filter_taps
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio.wisun.multi_channel_receiver import channelizer_taps
    from gnuradio.wisun.single_channel_receiver import channel_filter_taps

CHANNEL_SPACING = 200_000
AMPLITUDE = 0.1
N_SAMPLES = 200_000
# filter start-up, in output samples
SKIP = 2000


def power_db(samples):
    """Return the mean power in dB."""
    samples = samples[SKIP:]
    return 10 * math.log10(sum(abs(x) ** 2 for x in samples) / len(samples))


class qa_receiver_gain(gr_unittest.TestCase):
    """GNU Radio test case class."""

    def test_001_channelizer_keeps_the_level(self):
        """A tone a quarter channel off a channel's centre keeps its level, at any oversampling."""
        n_channels = 12
        sample_rate = n_channels * CHANNEL_SPACING
        for oversampling in (1, 2, 4):
            # channel 3 above the centre, and channel 2 below it, in the channelizer's output order
            for pfb_channel, offset in ((3, 3), (n_channels - 2, -2)):
                tb = gr.top_block()
                source = analog.sig_source_c(sample_rate, analog.GR_COS_WAVE,
                                             (offset + 0.25) * CHANNEL_SPACING, AMPLITUDE, 0)
                head = blocks.head(gr.sizeof_gr_complex, N_SAMPLES)
                channelizer = pfb.channelizer_ccf(n_channels, channelizer_taps(sample_rate, CHANNEL_SPACING),
                                                  oversampling, 100)
                tb.connect(source, head, channelizer)
                sink = blocks.vector_sink_c()
                for i in range(n_channels):
                    tb.connect((channelizer, i), sink if i == pfb_channel else blocks.null_sink(gr.sizeof_gr_complex))
                tb.run()
                self.assertAlmostEqual(power_db(sink.data()), 20 * math.log10(AMPLITUDE), delta=0.1)

    def test_002_single_channel_filter_keeps_the_level(self):
        """A tone a quarter channel off the centre keeps its level through the channel filter."""
        sample_rate = 2_400_000
        tb = gr.top_block()
        source = analog.sig_source_c(sample_rate, analog.GR_COS_WAVE, 0.25 * CHANNEL_SPACING, AMPLITUDE, 0)
        head = blocks.head(gr.sizeof_gr_complex, N_SAMPLES)
        low_pass_filter = filter.fir_filter_ccf(4, channel_filter_taps(sample_rate, CHANNEL_SPACING))
        sink = blocks.vector_sink_c()
        tb.connect(source, head, low_pass_filter, sink)
        tb.run()
        self.assertAlmostEqual(power_db(sink.data()), 20 * math.log10(AMPLITUDE), delta=0.1)


if __name__ == '__main__':
    gr_unittest.run(qa_receiver_gain)
