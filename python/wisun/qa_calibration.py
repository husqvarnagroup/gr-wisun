#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for the tone measurement of the RSSI calibration.

Here rather than with the other calibration tests in test_calibration.py, because it needs
numpy, which the Python tests run without.
"""

import math

import numpy as np
from gnuradio import gr_unittest

try:
    from gnuradio.wisun.calibration import measure_tone
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio.wisun.calibration import measure_tone

SAMPLE_RATE = 2_400_000
N = 1 << 16


def tone(frequency, level_dbfs, noise_dbfs=None, seed=1):
    """Return a complex tone at the given level, with white noise of the given total power."""
    t = np.arange(N)
    x = 10 ** (level_dbfs / 20) * np.exp(2j * np.pi * frequency / SAMPLE_RATE * t + 0.3j)
    if noise_dbfs is not None:
        rng = np.random.default_rng(seed)
        x = x + 10 ** (noise_dbfs / 20) / math.sqrt(2) * (rng.standard_normal(N) + 1j * rng.standard_normal(N))
    return x


class qa_calibration(gr_unittest.TestCase):
    """GNU Radio test case class."""

    def test_001_level_on_and_between_bins(self):
        """The level is the tone's mean |x|^2, wherever it falls between bins."""
        bin_width = SAMPLE_RATE / N
        for frequency in (50_000, 50_000 + bin_width / 2, -321_123.4):
            m = measure_tone(tone(frequency, -20), SAMPLE_RATE, frequency, 10_000)
            self.assertAlmostEqual(m.level, -20, delta=0.02)
            self.assertAlmostEqual(m.frequency, frequency, delta=bin_width)

    def test_002_level_and_snr_with_noise(self):
        """Noise barely affects the level of a strong tone; the SNR is reported."""
        m = measure_tone(tone(50_000, -40, noise_dbfs=-50), SAMPLE_RATE, 50_000, 10_000)
        self.assertAlmostEqual(m.level, -40, delta=0.1)
        # noise in the 11 tone bins: -50 dBFS spread over 2^16 bins, times 11
        expected_snr = -40 - (-50 - 10 * math.log10(N) + 10 * math.log10(11))
        self.assertAlmostEqual(m.snr, expected_snr, delta=1)

    def test_003_tone_below_noise(self):
        """Without a tone, the SNR is low."""
        m = measure_tone(tone(50_000, -150, noise_dbfs=-30), SAMPLE_RATE, 50_000, 10_000)
        self.assertLess(m.snr, 20)

    def test_004_only_searches_near_the_expected_offset(self):
        """A stronger tone outside the search range is ignored."""
        x = tone(50_000, -30) + tone(200_000, -10)
        m = measure_tone(x, SAMPLE_RATE, 50_000, 10_000)
        self.assertAlmostEqual(m.level, -30, delta=0.05)

    def test_005_dc_spike_is_ignored(self):
        """A DC offset near the search range is not taken for the tone."""
        x = tone(1_000, -40) + 0.1
        m = measure_tone(x, SAMPLE_RATE, 0, 2_000)
        self.assertAlmostEqual(m.level, -40, delta=0.1)

    def test_006_overload(self):
        """Overloaded above 0.7 per I/Q component."""
        self.assertFalse(measure_tone(tone(50_000, -6), SAMPLE_RATE, 50_000, 10_000).overloaded())
        self.assertTrue(measure_tone(tone(50_000, -2), SAMPLE_RATE, 50_000, 10_000).overloaded())

    def test_007_frequency_between_bins(self):
        """The tone frequency is interpolated between bins to well within a bin (37 Hz here)."""
        bin_width = SAMPLE_RATE / N
        for frequency in (50_000, 50_000 + bin_width * 0.25, 50_000 + bin_width / 2, -321_123.4):
            m = measure_tone(tone(frequency, -30, noise_dbfs=-60), SAMPLE_RATE, frequency, 10_000)
            self.assertAlmostEqual(m.frequency, frequency, delta=bin_width / 20)


if __name__ == '__main__':
    gr_unittest.run(qa_calibration)
