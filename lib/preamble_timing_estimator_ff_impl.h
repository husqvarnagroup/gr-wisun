/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_PREAMBLE_TIMING_ESTIMATOR_FF_IMPL_H
#define INCLUDED_WISUN_PREAMBLE_TIMING_ESTIMATOR_FF_IMPL_H

#include <gnuradio/wisun/preamble_timing_estimator_ff.h>
#include <vector>

namespace gr {
namespace wisun {

class preamble_timing_estimator_ff_impl : public preamble_timing_estimator_ff
{
private:
    const pmt::pmt_t d_start_key;
    const int d_samples_per_symbol;
    const int d_guard;
    /* estimation window in samples; guard plus window is the delay through the block */
    const int d_window;
    /* the half-symbol-rate tone the window is correlated with */
    std::vector<gr_complex> d_tone;

public:
    preamble_timing_estimator_ff_impl(const std::string& start_tag,
                                      const int samples_per_symbol,
                                      const int estimation_symbols,
                                      const int guard_symbols);
    ~preamble_timing_estimator_ff_impl();

    int work(int noutput_items,
             gr_vector_const_void_star& input_items,
             gr_vector_void_star& output_items) override;
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_PREAMBLE_TIMING_ESTIMATOR_FF_IMPL_H */
