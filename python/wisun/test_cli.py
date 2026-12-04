#
# Copyright (c) 2026 Gardena GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pytest tests for the command line handling in cli.py."""

import signal

import pytest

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


def test_build_configuration_rejects_ofdm(capsys):
    """An OFDM mode must end in the error message rather than a traceback."""
    with pytest.raises(SystemExit) as exit_info:
        cli.build_configuration("EU", 33, 0x54)
    assert exit_info.value.code == 1
    assert "OFDM modes are not (yet) supported" in capsys.readouterr().err


def test_parse_channels():
    """Comma-separated channels; empty means all."""
    assert cli.parse_channels("") == []
    assert cli.parse_channels("3,4,12") == [3, 4, 12]


def test_parse_modes_needs_a_mode():
    """The multi-mode options without a mode are refused."""
    from argparse import Namespace
    with pytest.raises(SystemExit):
        cli.parse_modes(Namespace(mode=[], regulatory_domain="EU", mask_channels_only=False))


def test_parse_mode_rejects_malformed():
    """A mode is a triple of integers."""
    with pytest.raises(SystemExit):
        cli.parse_mode("33,0", 0, "EU", False)
