#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sink recording complex samples to a raw file on request, optionally starting in the past."""

import collections
import queue
import threading

import numpy as np
from gnuradio import gr


class iq_recorder_c(gr.sync_block):
    """Record complex samples to a raw file between start_recording() and stop_recording().

    With `buffer_samples` > 0, the last that many samples are kept in RAM while not
    recording, and a recording starts with them. A writer thread does the file I/O, so
    neither a slow disk nor flushing the buffer stalls the flow graph.
    """

    def __init__(self, buffer_samples=0):
        """Create the recorder, keeping `buffer_samples` samples of history (0: none)."""
        gr.sync_block.__init__(self, name="iq_recorder_c", in_sig=[np.complex64], out_sig=None)
        self._buffer_samples = int(buffer_samples)
        self._buffer = collections.deque()
        self._buffered = 0
        self._lock = threading.Lock()
        self._queue = None
        self._writer = None

    def work(self, input_items, output_items):
        """Queue the samples for writing while recording, otherwise keep them in the buffer."""
        with self._lock:
            if self._queue is not None:
                self._queue.put(input_items[0].copy())
            elif self._buffer_samples > 0:
                self._buffer.append(input_items[0].copy())
                self._buffered += len(self._buffer[-1])
                excess = self._buffered - self._buffer_samples
                while excess > 0 and excess >= len(self._buffer[0]):
                    excess -= len(self._buffer[0])
                    self._buffered -= len(self._buffer.popleft())
                if excess > 0:
                    self._buffer[0] = self._buffer[0][excess:]
                    self._buffered -= excess
        return len(input_items[0])

    def start_recording(self, path):
        """Start writing to `path`, beginning with the buffered samples."""
        self.stop_recording()
        file = open(path, 'wb')  # noqa: SIM115 - closed by the writer thread
        samples = queue.Queue()
        with self._lock:
            for chunk in self._buffer:
                samples.put(chunk)
            self._buffer.clear()
            self._buffered = 0
            self._queue = samples
        self._writer = threading.Thread(target=self._write, args=(file, samples), daemon=True)
        self._writer.start()

    def stop_recording(self):
        """Stop recording and wait until every queued sample is written; no-op if not recording."""
        with self._lock:
            samples, self._queue = self._queue, None
        if samples is not None:
            samples.put(None)
            self._writer.join()
            self._writer = None

    def is_recording(self):
        """Return whether a recording is in progress."""
        return self._queue is not None

    def stop(self):
        """Complete a running recording when the flow graph stops."""
        self.stop_recording()
        return True

    @staticmethod
    def _write(file, samples):
        with file:
            while (chunk := samples.get()) is not None:
                chunk.tofile(file)
