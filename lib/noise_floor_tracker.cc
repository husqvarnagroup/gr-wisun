/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#include "noise_floor_tracker.h"
#include <cmath>
#include <limits>
#include <stdexcept>

namespace gr {
namespace wisun {

/*
 * How many time constants of the power estimate to wait before the noise floor is tracked
 * at all, so that an estimate still on its way from an arbitrary starting value is not
 * taken for the noise.
 *
 * One time constant leaves the estimate well short of settled, and waiting five was tried
 * here on the grounds that it would give a truer first reading. It measurably cost
 * packets on the recorded samples - the decode rate near the sensitivity limit dropped by
 * up to 0.17 across four of the five recordings - so it is left as it was.
 */
static const double settling_time_constants = 1;

/*
 * Length of each half of the sliding window the minimum is taken over, in time constants
 * of the power estimate. The window is what sets how long a spuriously low reading keeps
 * the threshold down, so it wants to be short; but a window holding nothing but signal
 * would take the floor up to the signal level and close the squelch mid-packet, so it has
 * to be comfortably longer than the longest transmission.
 *
 * The receive chain sets the time constant to 10 symbols, so this is a window of one to
 * two hundred thousand symbols: between a third of a second and four seconds over the SUN
 * FSK symbol rates. The longest frame, coded, is some 33 thousand symbols, so any real
 * traffic leaves idle time inside the window, and recovery from a bad estimate takes
 * seconds at most rather than the rest of the run.
 */
static const double half_window_time_constants = 10000;

/*
 * Hysteresis between opening and closing, in dB: a squelch opens at the threshold and
 * closes only once the power falls this far below it.
 *
 * Without it a squelch chatters wherever the power hovers around the threshold - on burst
 * edges, and across the band when clipping splatters energy into other channels - and
 * every opening restarts DC estimation and pushes trailing samples through the whole
 * receive chain. Measured on gr-wisun-test-suite's wideband recordings, 3 dB cuts the
 * openings five to nine times, and the CPU with them, at no cost in packets; 6 dB closes so
 * late that an acknowledgement runs into the frame before it.
 */
static const double close_hysteresis_db = 3;
static const double close_factor = std::pow(10.0, -close_hysteresis_db / 10);

noise_floor_tracker::noise_floor_tracker(double alpha, double relative_threshold_db)
    : d_iir(alpha),
      d_pwr(1),
      d_noise_floor_pwr(1),
      d_current_half_window_min(std::numeric_limits<double>::infinity()),
      d_previous_half_window_min(std::numeric_limits<double>::infinity()),
      d_half_window_samples((int)(half_window_time_constants / alpha)),
      d_half_window_samples_left((int)(half_window_time_constants / alpha)),
      d_settling_samples_left((int)(settling_time_constants / alpha))
{
    set_relative_threshold_db(relative_threshold_db);
}

double noise_floor_tracker::relative_threshold_db() const
{
    return 10 * std::log10(d_relative_threshold);
}

void noise_floor_tracker::set_relative_threshold_db(double db)
{
    if (db <= 0) {
        throw std::out_of_range("relative_threshold db must be > 0\n");
    }

    d_relative_threshold = std::pow(10.0, db / 10);
    d_absolute_threshold = d_noise_floor_pwr * d_relative_threshold;
    d_close_threshold = d_absolute_threshold * close_factor;
}

bool noise_floor_tracker::update_noise_floor()
{
    const double previous = d_noise_floor_pwr;

    d_noise_floor_pwr = std::min(d_current_half_window_min, d_previous_half_window_min);
    d_absolute_threshold = d_noise_floor_pwr * d_relative_threshold;
    d_close_threshold = d_absolute_threshold * close_factor;

    return d_noise_floor_pwr != previous;
}

bool noise_floor_tracker::update(double power)
{
    d_pwr = d_iir.filter(power);

    if (d_settling_samples_left > 0) {
        /* the power estimate is not evidence about the noise until it has settled */
        d_settling_samples_left--;
        return false;
    }

    if (d_pwr < d_current_half_window_min) {
        d_current_half_window_min = d_pwr;
    }

    if (--d_half_window_samples_left == 0) {
        /* retire the older half-window and start a new one */
        d_previous_half_window_min = d_current_half_window_min;
        d_current_half_window_min = std::numeric_limits<double>::infinity();
        d_half_window_samples_left = d_half_window_samples;
    }

    return update_noise_floor();
}

} /* namespace wisun */
} /* namespace gr */
