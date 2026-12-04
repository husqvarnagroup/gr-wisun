#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command line handling shared by the sniffer applications.

All four applications take the same receiver and output options, offer the same
`--list-*` options, write to the same kind of FIFO and are shut down the same way. This
holds the one copy of each of those, so that adding a regulatory domain or a PHY mode does
not mean editing four listings that have to agree.
"""

import os
import re
import signal
import stat
import sys

from .configuration import (
    InvalidWiSunChannelPlanException,
    InvalidWiSunParametersException,
    InvalidWiSunPhyModeException,
    InvalidWiSunPhyTypeException,
    InvalidWiSunRegulatoryDomainException,
    UnsupportedWiSunChannelException,
    UnsupportedWiSunPhyModeIdException,
    WiSunConfiguration,
)
from .parameters import (
    WISUN_CHANNEL_PLANS,
    WISUN_COUNTRY_CODES,
    WISUN_FREQUENCY_BANDS,
    WISUN_PHY_MODES_FSK,
    WISUN_PHY_TYPES,
)
from .util import tabular_pretty_print

# every way WiSunConfiguration can reject what was asked for
CONFIGURATION_EXCEPTIONS = (
    InvalidWiSunChannelPlanException,
    InvalidWiSunParametersException,
    InvalidWiSunPhyModeException,
    InvalidWiSunPhyTypeException,
    InvalidWiSunRegulatoryDomainException,
    UnsupportedWiSunChannelException,
    UnsupportedWiSunPhyModeIdException,
)


def add_device_argument(parser):
    """Add the option selecting the SDR."""
    parser.add_argument('--device', type=str, default=None,
                        help="OsmoSDR device string (leave empty if only one SDR connected)")


def add_input_attenuation_argument(parser):
    """Add the option giving the fixed attenuation ahead of the SDR input, for calibrated RSSI values."""
    parser.add_argument('--input-attenuation', type=float, default=0,
                        help="Fixed attenuation ahead of the SDR input [dB], e.g. an attenuator or cable loss")


def add_receiver_arguments(parser):
    """Add the SDR and output options every sniffer takes."""
    add_device_argument(parser)
    parser.add_argument('--gain', type=int, default=30, help="SDR hardware RX gain [dB]")
    add_input_attenuation_argument(parser)
    parser.add_argument('--max-frequency-offset', type=float, default=10,
                        help="Report packets beyond this carrier frequency offset [ppm] as a warning; 0: none")
    parser.add_argument('--dest-file', type=str, default="/tmp/gr-wisun-sniffer", help="Output file (FIFO)")


def add_mode_arguments(parser):
    """Add the options selecting one Wi-SUN mode.

    Not used by the multi-mode sniffer, which takes a list of modes instead.
    """
    parser.add_argument('-r', '--regulatory-domain', type=str, default="EU", help="Wi-SUN regulatory domain")
    parser.add_argument('-p', '--channel-plan', type=int, default=32, help="Wi-SUN channel plan ID")
    parser.add_argument('-t', '--phy-type', type=int, default=0, help="Wi-SUN PHY type")
    parser.add_argument('-m', '--phy-mode', type=int, default=1, help="Wi-SUN PHY mode")


def add_channel_argument(parser):
    """Add the option selecting the channel of the single-channel sniffer."""
    parser.add_argument('-c', '--channel', type=int, default=0, help="Wi-SUN channel to receive")


def add_channels_argument(parser):
    """Add the option selecting the channels of the multi-channel sniffers; see `parse_channels`."""
    parser.add_argument('-c', '--channels', type=str, default="",
                        help="Wi-SUN channels to receive; empty: all channels")


def parse_channels(text):
    """Parse a comma-separated channel list; an empty one means every channel."""
    return [] if len(text) == 0 else [int(channel) for channel in text.split(',')]


def add_multi_mode_arguments(parser):
    """Add the options of the multi-mode sniffer: SDR settings and modes; see `parse_mode`."""
    parser.add_argument('-s', '--sample-rate', type=float, default=8e6, help="SDR hardware sample rate [Hz]")
    parser.add_argument('-f', '--frequency', type=float, default=866.1e6, help="SDR hardware center frequency [Hz]")
    parser.add_argument('-r', '--regulatory-domain', type=str, default="EU", help="Wi-SUN regulatory domain")
    parser.add_argument('-m', '--mode', action='append', default=[],
                        help="Wi-SUN mode to receive (tuple with channel plan ID, PHY type, PHY mode). "
                        "Repeat argument for multiple modes.")


def parse_mode(mode, index, regulatory_domain, mask_channels_only):
    """Parse one `channel plan, PHY type, PHY mode` triple into a configuration."""
    if not re.match(r"^\d+,\d+,\d+$", mode):
        sys.stderr.write(f"Error: invalid mode '{mode}'\n")
        sys.stderr.write("Please specify mode as tuple of channel plan ID, PHY type, PHY mode, e.g. '32,0,1'.\n")
        sys.exit(1)
    channel_plan_id, phy_type, phy_mode = (int(x) for x in mode.split(','))
    return build_configuration(regulatory_domain=regulatory_domain,
                               channel_plan_id=channel_plan_id,
                               phy_mode_id=(phy_type << 4) + phy_mode,
                               mask_channels_only=mask_channels_only,
                               label=f" [{index}]")


def parse_modes(args):
    """Parse the modes of the multi-mode options into configurations; exit if there are none."""
    if len(args.mode) == 0:
        sys.stderr.write("Please specify at least one mode with '-m'.\n")
        sys.exit(1)
    return [parse_mode(mode, i, args.regulatory_domain, args.mask_channels_only) for i, mode in enumerate(args.mode)]


def add_oversampling_argument(parser):
    """Add the option choosing the channelizer's oversampling.

    Only the multi-channel applications take it; it is what sets the samples per symbol the
    channel receivers work at.
    """
    # imported here: it needs GNU Radio, which nothing else in this module does
    from .multi_channel_receiver import DEFAULT_OVERSAMPLING

    parser.add_argument('--oversampling', type=int, default=DEFAULT_OVERSAMPLING,
                        help="Channelizer oversampling; multiplies the samples per symbol the "
                             "channel receivers work at, and the CPU they need. Must divide the "
                             "number of channelizer channels")


def add_channel_mask_argument(parser):
    """Add the option restricting reception to the regulatory channel mask.

    Every application takes it, including the multi-mode sniffer, which does not use
    `add_mode_arguments`.
    """
    parser.add_argument('--mask-channels-only', action="store_true",
                        help="Receive only the channels the regulatory channel mask allows "
                             "(default: every channel of the channel plan)")


def add_list_arguments(parser):
    """Add the options that print a table of Wi-SUN parameters and exit."""
    parser.add_argument('--list-regulatory-domains', action="store_true",
                        help="List Wi-SUN regulatory domains & exit")
    parser.add_argument('--list-channel-plans', action="store_true",
                        help="List Wi-SUN channel plans & exit")
    parser.add_argument('--list-phy-types', action="store_true",
                        help="List Wi-SUN PHY types (first 4 bits of PHY mode ID) & exit")
    parser.add_argument('--list-phy-modes', action="store_true",
                        help="List Wi-SUN PHY modes for FSK (second 4 bits of PHY mode ID) & exit")


def handle_list_arguments(args):
    """Print whichever listing was asked for and exit; return if none was."""
    if args.list_regulatory_domains:
        for country in sorted(WISUN_COUNTRY_CODES.keys()):
            print(f"{country}: {WISUN_COUNTRY_CODES[country]}")
        sys.exit(0)

    if args.list_channel_plans:
        print("ID\tName\t\tFrequency band\t\tChannel spacing")
        print('-' * 80)
        for id_ in sorted(WISUN_CHANNEL_PLANS.keys()):
            name, spacing, _ = WISUN_CHANNEL_PLANS[id_]
            band = WISUN_FREQUENCY_BANDS[id_]
            print(f"{id_}\t{name}\t{band[0]:.1f} - {band[1]:.1f} MHz\t{spacing / 1000:.0f} kHz")
        sys.exit(0)

    if args.list_phy_types:
        for id_ in sorted(WISUN_PHY_TYPES.keys()):
            print(f"{id_}: {WISUN_PHY_TYPES[id_]}")
        sys.exit(0)

    if args.list_phy_modes:
        print("ID  Modulation  Symbol rate  Modulation Index")
        print("-" * 80)
        for id_ in sorted(WISUN_PHY_MODES_FSK.keys()):
            modulation, symbol_rate, modulation_index, _ = WISUN_PHY_MODES_FSK[id_]
            print(f"{id_}   {modulation}       {symbol_rate / 1000:3.0f} kbps     {modulation_index:.1f}")
        sys.exit(0)


def ensure_fifo(path):
    """Make sure the output path is a FIFO, creating it if it does not exist.

    Exits with an error if something else is already there, since writing packets into a
    regular file of that name is not what the caller asked for.
    """
    if os.path.exists(path):
        if not stat.S_ISFIFO(os.stat(path).st_mode):
            sys.stderr.write(f"ERROR: file '{path}' exists, but is not a FIFO\n")
            sys.exit(1)
    else:
        os.mkfifo(path)


def open_output(file_sink, path):
    """Point the file sink of a flow graph at the output file; for a FIFO, wait for its reader."""
    print(f"Waiting for a reader of '{path}' (e.g. wireshark -k -i {path}) ...", flush=True)
    file_sink.open(path)


def build_configuration(regulatory_domain, channel_plan_id, phy_mode_id, allowed_channels=None,
                        mask_channels_only=False, label=""):
    """Build a Wi-SUN configuration, reporting anything wrong with it and exiting.

    Returns the configuration. OFDM modes are rejected here: they parse and describe
    themselves perfectly well, but nothing in this module can receive them.

    `label` is appended to the headings of the printed tables, for the multi-mode sniffer
    which builds several configurations and has to say which is which.
    """
    try:
        config = WiSunConfiguration(regulatory_domain=regulatory_domain,
                                    channel_plan_id=channel_plan_id,
                                    phy_mode_id=phy_mode_id,
                                    allowed_channels=allowed_channels,
                                    mask_channels_only=mask_channels_only)
    except CONFIGURATION_EXCEPTIONS as e:
        sys.stderr.write(f"ERROR: {e}\n")
        sys.exit(1)

    print(f"WiSUN configuration{label}:")
    tabular_pretty_print(config.info())
    if config.channels_outside_mask():
        outside = ", ".join(str(channel) for channel in config.channels_outside_mask())
        sys.stderr.write(f"WARNING: receiving channels the regulatory channel mask excludes: {outside}\n"
                         "         (pass --mask-channels-only to skip them)\n")

    # before the radio configuration, which only FSK modes have
    if config.is_ofdm():
        sys.stderr.write("ERROR: OFDM modes are not (yet) supported.\n")
        sys.exit(1)

    print(f"Radio configuration{label}:")
    tabular_pretty_print(config.radio_configuration().info())

    return config


def calibration_correction(sdr_label, settings, source, frequencies, args, subcommand):
    """Look up the calibration for an opened SDR source and report it; return the correction.

    `frequencies` are the channel frequencies received; `subcommand` is that of
    gr-wisun-rssi-calibration for the sniffer, for the command shown when there is no
    calibration.
    """
    from .calibration import calibration_command, look_up_correction

    return look_up_correction(sdr_label, settings, source.get_bandwidth(0), frequencies, args.input_attenuation,
                              calibration_command(subcommand, args))


def run_until_interrupted(flow_graph, after_start=None):
    """Run a flow graph until Enter is pressed or a termination signal arrives.

    Without a terminal to press Enter on (stdin at end of file, as under nohup or systemd),
    only a signal or the flow graph finishing ends the run.

    `after_start` is called once the flow graph is running, for anything that can only be
    asked of a started graph.
    """
    def handle_signal(sig=None, frame=None):
        flow_graph.stop()
        flow_graph.wait()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    flow_graph.start()
    if after_start is not None:
        after_start()
    try:
        input('Press Enter to quit:\n')
    except EOFError:
        # wait() polls, so the signal handlers above still run
        flow_graph.wait()
    flow_graph.stop()
    flow_graph.wait()
