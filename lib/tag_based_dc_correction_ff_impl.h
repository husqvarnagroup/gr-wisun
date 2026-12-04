/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_TAG_BASED_DC_CORRECTION_FF_IMPL_H
#define INCLUDED_WISUN_TAG_BASED_DC_CORRECTION_FF_IMPL_H

#include <gnuradio/wisun/tag_based_dc_correction_ff.h>
#include <atomic>

namespace gr {
namespace wisun {

class tag_based_dc_correction_ff_impl : public tag_based_dc_correction_ff
{
private:
    enum state {
        state_no_signal = 0,
        state_estimating = 1,
        state_correcting = 2,
    };
    enum state d_state;
    double d_offset;
    std::string d_signal_start_tag;
    std::string d_signal_end_tag;
    int d_estimation_length;
    int d_estimation_sample_count;
    /* absolute offset of the start tag the current estimation belongs to, so that the
     * tag which started it is not mistaken for the start of a further burst */
    uint64_t d_signal_start_offset;
    const double d_ppm_scale;
    // set once the calibration has been looked up, possibly while work() runs
    std::atomic<double> d_ppm_correction;
    const int d_ppm_estimation_length;
    /* refining the frequency offset of the current burst from the corrected output */
    bool d_ppm_refining;
    int d_ppm_sample_count;
    double d_ppm_residual;

    /*! \brief Add the frequency offset tag for the burst at output item \p offset. */
    void add_frequency_offset_tag(uint64_t offset, double dc_offset);

    /*! \brief Begin estimating the offset of a new burst starting at \p start_offset. */
    void start_estimation(uint64_t start_offset);

public:
    tag_based_dc_correction_ff_impl(const std::string signal_start_tag,
                                    const std::string signal_end_tag,
                                    const int estimation_length,
                                    const double ppm_scale,
                                    const double ppm_correction,
                                    const int ppm_estimation_length);
    ~tag_based_dc_correction_ff_impl();

    void set_ppm_correction(double ppm_correction) override
    {
        d_ppm_correction = ppm_correction;
    }

    // Where all the action really happens
    int work(int noutput_items,
             gr_vector_const_void_star& input_items,
             gr_vector_void_star& output_items) override;
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_TAG_BASED_DC_CORRECTION_FF_IMPL_H */
