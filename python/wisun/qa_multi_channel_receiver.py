#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for the multi-channel receiver's channelizer arithmetic.

What matters here is the rate the per-channel receivers end up working at. Without
oversampling it is channel spacing over symbol rate, which is 2 samples per symbol for
every Wi-SUN FSK mode - too few for the chain, measured against recordings - so the
oversampling has to reach them.
"""

from gnuradio import gr, gr_unittest  # noqa: F401

try:
    from gnuradio import wisun
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio import wisun

CHANNEL_SPACING = 200_000
SYMBOL_RATE = 100_000
CHANNELS = 8
SAMPLE_RATE = CHANNELS * CHANNEL_SPACING
CHANNEL_0 = 863_100_000


def build(oversampling, channels=(0, 1)):
    """Build a receiver for a few channels, centred so that channel 0 is on the grid."""
    return wisun.multi_channel_receiver(SAMPLE_RATE,
                                        CHANNEL_0 + 2 * CHANNEL_SPACING,
                                        CHANNEL_0,
                                        CHANNEL_SPACING,
                                        SYMBOL_RATE,
                                        list(channels),
                                        fec=True,
                                        oversampling=oversampling)


class qa_multi_channel_receiver(gr_unittest.TestCase):
    """GNU Radio test case class."""

    def test_001_samples_per_symbol_without_oversampling(self):
        """Without oversampling the channel receivers get channel spacing over symbol rate."""
        receiver = build(oversampling=1)
        self.assertEqual(receiver.samples_per_symbol, CHANNEL_SPACING // SYMBOL_RATE)
        self.assertEqual(receiver.samples_per_symbol, 2)

    def test_002_oversampling_multiplies_samples_per_symbol(self):
        """Oversampling has to reach the channel receivers, which is the whole point of it."""
        for oversampling in (1, 2, 4):
            receiver = build(oversampling=oversampling)
            self.assertEqual(receiver.samples_per_symbol,
                             oversampling * CHANNEL_SPACING // SYMBOL_RATE)
            self.assertEqual(receiver.oversampling, oversampling)

    def test_003_the_default_oversamples(self):
        """The default must not leave the chain at 2 samples per symbol."""
        from gnuradio.wisun.multi_channel_receiver import DEFAULT_OVERSAMPLING
        receiver = build(oversampling=DEFAULT_OVERSAMPLING)
        self.assertGreater(receiver.samples_per_symbol, 2)

    def test_004_an_oversampling_the_channelizer_cannot_do_is_refused(self):
        """The channelizer accepts an oversampling of n_channels / i only."""
        with self.assertRaises(AssertionError):
            build(oversampling=3)  # 8 channels / 3 is not an integer

    def test_005_all_channels_share_one_pcapng_header_block(self):
        """One block writes the pcapng framing for every channel, and none without pcapng."""
        receiver = build(oversampling=1, channels=(0, 1, 2))
        self.assertIsNotNone(receiver.pcapng_header)
        receiver = wisun.multi_channel_receiver(SAMPLE_RATE, CHANNEL_0 + 2 * CHANNEL_SPACING, CHANNEL_0,
                                                CHANNEL_SPACING, SYMBOL_RATE, [0, 1], pcapng=False)
        self.assertIsNone(receiver.pcapng_header)

    def test_006_rssi_offsets_reach_every_channel_receiver(self):
        """Every active channel has a receiver whose RSSI offset can be set by Wi-SUN channel."""
        receiver = wisun.multi_channel_receiver(SAMPLE_RATE, CHANNEL_0 + 2 * CHANNEL_SPACING, CHANNEL_0,
                                                CHANNEL_SPACING, SYMBOL_RATE, [0, 1, 3],
                                                rssi_offsets={0: -10.0, 1: -11.0})
        self.assertEqual(set(receiver.channel_receivers), {0, 1, 3})
        offsets = {}
        for channel, channel_receiver in receiver.channel_receivers.items():
            channel_receiver.set_rssi_offset = lambda offset, channel=channel: offsets.__setitem__(channel, offset)
        receiver.set_rssi_offsets({0: -20.0, 3: -23.0})
        self.assertEqual(offsets, {0: -20.0, 1: 0, 3: -23.0})

    def test_007_frequency_offset_settings_reach_every_channel_receiver(self):
        """The ppm correction and the warning threshold apply to all channels."""
        receiver = build(oversampling=1, channels=(0, 1, 3))
        calls = []
        for channel, channel_receiver in receiver.channel_receivers.items():
            channel_receiver.set_ppm_correction = lambda ppm, channel=channel: calls.append(("corr", channel, ppm))
            channel_receiver.set_max_frequency_offset_ppm = \
                lambda ppm, channel=channel: calls.append(("max", channel, ppm))
        receiver.set_ppm_correction(0.4)
        receiver.set_max_frequency_offset_ppm(10)
        self.assertEqual(sorted(calls), sorted([("corr", c, 0.4) for c in (0, 1, 3)] +
                                               [("max", c, 10) for c in (0, 1, 3)]))


if __name__ == '__main__':
    gr_unittest.run(qa_multi_channel_receiver)
