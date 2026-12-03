/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_PREAMBLE_TIMING_ESTIMATOR_FF_H
#define INCLUDED_WISUN_PREAMBLE_TIMING_ESTIMATOR_FF_H

#include <gnuradio/sync_block.h>
#include <gnuradio/wisun/api.h>

namespace gr {
namespace wisun {

/*!
 * \brief Estimate symbol timing from the start of a preamble and tag it for symbol_sync.
 * \ingroup wisun
 *
 * A timing loop can sit on the zero crossings of an alternating preamble: that is the
 * unstable equilibrium of its timing error detector, where the error is zero, so on a
 * clean signal nothing moves it off until the irregular data arrives - and the preamble,
 * sliced as a constant, is lost to the sync word correlator. Which bursts that hits
 * depends on the phase the loop happens to have when they arrive.
 *
 * This block passes its input through, delayed by guard and estimation window, and
 * estimates the timing feed-forward wherever a start tag marks the beginning of a
 * preamble: an alternating preamble is a tone at half the symbol rate, whose phase
 * locates the symbol centres. It then puts a "time_est" tag on the first symbol centre of
 * the window, which gr::digital::symbol_sync takes to reset its loop there. Where the
 * window does not hold an alternating signal, no tag is added and the loop acquires on
 * its own as before.
 */
class WISUN_API preamble_timing_estimator_ff : virtual public gr::sync_block
{
public:
    typedef std::shared_ptr<preamble_timing_estimator_ff> sptr;

    /*!
     * \brief Return a shared_ptr to a new instance of
     * wisun::preamble_timing_estimator_ff.
     *
     * \param start_tag          key of the tag marking the start of a preamble
     * \param samples_per_symbol samples per symbol, at least 2
     * \param estimation_symbols number of symbols the estimate is taken over; even, so
     *                           that it spans whole periods of the preamble and a
     * residual DC offset drops out
     * \param guard_symbols      number of symbols after the start tag left out of the
     *                           estimate, since the first symbols of a burst are
     * distorted by the squelch and the filters opening on it
     */
    static sptr make(const std::string& start_tag,
                     const int samples_per_symbol,
                     const int estimation_symbols = 16,
                     const int guard_symbols = 4);
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_PREAMBLE_TIMING_ESTIMATOR_FF_H */
