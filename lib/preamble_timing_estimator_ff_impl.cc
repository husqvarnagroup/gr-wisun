/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "preamble_timing_estimator_ff_impl.h"
#include <gnuradio/io_signature.h>
#include <cmath>
#include <cstring>
#include <stdexcept>

namespace gr {
namespace wisun {

/*
 * Minimum strength of the half-symbol-rate tone, relative to the mean deviation of the
 * window from its mean, for the window to count as an alternating preamble. The mean is
 * taken out because the carrier offset the DC correction has yet to remove can be as
 * large as the swing of the preamble itself. A clean alternating signal gives about 0.8
 * (pi / 4 for a sinusoid, 8 / pi^2 for a triangle), random symbols around the inverse
 * square root of their number.
 */
static const double minimum_tone_strength = 0.5;

static const pmt::pmt_t time_est_key = pmt::string_to_symbol("time_est");

preamble_timing_estimator_ff::sptr
preamble_timing_estimator_ff::make(const std::string& start_tag,
                                   const int samples_per_symbol,
                                   const int estimation_symbols,
                                   const int guard_symbols)
{
    return gnuradio::make_block_sptr<preamble_timing_estimator_ff_impl>(
        start_tag, samples_per_symbol, estimation_symbols, guard_symbols);
}

preamble_timing_estimator_ff_impl::preamble_timing_estimator_ff_impl(
    const std::string& start_tag,
    const int samples_per_symbol,
    const int estimation_symbols,
    const int guard_symbols)
    : gr::sync_block("preamble_timing_estimator_ff",
                     gr::io_signature::make(1, 1, sizeof(float)),
                     gr::io_signature::make(1, 1, sizeof(float))),
      d_start_key(pmt::string_to_symbol(start_tag)),
      d_samples_per_symbol(samples_per_symbol),
      d_guard(samples_per_symbol * guard_symbols),
      d_window(samples_per_symbol * estimation_symbols)
{
    if (samples_per_symbol < 2) {
        throw std::invalid_argument("samples_per_symbol must be at least 2");
    }
    if (estimation_symbols < 2 || estimation_symbols % 2 != 0) {
        throw std::invalid_argument("estimation_symbols must be even and at least 2");
    }
    if (guard_symbols < 0) {
        throw std::invalid_argument("guard_symbols must not be negative");
    }

    d_tone.resize(d_window);
    for (int n = 0; n < d_window; n++) {
        d_tone[n] = std::polar(1.0f, (float)(-M_PI * n / samples_per_symbol));
    }

    /* look ahead by guard and window: in[i + d_guard + d_window] is the newest sample */
    set_history(d_guard + d_window + 1);
    declare_sample_delay(d_guard + d_window);
}

preamble_timing_estimator_ff_impl::~preamble_timing_estimator_ff_impl() {}

int preamble_timing_estimator_ff_impl::work(int noutput_items,
                                            gr_vector_const_void_star& input_items,
                                            gr_vector_void_star& output_items)
{
    auto in = static_cast<const float*>(input_items[0]);
    auto out = static_cast<float*>(output_items[0]);

    memcpy(out, in, noutput_items * sizeof(float));

    /*
     * The declared sample delay applies to input tags as well: their offsets come back
     * already delayed, i.e. in output terms, so a tag at offset t marks in[t -
     * nitems_read], which goes out as out[t - nitems_read], with guard and window ahead
     * of it already in the input buffer.
     */
    std::vector<tag_t> tags;
    get_tags_in_range(
        tags, 0, nitems_read(0), nitems_read(0) + noutput_items, d_start_key);

    for (const auto& tag : tags) {
        const int start = (int)(tag.offset - nitems_read(0)) + d_guard;

        /*
         * An alternating preamble is a tone at half the symbol rate. If it peaks at
         * sample c, y[n] = A cos(pi (n - c) / sps), the correlation with exp(-j pi n /
         * sps) over whole periods is A L / 2 exp(-j pi c / sps): its phase locates a
         * peak, i.e. a symbol centre, and the centres follow every sps samples.
         */
        gr_complex correlation = 0;
        double mean = 0;
        for (int n = 0; n < d_window; n++) {
            correlation += in[start + n] * d_tone[n];
            mean += in[start + n];
        }
        mean /= d_window;
        double magnitude = 0;
        for (int n = 0; n < d_window; n++) {
            magnitude += std::fabs(in[start + n] - mean);
        }
        const double strength = magnitude > 0 ? std::abs(correlation) / magnitude : 0;
        if (strength < minimum_tone_strength) {
            d_logger->debug("no alternating preamble at {:d} (tone strength {:.2f})",
                            tag.offset,
                            strength);
            continue;
        }

        double centre = -std::arg(correlation) * d_samples_per_symbol / M_PI;
        centre = std::fmod(centre, (double)d_samples_per_symbol);
        if (centre < 0) {
            centre += d_samples_per_symbol;
        }
        const double whole = std::floor(centre);

        /* the first symbol centre of the window: a whole sample plus a fraction in [0, 1)
         */
        add_item_tag(0,
                     nitems_written(0) + start + (uint64_t)whole,
                     time_est_key,
                     pmt::from_double(centre - whole));
    }

    return noutput_items;
}

} /* namespace wisun */
} /* namespace gr */
