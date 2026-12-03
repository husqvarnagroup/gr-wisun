#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for the preamble_timing_estimator_ff block."""

import numpy as np
import pmt
from gnuradio import blocks, gr, gr_unittest

try:
    from gnuradio.wisun import preamble_timing_estimator_ff
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio.wisun import preamble_timing_estimator_ff

SAMPLES_PER_SYMBOL = 5
ESTIMATION_SYMBOLS = 16
GUARD_SYMBOLS = 4
DELAY = SAMPLES_PER_SYMBOL * (GUARD_SYMBOLS + ESTIMATION_SYMBOLS)
START = 50  # where the start tag goes
FIRST = START + GUARD_SYMBOLS * SAMPLES_PER_SYMBOL  # where the estimate starts


def make_tag(key, offset):
    """Create a tag without a value."""
    tag = gr.tag_t()
    tag.key = pmt.string_to_symbol(key)
    tag.value = pmt.PMT_NIL
    tag.offset = offset
    return tag


class qa_preamble_timing_estimator_ff(gr_unittest.TestCase):
    """GNU Radio test case class."""

    def run_block(self, data, tags):
        """Run data with the given tags through the block; return output and time_est tags."""
        tb = gr.top_block()
        src = blocks.vector_source_f(list(data), tags=tags)
        blk = preamble_timing_estimator_ff("start", SAMPLES_PER_SYMBOL, ESTIMATION_SYMBOLS, GUARD_SYMBOLS)
        dst = blocks.vector_sink_f()
        tb.connect(src, blk, dst)
        tb.run()
        time_est = [(tag.offset, pmt.to_double(tag.value)) for tag in dst.tags()
                    if pmt.symbol_to_string(tag.key) == "time_est"]
        return np.array(dst.data()), time_est

    def test_001_the_first_symbol_centre_is_tagged(self):
        """A symbol centre anywhere in the symbol must be found to a small fraction of a sample.

        The output is delayed by guard and estimation window, and the tag goes on the first
        symbol centre after the guard, as a whole sample plus the fraction to it - or on the
        next one, where the first falls exactly at the end of the guard.
        """
        n = np.arange(400)
        for centre in (0.0, 0.3, 1.5, 2.8, 4.6, 7.2):
            data = np.cos(np.pi * (n - centre) / SAMPLES_PER_SYMBOL)
            output, time_est = self.run_block(data, [make_tag("start", START)])

            np.testing.assert_allclose(output[DELAY:], data[:-DELAY], atol=1e-6)
            self.assertEqual(len(time_est), 1)
            offset, fraction = time_est[0]
            estimate = offset - DELAY + fraction
            self.assertTrue(FIRST <= estimate <= FIRST + SAMPLES_PER_SYMBOL, msg=f"centre {centre}")
            half = SAMPLES_PER_SYMBOL / 2
            error = (estimate - centre + half) % SAMPLES_PER_SYMBOL - half
            self.assertAlmostEqual(error, 0, delta=0.05, msg=f"centre {centre}")

    def test_002_a_carrier_offset_does_not_move_the_estimate(self):
        """The window spans whole periods of the preamble, so a constant offset drops out.

        Ahead of the DC correction, the carrier offset can be larger than the swing of the
        preamble; it must neither move the estimate nor make the window look like no preamble.
        """
        n = np.arange(400)
        data = -1.5 + np.cos(np.pi * (n - 2.2) / SAMPLES_PER_SYMBOL)
        _, time_est = self.run_block(data, [make_tag("start", START)])

        offset, fraction = time_est[0]
        self.assertAlmostEqual(offset - DELAY + fraction, FIRST + (2.2 - FIRST) % SAMPLES_PER_SYMBOL, delta=0.05)

    def test_003_nothing_is_tagged_without_a_start_tag(self):
        """Only a start tag triggers an estimate."""
        n = np.arange(400)
        _, time_est = self.run_block(np.cos(np.pi * n / SAMPLES_PER_SYMBOL), [])

        self.assertEqual(time_est, [])

    def test_004_random_symbols_are_not_taken_for_a_preamble(self):
        """Without an alternating signal in the window, the loop is left to acquire on its own."""
        rng = np.random.default_rng(1)
        data = np.repeat(rng.choice([-1.0, 1.0], 80), SAMPLES_PER_SYMBOL)
        _, time_est = self.run_block(data, [make_tag("start", START)])

        self.assertEqual(time_est, [])


if __name__ == '__main__':
    gr_unittest.run(qa_preamble_timing_estimator_ff)
