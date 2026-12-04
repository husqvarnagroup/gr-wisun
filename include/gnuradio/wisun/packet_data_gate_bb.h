/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_PACKET_DATA_GATE_BB_H
#define INCLUDED_WISUN_PACKET_DATA_GATE_BB_H

#include <gnuradio/block.h>
#include <gnuradio/wisun/api.h>

namespace gr {
namespace wisun {

/*!
 * \brief This block only passes bits belonging to a Wi-SUN packet.
 * \ingroup wisun
 *
 * This block removes any bits not belonging to a packet from the data stream.
 *
 * In addition, this block makes sure there is an RSSI tag on the packet ("packet-rssi").
 *
 * A packet is cut short where the next packet starts inside it, or where the RSSI drops
 * far below the packet's own: the rest of the announced length is filled with zeros and
 * a "packet-truncated" tag marks where. The packet keeps its length, so the frame check
 * downstream rejects it, but neither a length field corrupted upwards nor a lost signal
 * can hold back the packets that follow.
 */
class WISUN_API packet_data_gate_bb : virtual public gr::block
{
public:
    typedef std::shared_ptr<packet_data_gate_bb> sptr;

    /*!
     * \brief Return a shared_ptr to a new instance of wisun::packet_data_gate_bb.
     * \param length_tag Name of tag containing packet length
     *
     * To avoid accidental use of raw pointers, wisun::packet_data_gate_bb's
     * constructor is in a private implementation
     * class. wisun::packet_data_gate_bb::make is the public interface for
     * creating new instances.
     */
    static sptr make(const std::string length_tag);

    /*!
     * \brief Set RX channel.
     * \param channel RX channel number.
     *
     * The channel is used purely for debugging (include current channel in log messages).
     */
    virtual void set_channel(int16_t channel) = 0;

    /*!
     * \brief Set the frequency offset [ppm] above which a packet is reported as a
     * warning.
     *
     * The frequency offset of a packet is that of the "frequency-offset-ppm" tag last
     * seen in its burst ahead of the packet, if no earlier packet has used it; it is
     * added to the packet as tag "packet-frequency-offset-ppm". 0, the default, reports
     * none.
     */
    virtual void set_max_frequency_offset_ppm(double max_frequency_offset_ppm) = 0;
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_PACKET_DATA_GATE_BB_H */
