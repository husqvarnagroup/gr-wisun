#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for tag_based_dc_correction_ff block."""

import pmt
from gnuradio import blocks, gr, gr_unittest

try:
    from gnuradio.wisun import tag_based_dc_correction_ff
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio.wisun import tag_based_dc_correction_ff


def make_tag(key, value, offset, srcid=None):
    """Create a tag."""
    tag = gr.tag_t()
    tag.key = pmt.string_to_symbol(key)
    tag.value = pmt.to_pmt(value)
    tag.offset = offset
    if srcid is not None:
        tag.srcid = pmt.to_pmt(srcid)
    return tag


class qa_tag_based_dc_correction_ff(gr_unittest.TestCase):
    """Tests for tag based DC offset correction block."""

    def setUp(self):
        """Set up top block."""
        self.tb = gr.top_block()

    def tearDown(self):
        """Teardown."""
        self.tb = None

    def test_001_tag_based_dc_correction(self):
        """Test with two signal bursts."""
        src_data = tuple(
            10 * [100] +
            5 * [7, 9] +
            10 * [-100] +
            5 * [-1.5, 0.5] +
            [0]
        )

        expected_result = (
            10 * [100] +
            2 * [7, 9] +
            3 * [-1, 1] +
            10 * [-100] +
            2 * [-1.5, 0.5] +
            3 * [-1, 1] +
            [0]
        )

        # set up fg
        src = blocks.vector_source_f(src_data,
                                     tags=(make_tag("sob", 0, 10),
                                           make_tag("eob", 0, 20),
                                           make_tag("sob", 0, 30),
                                           make_tag("eob", 0, 40)))
        blk = tag_based_dc_correction_ff("sob", "eob", 4)
        dst = blocks.vector_sink_f()
        self.tb.connect(src, blk)
        self.tb.connect(blk, dst)
        self.tb.run()
        # check data
        result_data = dst.data()
        self.assertEqual(len(result_data), len(expected_result))
        self.assertFloatTuplesAlmostEqual(result_data, expected_result)
        # check tags
        self.assertEqual(len(dst.tags()), 6)
        tags = dst.tags()
        # for tag in tags:
        #     print(f"tag {tag.key} for sample {tag.offset}: {tag.value}")
        corr_start_tags = [t for t in tags if str(t.key) == "dc_correction_correction_start"]
        assert len(corr_start_tags) == 2
        assert corr_start_tags[0].offset == 14
        assert pmt.to_float(corr_start_tags[0].value) == 8
        assert corr_start_tags[1].offset == 34
        assert pmt.to_float(corr_start_tags[1].value) == -0.5

    def test_002_a_start_tag_without_an_end_tag_restarts_estimation(self):
        """A new burst must be estimated afresh even if the previous one never ended.

        This block leaves its correcting state only on an end tag, so anything that stops
        those arriving - a squelch that has stopped closing because its noise floor estimate
        sits below the real one, say - would otherwise leave every following burst corrected
        by the offset of a burst long past, and so demodulated around the wrong threshold.
        """
        # two bursts with offsets of 8 and -0.5, and no end tag anywhere
        src_data = tuple(
            10 * [100] +
            5 * [7, 9] +
            10 * [-100] +
            5 * [-1.5, 0.5]
        )
        src = blocks.vector_source_f(src_data,
                                     tags=(make_tag("sob", 0, 10),
                                           make_tag("sob", 0, 30)))
        blk = tag_based_dc_correction_ff("sob", "eob", 4)
        dst = blocks.vector_sink_f()
        self.tb.connect(src, blk, dst)
        self.tb.run()

        corr_start_tags = [t for t in dst.tags()
                           if str(t.key) == "dc_correction_correction_start"]
        # the second burst must get an estimate of its own, rather than the first one's
        self.assertEqual(len(corr_start_tags), 2)
        self.assertEqual(corr_start_tags[0].offset, 14)
        self.assertAlmostEqual(pmt.to_float(corr_start_tags[0].value), 8)
        self.assertEqual(corr_start_tags[1].offset, 34)
        self.assertAlmostEqual(pmt.to_float(corr_start_tags[1].value), -0.5)
        # and the samples of the second burst must be corrected with its own offset
        self.assertFloatTuplesAlmostEqual(dst.data()[34:], 3 * [-1, 1])

    def run_two_bursts(self, blk):
        """Run two bursts with DC offsets of 8 and -0.5 through the block; return the output tags."""
        src_data = tuple(10 * [100] + 5 * [7, 9] + 10 * [-100] + 5 * [-1.5, 0.5] + [0])
        src = blocks.vector_source_f(src_data,
                                     tags=(make_tag("sob", 0, 10), make_tag("eob", 0, 20),
                                           make_tag("sob", 0, 30), make_tag("eob", 0, 40)))
        dst = blocks.vector_sink_f()
        self.tb.connect(src, blk, dst)
        self.tb.run()
        return dst.tags()

    def test_003_frequency_offset_in_ppm(self):
        """With a scale, each burst gets its frequency offset in ppm: offset * scale + correction."""
        tags = self.run_two_bursts(tag_based_dc_correction_ff("sob", "eob", 4, 2.0, 0.5))
        ppm_tags = [t for t in tags if str(t.key) == "frequency-offset-ppm"]
        self.assertEqual([t.offset for t in ppm_tags], [14, 34])
        self.assertFloatTuplesAlmostEqual([pmt.to_double(t.value) for t in ppm_tags], [16.5, -0.5])

    def test_004_no_frequency_offset_without_scale(self):
        """Without a scale, as by default, no frequency offset tag is added."""
        tags = self.run_two_bursts(tag_based_dc_correction_ff("sob", "eob", 4))
        self.assertFalse([t for t in tags if str(t.key) == "frequency-offset-ppm"])

    def test_005_set_ppm_correction(self):
        """A correction set later applies to the bursts estimated after it."""
        blk = tag_based_dc_correction_ff("sob", "eob", 4, 2.0)
        blk.set_ppm_correction(-3)
        tags = self.run_two_bursts(blk)
        ppm_tags = [t for t in tags if str(t.key) == "frequency-offset-ppm"]
        self.assertFloatTuplesAlmostEqual([pmt.to_double(t.value) for t in ppm_tags], [13, -4])

    def test_006_frequency_offset_refined_after_the_estimate(self):
        """With a refinement window, the tag comes after it and covers what the correction left.

        Each burst: 4 samples settling at a DC offset of 8, then 4 at 8.5. The DC offset
        estimate is 8; the refinement finds the remaining 0.5. A burst that ends before the
        refinement completes gets no tag.
        """
        src_data = tuple(10 * [100] + 2 * [7, 9] + 2 * [7.5, 9.5] + 2 * [7.5, 9.5] + 10 * [0] +
                         2 * [7, 9] + [7.5, 9.5] + 15 * [0])
        src = blocks.vector_source_f(src_data,
                                     tags=(make_tag("sob", 0, 10), make_tag("eob", 0, 22),
                                           make_tag("sob", 0, 32), make_tag("eob", 0, 38)))
        blk = tag_based_dc_correction_ff("sob", "eob", 4, 2.0, 0.5, 4)
        dst = blocks.vector_sink_f()
        self.tb.connect(src, blk, dst)
        self.tb.run()
        ppm_tags = [t for t in dst.tags() if str(t.key) == "frequency-offset-ppm"]
        self.assertEqual([t.offset for t in ppm_tags], [18])
        self.assertAlmostEqual(pmt.to_double(ppm_tags[0].value), 8.5 * 2.0 + 0.5)
        # the correction itself is still that of the DC offset estimate
        self.assertFloatTuplesAlmostEqual(dst.data()[14:18], 2 * [-0.5, 1.5])


if __name__ == '__main__':
    gr_unittest.run(qa_tag_based_dc_correction_ff)
