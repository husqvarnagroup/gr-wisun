#!/usr/bin/env python
#
# Copyright 2026 GARDENA GmbH.
#
# SPDX-License-Identifier: GPL-3.0-or-later
#

"""Unit tests for the iq_recorder_c block."""

import os
import tempfile

import numpy as np
from gnuradio import blocks, gr, gr_unittest

try:
    from gnuradio.wisun.iq_recorder_c import iq_recorder_c
except ImportError:
    import sys
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    from iq_recorder_c import iq_recorder_c

N_SAMPLES = 100000


class qa_iq_recorder_c(gr_unittest.TestCase):
    """Unit tests for the iq_recorder_c block."""

    def setUp(self):
        """Set up a top block feeding a ramp into the recorder."""
        self.data = (np.arange(N_SAMPLES) * (1 + 1j)).astype(np.complex64)
        self.tb = gr.top_block()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmpdir.name, "recording.cfile")

    def tearDown(self):
        """Remove the recording."""
        self.tmpdir.cleanup()
        self.tb = None

    def run_flow_graph(self, recorder):
        """Run the ramp through the recorder."""
        self.tb.connect(blocks.vector_source_c(self.data.tolist()), recorder)
        self.tb.run()

    def recorded(self):
        """Return the recorded samples."""
        return np.fromfile(self.path, dtype=np.complex64)

    def test_001_record_everything(self):
        """A recording started before the flow graph holds every sample, closed by stop()."""
        recorder = iq_recorder_c()
        recorder.start_recording(self.path)
        self.run_flow_graph(recorder)
        self.assertFalse(recorder.is_recording())
        np.testing.assert_array_equal(self.recorded(), self.data)

    def test_002_buffer(self):
        """A recording started afterwards holds exactly the buffered last samples."""
        recorder = iq_recorder_c(buffer_samples=1234)
        self.run_flow_graph(recorder)
        recorder.start_recording(self.path)
        recorder.stop_recording()
        np.testing.assert_array_equal(self.recorded(), self.data[-1234:])

    def test_003_no_buffer(self):
        """Without a buffer, a recording started afterwards is empty."""
        recorder = iq_recorder_c()
        self.run_flow_graph(recorder)
        recorder.start_recording(self.path)
        recorder.stop_recording()
        self.assertEqual(len(self.recorded()), 0)


if __name__ == '__main__':
    gr_unittest.run(qa_iq_recorder_c)
