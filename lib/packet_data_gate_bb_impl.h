/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_PACKET_DATA_GATE_BB_IMPL_H
#define INCLUDED_WISUN_PACKET_DATA_GATE_BB_IMPL_H

#include <gnuradio/wisun/packet_data_gate_bb.h>

namespace gr {
namespace wisun {

class packet_data_gate_bb_impl : public packet_data_gate_bb
{
private:
    pmt::pmt_t d_length_tag_key;
    int d_remaining_samples;
    /* the current packet was cut short; the rest of it is filled with zeros */
    bool d_padding;
    bool d_packet_rssi_tag_done;
    bool d_packet_rssi_first_tag_discarded;
    /* input offset of the current packet's length tag, to tell it from the next one's */
    uint64_t d_current_packet_input_offset;
    uint64_t d_current_packet_absolute_offset;
    double d_packet_rssi;
    int16_t d_channel;
    /* frequency offset of the current burst, as far as one has been seen in it */
    bool d_frequency_offset_valid;
    double d_frequency_offset_ppm;
    /* the frequency offset is still to be added to the packet that has just started */
    bool d_frequency_offset_pending;
    double d_max_frequency_offset_ppm;

    /*! \brief Follow the frequency offset of the burst through discarded input. */
    void track_frequency_offset(uint64_t start, uint64_t end);

public:
    packet_data_gate_bb_impl(const std::string length_tag);
    ~packet_data_gate_bb_impl();

    void set_channel(int16_t channel) override { d_channel = channel; }
    void set_max_frequency_offset_ppm(double max_frequency_offset_ppm) override
    {
        d_max_frequency_offset_ppm = max_frequency_offset_ppm;
    }

    // Where all the action really happens
    void forecast(int noutput_items, gr_vector_int& ninput_items_required) override;

    int general_work(int noutput_items,
                     gr_vector_int& ninput_items,
                     gr_vector_const_void_star& input_items,
                     gr_vector_void_star& output_items) override;
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_PACKET_DATA_GATE_BB_IMPL_H */
