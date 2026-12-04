#
# Copyright (c) 2026 Gardena GmbH
# SPDX-License-Identifier: GPL-3.0-or-later

"""Flow graph receiving several Wi-SUN channels from an SDR.

This is the part the plain and the GUI multi-channel sniffer applications have in common,
which is everything except the plots.

Note that this module opens an osmosdr source and so is deliberately not imported by the
package's __init__: the rest of gr-wisun works, and its tests run, without gr-osmosdr installed.
"""

import os
from collections import OrderedDict

from gnuradio import blocks, gr, pdu, wisun

from .multi_channel_receiver import DEFAULT_OVERSAMPLING
from .parameters import SUN_FSK_CHANNEL_PAGE, WISUN_FREQUENCY_BAND_802154_MAPPING
from .sdr import multi_channel_layout, open_source
from .util import tabular_pretty_print


class MultiChannelSniffer(gr.top_block):
    """Receive several Wi-SUN channels at once and write the packets to a file (see `file_sink`).

    The sample rate, channel count and center frequency are derived from the channels the
    configuration asks for; see the comment below for how.

    The GUI sniffer builds on this and adds its plots, which is why the hardware source is
    an attribute rather than a local: it feeds the plots and the gain slider as well.
    """

    def __init__(self, device_string, gain, wisun_config,
                 oversampling=DEFAULT_OVERSAMPLING, max_frequency_offset_ppm=0, **top_block_kwargs):
        """Build the flow graph for the given configuration."""
        gr.top_block.__init__(self, **top_block_kwargs)
        radio_config = wisun_config.radio_configuration()

        ##################################################
        # Variables
        ##################################################

        # sample rate, number of channels & center frequency; see multi_channel_layout
        layout = multi_channel_layout(radio_config)
        self.settings = layout.settings
        n_active_channels = len(radio_config.channels)
        # kept as attributes: the GUI sniffer labels its plots with them
        self.center_frequency = center_frequency = layout.settings.center_frequency
        self.sample_rate = sample_rate = layout.settings.sample_rate
        print("Receiver configuration:")
        tabular_pretty_print(OrderedDict([
            ("Sample rate", f"{sample_rate / 1e6:.1f} MHz"),
            ("Frequency", f"{center_frequency / 1e6:.1f} MHz"),
            ("Gain", f"{gain}"),
            ("Number of PFB channels", f"{layout.n_channels}"),
            ("Active channels", f"{n_active_channels}"),
            ("Lowest channel", f"{layout.lowest}"),
            ("Middle channel", f"{layout.middle}"),
            ("Highest channel", f"{layout.highest}"),
        ]))

        metadata = {
            "packet-bit-rate": radio_config.data_rate(),
            "packet-channel-page": SUN_FSK_CHANNEL_PAGE,
            "packet-phy-band": WISUN_FREQUENCY_BAND_802154_MAPPING[wisun_config.channel_plan_id],
        }
        if radio_config.is_valid_802154_phy_mode():
            phy_type, phy_mode = radio_config.get_802154_phy_type_mode()
            metadata['packet-phy-type'] = phy_type
            metadata['packet-phy-mode'] = phy_mode

        # channels received although the regulatory channel mask excludes them
        outside_mask = wisun_config.channels_outside_mask()

        ##################################################
        # Blocks
        ##################################################
        self.osmosdr_source = open_source(device_string, self.settings, gain)

        # by Wi-SUN channel, for the RSSI calibration
        self.channel_frequencies = {channel: radio_config.channel_frequency(channel)
                                    for channel in radio_config.channels}
        self.correction = None
        self.multi_channel_receiver = multi_channel_receiver = wisun.multi_channel_receiver(
            sample_rate,
            center_frequency,
            radio_config.channel_0_center_frequency,
            radio_config.channel_spacing,
            radio_config.symbol_rate,
            radio_config.channels,
            fec=wisun_config.uses_fec(),
            metadata=metadata,
            channels_outside_mask=outside_mask,
            oversampling=oversampling)
        multi_channel_receiver.set_max_frequency_offset_ppm(max_frequency_offset_ppm)

        pdu_to_tagged_stream = pdu.pdu_to_tagged_stream(gr.types.byte_t, 'packet_len')
        # opened on the output file by cli.open_output, once the startup messages are out:
        # opening a FIFO blocks until it has a reader
        self.file_sink = file_sink = blocks.file_sink(gr.sizeof_char*1, os.devnull, False)
        file_sink.set_unbuffered(True)

        ##################################################
        # Connections
        ##################################################
        self.connect((self.osmosdr_source, 0), (multi_channel_receiver, 0))
        self.msg_connect((multi_channel_receiver, 'pdus'), (pdu_to_tagged_stream, 'pdus'))
        self.connect((pdu_to_tagged_stream, 0), (file_sink, 0))

    def set_calibration(self, correction):
        """Apply a calibration.Correction: RSSI offsets for the gain currently set, frequency offset."""
        self.correction = correction
        gain = self.osmosdr_source.get_gain(0)
        self.multi_channel_receiver.set_rssi_offsets(correction.offsets(self.channel_frequencies, gain))
        self.multi_channel_receiver.set_ppm_correction(correction.ppm_correction)
