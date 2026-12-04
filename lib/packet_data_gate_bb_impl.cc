/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "packet_data_gate_bb_impl.h"
#include <gnuradio/io_signature.h>
#include <algorithm>
#include <cmath>
#include <cstring>

namespace gr {
namespace wisun {

/*
 * relative threshold in dB below the packet RSSI at which a packet is cut short
 *
 * Note: this value should be chosen conservatively, rather too high than too low:
 * a) the impact of a false positive (cutting a good packet) is higher than that of a
 *    false negative (not cutting a bad packet); a bad packet that is not cut still only
 *    takes the bits its length announces and fails its frame check sequence, it merely
 *    comes out late, once input has filled it. That includes the start of the next burst,
 *    but a packet starting inside it cuts it in any case.
 * b) since most packets are generally good (unless we detected a packet where there is
 *    none), the chance for a false positive is higher.
 */
static const double phy_relative_rssi_threshold = 25;

static const pmt::pmt_t pmt_key_squelch_sob = pmt::string_to_symbol("squelch_sob");
static const pmt::pmt_t pmt_key_frequency_offset =
    pmt::string_to_symbol("frequency-offset-ppm");
static const pmt::pmt_t pmt_key_packet_frequency_offset =
    pmt::string_to_symbol("packet-frequency-offset-ppm");

using input_type = uint8_t;
using output_type = uint8_t;

packet_data_gate_bb::sptr packet_data_gate_bb::make(const std::string length_tag)
{
    return gnuradio::make_block_sptr<packet_data_gate_bb_impl>(length_tag);
}


/*
 * The private constructor
 */
packet_data_gate_bb_impl::packet_data_gate_bb_impl(const std::string length_tag)
    : gr::block("packet_data_gate_bb",
                gr::io_signature::make(1, 1, sizeof(input_type)),
                gr::io_signature::make(1, 1, sizeof(output_type))),
      d_length_tag_key(pmt::string_to_symbol(length_tag)),
      d_remaining_samples(0),
      d_padding(false),
      d_packet_rssi_tag_done(false),
      d_packet_rssi_first_tag_discarded(false),
      d_current_packet_input_offset(0),
      d_current_packet_absolute_offset(0),
      d_packet_rssi(0),
      d_channel(-1),
      d_frequency_offset_valid(false),
      d_frequency_offset_ppm(0),
      d_frequency_offset_pending(false),
      d_max_frequency_offset_ppm(0)
{
    /* disable tag propagation (we propagate tags manually to adjust any offset) */
    set_tag_propagation_policy(TPP_DONT);
}


/*
 * Our virtual destructor.
 */
packet_data_gate_bb_impl::~packet_data_gate_bb_impl() {}

void packet_data_gate_bb_impl::track_frequency_offset(uint64_t start, uint64_t end)
{
    /*
     * The estimate comes early in a burst, ahead of the packet it belongs to. A new burst
     * forgets it, so that a packet never gets the frequency offset of an earlier burst.
     */
    std::vector<tag_t> tags;
    get_tags_in_range(tags, 0, start, end);
    std::sort(tags.begin(), tags.end(), tag_t::offset_compare);
    for (const tag_t& t : tags) {
        if (pmt::eqv(t.key, pmt_key_squelch_sob)) {
            d_frequency_offset_valid = false;
        } else if (pmt::eqv(t.key, pmt_key_frequency_offset)) {
            d_frequency_offset_valid = true;
            d_frequency_offset_ppm = pmt::to_double(t.value);
        }
    }
}

void packet_data_gate_bb_impl::forecast(int noutput_items,
                                        gr_vector_int& ninput_items_required)
{
    /*
     * We usually produce a lot fewer items than we get, and by how much depends on how
     * many packets the input held, so there is no ratio to predict. What is certain is
     * that an item is never produced out of nothing, so producing noutput_items needs at
     * least that many input items - and asking for any more than that is harmful:
     * forecast is a minimum the scheduler has to satisfy before it will run the block at
     * all, so demanding a multiple of it leaves the last few items of a stream
     * unprocessed.
     *
     * Filling a packet that was cut short needs no input at all, and must not wait for
     * any: at the end of a burst, none may come.
     */
    ninput_items_required[0] = d_padding ? 0 : noutput_items;
}

int packet_data_gate_bb_impl::general_work(int noutput_items,
                                           gr_vector_int& ninput_items,
                                           gr_vector_const_void_star& input_items,
                                           gr_vector_void_star& output_items)
{
    std::vector<tag_t> tags;

    if (d_remaining_samples == 0) { /* look for length tag; discard up to length tag */
        /* look for length tag */
        get_tags_in_range(
            tags, 0, nitems_read(0), nitems_read(0) + ninput_items[0], d_length_tag_key);
        const uint64_t discard_end =
            tags.size() == 0 ? nitems_read(0) + ninput_items[0] : tags[0].offset;
        track_frequency_offset(nitems_read(0), discard_end);
        if (tags.size() == 0) { /* no length tag; discard everything */
            consume(0, ninput_items[0]);
        } else { /* length tag found; discard up to length tag */
            /* note: length is in bytes – we need 8 * length samples */
            d_remaining_samples = 8 * pmt::to_long(tags[0].value);
            d_packet_rssi_tag_done = false;
            d_packet_rssi_first_tag_discarded = false;
            d_frequency_offset_pending = d_frequency_offset_valid;
            d_current_packet_input_offset = tags[0].offset;
            d_current_packet_absolute_offset = nitems_written(0);
            consume(0, tags[0].offset - nitems_read(0));
        }
        /* nothing was produced */
        return 0;
    }

    /*
     * The frequency offset of the burst, on the first item of the packet. It is used up:
     * where a squelch stays open from one packet to the next, which may be another
     * device's, the next gets none rather than one that may not be its own.
     */
    if (d_frequency_offset_pending) {
        d_frequency_offset_pending = false;
        d_frequency_offset_valid = false;
        add_item_tag(0,
                     nitems_written(0),
                     pmt_key_packet_frequency_offset,
                     pmt::from_double(d_frequency_offset_ppm));
        if (d_max_frequency_offset_ppm > 0 &&
            std::abs(d_frequency_offset_ppm) > d_max_frequency_offset_ppm) {
            d_logger->warn("packet with frequency offset {:+.1f} ppm (channel: {:d})",
                           d_frequency_offset_ppm,
                           d_channel);
        }
    }

    if (d_padding) { /* fill the rest of a packet that was cut short */
        const int num_to_fill = std::min(d_remaining_samples, noutput_items);
        memset(output_items[0], 0, num_to_fill);
        d_remaining_samples -= num_to_fill;
        d_padding = d_remaining_samples > 0;
        return num_to_fill;
    }

    /*
     * Determine number of samples to process. The output buffer bounds this as much as
     * the input does: the scheduler hands over every input item available and never
     * reduces ninput_items to fit the output buffer, so leaving noutput_items out of this
     * used to write past the end of the buffer whenever a packet's worth of bits was
     * waiting and the downstream was backed up.
     */
    int num_to_process = std::min({ d_remaining_samples, ninput_items[0], noutput_items });
    /* 64 bits: the discarded input outgrows an int within hours */
    const uint64_t current_tag_offset = nitems_read(0) - nitems_written(0);
    bool cut = false;
    get_tags_in_range(tags, 0, nitems_read(0), nitems_read(0) + num_to_process);
    std::sort(tags.begin(), tags.end(), tag_t::offset_compare);
    for (size_t i = 0; i < tags.size() && !cut; i++) {
        gr::tag_t t = tags[i];
        const int samples_before_tag = (int)(t.offset - nitems_read(0));
        const int64_t packet_bit_offset =
            (int64_t)(t.offset - current_tag_offset - d_current_packet_absolute_offset);

        /* the next packet starts inside this one: end this one where the next begins */
        if (pmt::equal(t.key, d_length_tag_key) &&
            t.offset != d_current_packet_input_offset) {
            d_logger->warn("packet cut short by the next packet (channel: {:d}, "
                           "bit offset: {:d})",
                           d_channel,
                           packet_bit_offset);
            gr::block::add_item_tag(0,
                                    t.offset - current_tag_offset,
                                    pmt::string_to_symbol("packet-truncated"),
                                    pmt::from_long(packet_bit_offset));
            num_to_process = samples_before_tag;
            cut = true;
            break;
        }

        /* propagate tags manually, adjusting offset */
        t.offset -= current_tag_offset;
        add_item_tag(0, t);

        /* handle RSSI tags separately (to add new tag "packet-rssi") */
        if (!pmt::equal(t.key, pmt::string_to_symbol("rssi"))) {
            continue;
        }
        double rssi = pmt::to_double(t.value);
        if (!d_packet_rssi_tag_done) {
            /*
             * We use the second RSSI tag as RSSI for whole packet. Since the preamble is
             * quite short in Wi-SUN, the calculation for the first RSSI tag may be based
             * partly on data before the start of the preamble (i.e. when there was no
             * transmission in the air, making the first calculated RSSI value too low).
             */
            if (!d_packet_rssi_first_tag_discarded) {
                d_packet_rssi_first_tag_discarded = true;
            } else {
                gr::block::add_item_tag(0,
                                        this->nitems_written(0),
                                        pmt::string_to_symbol("packet-rssi"),
                                        t.value);
                d_packet_rssi_tag_done = true;
                d_packet_rssi = rssi;
            }
        } else if (rssi < d_packet_rssi - phy_relative_rssi_threshold) {
            /* the signal is gone: end the packet after the tagged bit */
            d_logger->warn("packet cut short by low RSSI (channel: {:d}, "
                           "RSSI: {:f}, bit offset: {:d})",
                           d_channel,
                           rssi,
                           packet_bit_offset);
            gr::block::add_item_tag(0,
                                    t.offset,
                                    pmt::string_to_symbol("packet-truncated"),
                                    pmt::from_long(packet_bit_offset));
            num_to_process = samples_before_tag + 1;
            cut = true;
        }
    }
    /* copy samples */
    memcpy(output_items[0], input_items[0], num_to_process);
    /* tell runtime system how many input items we consumed */
    consume(0, num_to_process);
    /* track remaining samples in packet */
    d_remaining_samples -= num_to_process;
    d_padding = cut && d_remaining_samples > 0;
    /* tell runtime system how many output items we produced. */
    return num_to_process;
}

} /* namespace wisun */
} /* namespace gr */
