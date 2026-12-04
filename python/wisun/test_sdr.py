#
# Copyright (c) 2026 Gardena GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pytest tests for the SDR settings and device identification in sdr.py."""

from .configuration import WiSunConfiguration
from .sdr import SdrSettings, match_device, multi_channel_layout, parse_device_args, single_channel_settings

# as gr-osmosdr's device discovery lists them
DEVICES = [
    "rtl=0,label='Realtek RTL2838UHIDIR SN: 00000001'",
    "rtl=1,label='Realtek RTL2838UHIDIR SN: 00000042'",
    "bladerf=0,label='Nuand bladeRF SN dd78...5db3'",
]


def radio_config(channels, channel_plan_id=33):
    """Return the radio configuration for EU channel plan 33 (or 32), PHY mode 1 or 3."""
    phy_mode_id = 3 if channel_plan_id == 33 else 1
    return WiSunConfiguration("EU", channel_plan_id, phy_mode_id, allowed_channels=channels).radio_configuration()


def test_single_channel_settings_tune_off_the_channel():
    """The single-channel sniffer tunes 300 kHz below its channel, at 2.4 MS/s."""
    settings = single_channel_settings(radio_config([7], channel_plan_id=32))
    assert settings == SdrSettings(863_100_000 + 7 * 100_000 - 300_000, 2_400_000, 0)


def test_multi_channel_layout_all_channels():
    """All 35 channels of EU plan 33: 36 channelizer channels, centred on channel 17."""
    layout = multi_channel_layout(radio_config([]))
    assert (layout.n_channels, layout.lowest, layout.middle, layout.highest) == (36, 0, 17, 35)
    assert layout.settings == SdrSettings(863_100_000 + 17 * 200_000, 36 * 200_000)


def test_multi_channel_layout_odd_count_extends_downwards():
    """Channels 3 to 5 plus the split one on top make 4 channels: an even count already."""
    layout = multi_channel_layout(radio_config([3, 4, 5]))
    assert (layout.n_channels, layout.lowest, layout.middle, layout.highest) == (4, 3, 4, 6)
    layout = multi_channel_layout(radio_config([3, 4]))
    assert (layout.n_channels, layout.lowest, layout.middle, layout.highest) == (4, 2, 3, 5)


def test_parse_device_args():
    """Quoted values may contain spaces and commas are separators."""
    assert parse_device_args("rtl=0,label='A B: C'") == [("rtl", "0"), ("label", "A B: C")]
    assert parse_device_args("") == []
    assert parse_device_args(None) == []


def test_match_device_default_is_the_first():
    """Without a device string osmosdr opens the first device."""
    assert match_device(None, DEVICES) == "Realtek RTL2838UHIDIR SN: 00000001"
    assert match_device("", DEVICES) == "Realtek RTL2838UHIDIR SN: 00000001"
    assert match_device(None, []) is None


def test_match_device_by_index_and_serial():
    """A driver key selects by index, or by a serial number the label contains."""
    assert match_device("rtl=1", DEVICES) == "Realtek RTL2838UHIDIR SN: 00000042"
    assert match_device("rtl=00000042", DEVICES) == "Realtek RTL2838UHIDIR SN: 00000042"
    assert match_device("bladerf=0,biastee=1", DEVICES) == "Nuand bladeRF SN dd78...5db3"


def test_match_device_unknown():
    """A device string that selects nothing listed gives no identity."""
    assert match_device("hackrf=0", DEVICES) is None
    assert match_device("rtl=7", DEVICES) is None


def test_match_device_without_label():
    """A device without label is identified by its arguments."""
    assert match_device("soapy=0", ["soapy=0,driver=lime"]) == "soapy=0,driver=lime"
