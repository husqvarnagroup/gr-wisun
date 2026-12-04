/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "tag_based_dc_correction_ff_impl.h"
#include <gnuradio/io_signature.h>

namespace gr {
namespace wisun {

using input_type = float;
using output_type = float;

tag_based_dc_correction_ff::sptr
tag_based_dc_correction_ff::make(const std::string signal_start_tag,
                                 const std::string signal_end_tag,
                                 const int estimation_length,
                                 const double ppm_scale,
                                 const double ppm_correction,
                                 const int ppm_estimation_length)
{
    return gnuradio::make_block_sptr<tag_based_dc_correction_ff_impl>(
        signal_start_tag,
        signal_end_tag,
        estimation_length,
        ppm_scale,
        ppm_correction,
        ppm_estimation_length);
}


/*
 * The private constructor
 */
tag_based_dc_correction_ff_impl::tag_based_dc_correction_ff_impl(
    const std::string signal_start_tag,
    const std::string signal_end_tag,
    const int estimation_length,
    const double ppm_scale,
    const double ppm_correction,
    const int ppm_estimation_length)
    : gr::sync_block("tag_based_dc_correction_ff",
                     gr::io_signature::make(1, 1, sizeof(input_type)),
                     gr::io_signature::make(1, 1, sizeof(output_type))),
      d_state(state_no_signal),
      d_offset(0),
      d_signal_start_tag(signal_start_tag),
      d_signal_end_tag(signal_end_tag),
      d_estimation_length(estimation_length),
      d_estimation_sample_count(0),
      d_signal_start_offset(0),
      d_ppm_scale(ppm_scale),
      d_ppm_correction(ppm_correction),
      d_ppm_estimation_length(ppm_estimation_length),
      d_ppm_refining(false),
      d_ppm_sample_count(0),
      d_ppm_residual(0)
{
}

/*
 * Our virtual destructor.
 */
tag_based_dc_correction_ff_impl::~tag_based_dc_correction_ff_impl() {}

void tag_based_dc_correction_ff_impl::start_estimation(uint64_t start_offset)
{
    d_offset = 0;
    d_estimation_sample_count = 0;
    d_state = state_estimating;
    d_signal_start_offset = start_offset;
    d_ppm_refining = false;
}

void tag_based_dc_correction_ff_impl::add_frequency_offset_tag(uint64_t offset,
                                                               double dc_offset)
{
    gr::block::add_item_tag(0,
                            offset,
                            pmt::string_to_symbol("frequency-offset-ppm"),
                            pmt::from_double(dc_offset * d_ppm_scale + d_ppm_correction));
}

int tag_based_dc_correction_ff_impl::work(int noutput_items,
                                          gr_vector_const_void_star& input_items,
                                          gr_vector_void_star& output_items)
{
    auto in = static_cast<const input_type*>(input_items[0]);
    auto out = static_cast<output_type*>(output_items[0]);
    std::vector<tag_t> tags;

    if (d_state == state_no_signal) { /* look for signal start tags */
        get_tags_in_range(tags,
                          0,
                          nitems_read(0),
                          nitems_read(0) + noutput_items,
                          pmt::string_to_symbol(d_signal_start_tag));

        /* handle samples */
        if (tags.size() == 0) { /* no signal start - just copy signal unmodified */
            memcpy(out, in, noutput_items * sizeof(float));
            return noutput_items;
        } else { /* found signal start - copy up to signal and switch to estimating state
                  */
            int samples_to_process = tags[0].offset - nitems_read(0);
            memcpy(out, in, samples_to_process * sizeof(float));
            start_estimation(tags[0].offset);
            return samples_to_process;
        }
    } else { /* handle samples until signal is lost */
        int usable_samples = noutput_items;
        bool signal_lost = false;

        /* look for signal lost tags */
        get_tags_in_range(tags,
                          0,
                          nitems_read(0),
                          nitems_read(0) + noutput_items,
                          pmt::string_to_symbol(d_signal_end_tag));
        if (tags.size() > 0) {
            usable_samples = tags[0].offset - nitems_read(0);
            signal_lost = true;
            if (usable_samples == 0) {
                /* signal lost right at start → switch to looking for signal */
                d_state = state_no_signal;
                return 1; /* consume 1 sample to avoid loop if we get both a signal start
                           * and end tag on the same sample */
            }
        }

        /*
         * Look for a further start tag as well, before the end of the burst we are
         * already in. Without this, the block leaves its correcting state only on an end
         * tag, so anything that stops those arriving - a squelch that has stopped closing
         * because its noise floor estimate sits below the real one, say - leaves every
         * following burst corrected by the offset of a burst long past. Restarting on a
         * start tag bounds the damage to the burst the estimate belonged to.
         */
        get_tags_in_range(tags,
                          0,
                          nitems_read(0),
                          nitems_read(0) + usable_samples,
                          pmt::string_to_symbol(d_signal_start_tag));
        for (size_t i = 0; i < tags.size(); i++) {
            if (tags[i].offset <= d_signal_start_offset) {
                continue; /* the tag this estimation already belongs to */
            }
            const int samples_before_restart = (int)(tags[i].offset - nitems_read(0));
            if (samples_before_restart == 0) {
                /* a new burst starts here - estimate it from the beginning */
                start_estimation(tags[i].offset);
            } else {
                /* finish the samples up to the new burst first, then restart next call */
                usable_samples = samples_before_restart;
                signal_lost = false;
            }
            break;
        }

        /* handle usable samples */
        if (d_state == state_estimating) { /* estimate from usable samples */
            if (signal_lost &&
                usable_samples <= d_estimation_length - d_estimation_sample_count) {
                /* not enough samples to get into correction phase */
                memcpy(out, in, usable_samples * sizeof(float));
                d_state = state_no_signal;
                return usable_samples;
            }

            for (int i = 0; i < usable_samples; i++) {
                /* process samples for estimation */
                d_offset += in[i];
                d_estimation_sample_count++;

                /* pass samples through unmodified */
                out[i] = in[i];

                /* check if estimation completed */
                if (d_estimation_sample_count == d_estimation_length) {
                    d_offset /= d_estimation_length;
                    d_state = state_correcting;
                    gr::block::add_item_tag(
                        0,
                        this->nitems_written(0) + i + 1,
                        pmt::string_to_symbol("dc_correction_correction_start"),
                        pmt::from_float(d_offset));
                    /*
                     * The DC offset of the demodulated burst is its carrier frequency
                     * offset; the preamble, alternating, contributes nothing to it.
                     */
                    if (d_ppm_scale != 0) {
                        if (d_ppm_estimation_length == 0) {
                            add_frequency_offset_tag(this->nitems_written(0) + i + 1,
                                                     d_offset);
                        } else {
                            d_ppm_refining = true;
                            d_ppm_sample_count = 0;
                            d_ppm_residual = 0;
                        }
                    }
                    return i + 1;
                }
            }
        } else { /* correction phase */
            assert(d_state == state_correcting);
            for (int i = 0; i < usable_samples; i++) {
                out[i] = in[i] - d_offset;
                /* what is left of the offset after the correction refines it */
                if (d_ppm_refining) {
                    d_ppm_residual += out[i];
                    if (++d_ppm_sample_count == d_ppm_estimation_length) {
                        d_ppm_refining = false;
                        add_frequency_offset_tag(this->nitems_written(0) + i + 1,
                                                 d_offset + d_ppm_residual /
                                                                d_ppm_estimation_length);
                    }
                }
            }
        }

        if (signal_lost) {
            d_state = state_no_signal;
        }
        return usable_samples;
    }
}

} /* namespace wisun */
} /* namespace gr */
