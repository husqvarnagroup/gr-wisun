#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""SDR settings and source setup shared by the sniffers and the RSSI calibration.

The calibration is only valid for the SDR settings it was measured with, so the calibration
application has to arrive at exactly the settings the sniffer will use; both take them from
here.

osmosdr is imported where it is needed rather than at the top, so that the settings can be
computed, and tested, without gr-osmosdr installed.
"""

import re
import sys
from collections import OrderedDict
from dataclasses import dataclass

# The single-channel sniffer tunes off the channel, so that the channel is clear of the DC
# spike and LO leakage at the centre of the sampled band.
SINGLE_CHANNEL_SAMPLE_RATE = 2_400_000
SINGLE_CHANNEL_RX_OFFSET_HZ = 300_000


@dataclass(frozen=True)
class SdrSettings:
    """Settings of the SDR hardware; bandwidth 0 leaves the input filter to the driver."""

    center_frequency: float
    sample_rate: float
    bandwidth: float = 0

    def info(self) -> OrderedDict:
        """Return the settings in human readable form."""
        return OrderedDict([
            ("Sample rate", f"{self.sample_rate / 1e6:.1f} MHz"),
            ("Frequency", f"{self.center_frequency / 1e6:.1f} MHz"),
            ("Bandwidth", "driver default" if self.bandwidth == 0 else f"{self.bandwidth / 1e6:.1f} MHz"),
        ])


def single_channel_settings(radio_config) -> SdrSettings:
    """Return the SDR settings of the single-channel sniffer for its (one) channel."""
    channel_frequency = radio_config.channel_frequency(radio_config.channels[0])
    return SdrSettings(channel_frequency - SINGLE_CHANNEL_RX_OFFSET_HZ, SINGLE_CHANNEL_SAMPLE_RATE)


@dataclass(frozen=True)
class MultiChannelLayout:
    """SDR settings of the multi-channel sniffer, with the channelizer layout they come from."""

    settings: SdrSettings
    n_channels: int
    lowest: int
    middle: int
    highest: int


def multi_channel_layout(radio_config) -> MultiChannelLayout:
    """Return sample rate, channel count & center frequency for the channels to receive.

    The strategy for this is as follows:
    - determine highest & lowest channel
    - add one channel at the top as channelizer will split one channel at the edge of the band
    - determine number of channels (highest - lowest + 1)
    - add one channel at the bottom if channel number is odd (we want an even number of channels)
    - use lower middle channel for center frequency as we always have a buffer at the top, but not at the bottom
    - calculate sample rate as number of channels * spacing

    See also https://wiki.gnuradio.org/index.php/Polyphase_Channelizer
    """
    highest = max(radio_config.channels)
    lowest = min(radio_config.channels)
    highest += 1
    n_channels = highest - lowest + 1
    if n_channels % 2 != 0:
        lowest -= 1
        n_channels += 1
    middle = int(lowest + n_channels / 2 - 1)
    settings = SdrSettings(radio_config.channel_frequency(middle), n_channels * radio_config.channel_spacing)
    return MultiChannelLayout(settings, n_channels, lowest, middle, highest)


def open_source(device_string, settings, gain):
    """Open the osmosdr source with the given settings and manual gain; return it."""
    import osmosdr

    source = osmosdr.source() if device_string is None else osmosdr.source(device_string)
    source.set_sample_rate(settings.sample_rate)
    source.set_center_freq(settings.center_frequency, 0)
    source.set_gain_mode(False, 0)
    source.set_gain(gain, 0)
    source.set_if_gain(0, 0)
    source.set_bb_gain(0, 0)
    source.set_bandwidth(settings.bandwidth, 0)
    return source


def parse_device_args(text):
    """Parse an osmosdr device string (`key=value,key='quoted value'`) into (key, value) pairs."""
    return [(key, value.strip("'")) for key, value in re.findall(r"([\w-]+)(?:=('[^']*'|[^,]*))?", text or "")]


def match_device(device_string, devices):
    """Return the label of the device the device string selects, out of osmosdr's device list.

    `devices` are the strings osmosdr's device discovery returns, e.g.
    `rtl=0,label='Realtek RTL2838UHIDIR SN: 00000001'`. Their label names the type and, for
    the common drivers, the serial number, which is what tells two SDRs of the same type apart.

    An empty device string makes osmosdr open the first device found; otherwise the first
    `key=value` pair selects a driver and a device, by index or by serial number. Returns
    None if no device matches.
    """
    entries = [parse_device_args(device) for device in devices]
    entries = [entry for entry in entries if entry]
    selected = None
    if not parse_device_args(device_string):
        selected = entries[0] if entries else None
    else:
        key, value = parse_device_args(device_string)[0]
        same_driver = [entry for entry in entries if entry[0][0] == key]
        exact = [entry for entry in same_driver if entry[0][1] == value]
        by_serial = [entry for entry in same_driver if value and value in dict(entry).get("label", "")]
        if exact or by_serial:
            selected = (exact or by_serial)[0]
    if selected is None:
        return None
    label = dict(selected).get("label")
    return label if label else ",".join(f"{key}={value}" for key, value in selected)


def device_identity(device_string):
    """Return the identity of the SDR the device string selects, for the RSSI calibration.

    This is the device label from osmosdr's device discovery. If no device matches, it falls
    back to the device string, with a warning: that does not tell two SDRs of the same type
    apart.
    """
    import osmosdr

    devices = [device.to_string() for device in osmosdr.device.find(osmosdr.device_t("nofake"))]
    label = match_device(device_string, devices)
    if label is None:
        label = f"device string '{device_string or ''}'"
        sys.stderr.write(f"WARNING: SDR not found in osmosdr's device list; identifying it by its {label}\n")
    return label
