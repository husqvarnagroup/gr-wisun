#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for packet_data_gate_bb block."""

import ctypes
import os
import tempfile

import pmt
from gnuradio import blocks, gr, gr_unittest

try:
    from gnuradio.wisun import packet_data_gate_bb
except ImportError:
    import os
    import sys
    dirname, filename = os.path.split(os.path.abspath(__file__))
    sys.path.append(os.path.join(dirname, "bindings"))
    from gnuradio.wisun import packet_data_gate_bb


def make_tag(key, value, offset, srcid=None):
    """Create a tag."""
    tag = gr.tag_t()
    tag.key = pmt.string_to_symbol(key)
    tag.value = pmt.to_pmt(value)
    tag.offset = offset
    if srcid is not None:
        tag.srcid = pmt.to_pmt(srcid)
    return tag


class qa_packet_data_gate_bb(gr_unittest.TestCase):
    """GNU Radio test case class."""

    def setUp(self):
        """Set up top block."""
        self.tb = gr.top_block()

    def tearDown(self):
        """Teardown."""
        self.tb = None

    def test_001_no_tag_no_data(self):
        """Test to ensure that non-packet data is not passed."""
        src_data = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
        # set up fg
        src = blocks.vector_source_b(src_data)
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk)
        self.tb.connect(blk, dst)
        self.tb.run()
        # check data
        self.assertEqual(len(dst.data()), 0)

    def test_002_one_packet_and_tags(self):
        """Test correct gating of one packet."""
        src_data = [
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
        ]
        expected_result = [
            2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7,
            8, 9, 0, 1, 2, 3, 4, 5
        ]
        # set up fg
        src = blocks.vector_source_b(src_data,
                                     tags=(
                                         make_tag("wisun-packet", 3, 2),
                                         make_tag("test", 123, 3),
                                         make_tag("test2", 321, 1)
                                     ))
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk)
        self.tb.connect(blk, dst)
        self.tb.run()
        # check data
        result_data = dst.data()
        self.assertEqual(len(result_data), 3 * 8)
        self.assertEqual(result_data, expected_result)
        # check tags
        self.assertEqual(len(dst.tags()), 2)
        length_tag = dst.tags()[0]
        self.assertEqual(str(length_tag.key), "wisun-packet")
        self.assertEqual(length_tag.offset, 0)
        self.assertEqual(int(str(length_tag.value)), 3)
        test_tag = dst.tags()[1]
        self.assertEqual(str(test_tag.key), "test")
        self.assertEqual(test_tag.offset, 1)
        self.assertEqual(int(str(test_tag.value)), 123)

    def test_003_two_packets(self):
        """Test correct gating of two packets."""
        src_data = [
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
            0, 1, 2, 3, 4, 5, 6, 7, 8, 9,
        ]
        expected_result = [
            2, 3, 4, 5, 6, 7, 8, 9, 0, 1, 2, 3, 4, 5, 6, 7,
            0, 1, 2, 3, 4, 5, 6, 7
        ]
        # set up fg
        src = blocks.vector_source_b(src_data,
                                     tags=(
                                         make_tag("wisun-packet", 2, 2),
                                         make_tag("wisun-packet", 1, 30)
                                     ))
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk)
        self.tb.connect(blk, dst)
        self.tb.run()
        # check data
        result_data = dst.data()
        self.assertEqual(len(result_data), 24)
        self.assertEqual(result_data, expected_result)
        # check tags
        self.assertEqual(len(dst.tags()), 2)
        tag1 = dst.tags()[0]
        self.assertEqual(str(tag1.key), "wisun-packet")
        self.assertEqual(tag1.offset, 0)
        self.assertEqual(int(str(tag1.value)), 2)
        tag2 = dst.tags()[1]
        self.assertEqual(str(tag2.key), "wisun-packet")
        self.assertEqual(tag2.offset, 16)
        self.assertEqual(int(str(tag2.value)), 1)

    def test_00x_large_packet_with_little_output_space(self):
        """A packet larger than the output space must come through intact, in order.

        The number of bits to pass on comes from the packet length and can be many thousands,
        while the output space available is whatever the downstream has left. The block used
        to copy the whole packet regardless of that, running past the end of the output
        buffer; copying only what fits means the rest must stay unconsumed for the next call.
        """
        packet_octets = 2000
        packet_bits = 8 * packet_octets
        # a recognisable pattern, so a duplicated or dropped stretch cannot go unnoticed
        payload = [(i % 2) for i in range(packet_bits)]
        src_data = tuple([0] * 10 + payload + [0] * 10)
        src = blocks.vector_source_b(src_data,
                                     tags=(make_tag("wisun-packet", packet_octets, 10),))
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk, dst)
        # only this block is throttled, so its input piles up far beyond its output space
        blk.set_max_noutput_items(16)
        self.tb.run()

        self.assertEqual(list(dst.data()), payload)

    def test_005_tags_after_2_pow_31_discarded_bits(self):
        """Test that tags still land on their packets once the discarded input outgrows an int.

        The gate discards nearly all of its input, so input and output counts drift apart by
        2**31 within hours of a live run.
        """
        repetition = 1 << 20
        packet_bits = 32
        repetitions = (1 << 31) // repetition + 50
        # vector_source repeats the tag with the data
        src = blocks.vector_source_b([1] * packet_bits + [0] * (repetition - packet_bits), True, 1,
                                     tags=(make_tag("wisun-packet", packet_bits // 8, 0),))
        head = blocks.head(gr.sizeof_char, repetitions * repetition)
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, head, blk, dst)
        self.tb.run()

        offsets = [tag.offset for tag in dst.tags() if pmt.symbol_to_string(tag.key) == "wisun-packet"]
        self.assertEqual(len(dst.data()), repetitions * packet_bits)
        self.assertEqual(offsets, [i * packet_bits for i in range(repetitions)])

    def test_006_next_packet_cuts_the_current_one_short(self):
        """Test that a packet starting inside the current one ends it, padded with zeros.

        A length field corrupted upwards must not swallow the packet that follows.
        """
        first = [1] * 16    # announced as 4 octets, only 2 of which arrive
        second = [1, 0] * 8
        src = blocks.vector_source_b([0] * 5 + first + second + [0] * 5,
                                     tags=(make_tag("wisun-packet", 4, 5),
                                           make_tag("wisun-packet", 2, 21)))
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk, dst)
        self.tb.run()

        self.assertEqual(list(dst.data()), first + [0] * 16 + second)
        tags = [(pmt.symbol_to_string(tag.key), tag.offset, pmt.to_python(tag.value)) for tag in dst.tags()]
        self.assertEqual(tags, [("wisun-packet", 0, 4), ("packet-truncated", 16, 16), ("wisun-packet", 32, 2)])

    def test_007_low_rssi_cuts_the_packet_short(self):
        """Test that the packet ends once the RSSI falls far below the packet's own.

        The rest is filled at once, without waiting for input that may never come.
        """
        packet = [1] * 24   # announced as 8 octets; the stream ends after 3
        src = blocks.vector_source_b([0] * 5 + packet,
                                     tags=(make_tag("wisun-packet", 8, 5),
                                           make_tag("rssi", -80.0, 6),
                                           make_tag("rssi", -40.0, 10),
                                           make_tag("rssi", -60.0, 15),     # within the threshold
                                           make_tag("rssi", -70.0, 20)))    # 30 dB down
        blk = packet_data_gate_bb("wisun-packet")
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk, dst)
        self.tb.run()

        self.assertEqual(list(dst.data()), [1] * 16 + [0] * 48)
        truncated = [(tag.offset, pmt.to_python(tag.value)) for tag in dst.tags()
                     if pmt.symbol_to_string(tag.key) == "packet-truncated"]
        self.assertEqual(truncated, [(15, 15)])


    def run_two_bursts(self, blk, frequency_offset=12.5):
        """Run two bursts, each with a 1-octet packet; only the first has a frequency offset tag.

        Return the output tags and what the block logged.
        """
        src = blocks.vector_source_b([0, 1] * 20,
                                     tags=(make_tag("squelch_sob", True, 0),
                                           make_tag("frequency-offset-ppm", frequency_offset, 1),
                                           make_tag("wisun-packet", 1, 2),
                                           make_tag("squelch_sob", True, 20),
                                           make_tag("wisun-packet", 1, 30)))
        dst = blocks.vector_sink_b()
        self.tb.connect(src, blk, dst)
        # the logger writes to stdout or stderr, as configured, through C stdio
        libc = ctypes.CDLL(None)
        with tempfile.TemporaryFile() as log:
            saved = [os.dup(fd) for fd in (1, 2)]
            for fd in (1, 2):
                os.dup2(log.fileno(), fd)
            try:
                self.tb.run()
            finally:
                libc.fflush(None)
                for fd, copy in zip((1, 2), saved, strict=True):
                    os.dup2(copy, fd)
                    os.close(copy)
            log.seek(0)
            logged = log.read().decode()
        return dst.tags(), logged

    def test_008_frequency_offset_of_the_burst(self):
        """A packet gets the frequency offset of its burst; a packet in a burst without one, none."""
        tags, _ = self.run_two_bursts(packet_data_gate_bb("wisun-packet"))
        offsets = [(t.offset, pmt.to_double(t.value)) for t in tags if str(t.key) == "packet-frequency-offset-ppm"]
        self.assertEqual(offsets, [(0, 12.5)])

    def test_009_frequency_offset_warning(self):
        """A packet beyond the maximum frequency offset is reported; none is without a maximum or below it."""
        blk = packet_data_gate_bb("wisun-packet")
        blk.set_channel(5)
        blk.set_max_frequency_offset_ppm(10)
        _, logged = self.run_two_bursts(blk, frequency_offset=-12.5)
        self.assertIn("packet with frequency offset -12.5 ppm (channel: 5)", logged)

        self.tb = gr.top_block()
        blk = packet_data_gate_bb("wisun-packet")
        blk.set_max_frequency_offset_ppm(20)
        _, logged = self.run_two_bursts(blk, frequency_offset=-12.5)
        self.assertNotIn("frequency offset", logged)

        self.tb = gr.top_block()
        _, logged = self.run_two_bursts(packet_data_gate_bb("wisun-packet"), frequency_offset=-12.5)
        self.assertNotIn("frequency offset", logged)

    def test_010_frequency_offset_used_once(self):
        """A second packet in the same burst gets no frequency offset: it may be another device's."""
        src = blocks.vector_source_b([0, 1] * 20,
                                     tags=(make_tag("squelch_sob", True, 0),
                                           make_tag("frequency-offset-ppm", 3.0, 1),
                                           make_tag("wisun-packet", 1, 2),
                                           make_tag("wisun-packet", 1, 20)))
        dst = blocks.vector_sink_b()
        self.tb.connect(src, packet_data_gate_bb("wisun-packet"), dst)
        self.tb.run()
        offsets = [(t.offset, pmt.to_double(t.value)) for t in dst.tags()
                   if str(t.key) == "packet-frequency-offset-ppm"]
        self.assertEqual(offsets, [(0, 3.0)])


if __name__ == '__main__':
    gr_unittest.run(qa_packet_data_gate_bb)
