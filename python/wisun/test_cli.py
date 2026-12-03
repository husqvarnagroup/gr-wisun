#
# Copyright (c) 2026 Gardena GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pytest tests for the command line handling in cli.py."""

import signal

from . import cli


class FakeFlowGraph:
    """Records the calls a flow graph receives."""

    def __init__(self):
        """Start with no calls."""
        self.calls = []

    def start(self):
        """Record start."""
        self.calls.append("start")

    def stop(self):
        """Record stop."""
        self.calls.append("stop")

    def wait(self):
        """Record wait."""
        self.calls.append("wait")


def test_run_until_interrupted_keeps_running_without_a_terminal(monkeypatch):
    """With stdin at end of file, the flow graph must be waited for rather than stopped."""
    def no_input(prompt):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_input)
    monkeypatch.setattr(signal, "signal", lambda sig, handler: None)
    flow_graph = FakeFlowGraph()

    cli.run_until_interrupted(flow_graph)

    assert flow_graph.calls == ["start", "wait", "stop", "wait"]


def test_run_until_interrupted_stops_on_enter(monkeypatch):
    """Pressing Enter stops the flow graph."""
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    monkeypatch.setattr(signal, "signal", lambda sig, handler: None)
    flow_graph = FakeFlowGraph()

    cli.run_until_interrupted(flow_graph)

    assert flow_graph.calls == ["start", "stop", "wait"]
