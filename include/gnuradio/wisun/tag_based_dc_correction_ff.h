/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_TAG_BASED_DC_CORRECTION_FF_H
#define INCLUDED_WISUN_TAG_BASED_DC_CORRECTION_FF_H

#include <gnuradio/sync_block.h>
#include <gnuradio/wisun/api.h>

namespace gr {
namespace wisun {

/*!
 * \brief Block to correct DC offset of received FSK signal based on estimation from preamble.
 * \ingroup wisun
 *
 * This block can be used to remove a DC offset after the frequency demodulation. This
 * helps with clock synchronization & bit mapping later on.
 *
 * Ideally, the signal after frequency demodulation would be centered around zero, since
 * the upper and lower frequency should have the same distance from the center frequency.
 * However, if there is an offset in the center frequency, this results in an offset after
 * demodulation. Since the preamble alternates between ones and zeroes, we can directly
 * use the average of the demodulated preamble for offset correction (i.e. doing channel
 * estimation, which is part of the reason for the preamble to begin with).
 *
 * If the frequency offset is sufficiently small (i.e. clock sources on both sides are
 * fairly accurate), this block is not required.
 *
 * In contrast to the dc_correction_ff block, this block relies on existing tags (e.g.
 * from power squelch block) to determine the start and end of the signal. This is more
 * efficient and more sensible, as measuring the power of the demodulated signal only
 * works due to the power squelch block (without the squelch block, the power of
 * demodulated noise would actually be higher than that of the actual signal).
 */
class WISUN_API tag_based_dc_correction_ff : virtual public gr::sync_block
{
public:
    typedef std::shared_ptr<tag_based_dc_correction_ff> sptr;

    /*!
     * \brief Return a shared_ptr to a new instance of wisun::tag_based_dc_correction_ff.
     * \param signal_start_tag Name of tag indicating start of signal
     * \param signal_end_tag Name of tag indicating end of signal
     * \param estimation_length Number of samples to use for DC offset estimation. The
     * length should be chosen large enough to have a good estimation, but small enough to
     * start correction early enough to still have a sufficient number of corrected
     * preamble bits for sync word correlation. As a rule of thumb, use 1/4 of the
     * preamble.
     * \param ppm_scale Carrier frequency offset [ppm] per unit of estimated DC offset.
     * The input is expected to come from a quadrature demodulator with a gain of 1, i.e.
     * in rad/sample, so this is the sample rate / (2 pi carrier frequency) * 1e6. If not
     * 0, a tag "frequency-offset-ppm" with the carrier frequency offset of each burst is
     * added where its estimation completes.
     * \param ppm_correction Added to that frequency offset [ppm], e.g. the frequency
     * offset of the receiver itself, from a calibration.
     * \param ppm_estimation_length Number of samples after the DC offset estimation over
     * which the frequency offset is refined, from the corrected output, before the tag is
     * added. A transmitter's frequency is often still settling at the start of a burst,
     * where the DC offset estimation has to be. 0: no refinement, the tag comes with the
     * DC offset estimate. A burst that ends before the refinement completes gets no tag.
     *
     * To avoid accidental use of raw pointers, wisun::tag_based_dc_correction_ff's
     * constructor is in a private implementation
     * class. wisun::tag_based_dc_correction_ff::make is the public interface for
     * creating new instances.
     */
    static sptr make(const std::string signal_start_tag,
                     const std::string signal_end_tag,
                     const int estimation_length,
                     const double ppm_scale = 0,
                     const double ppm_correction = 0,
                     const int ppm_estimation_length = 0);

    /*!
     * \brief Set the correction [ppm] added to the frequency offset of each burst.
     *
     * Takes effect from the next burst on.
     */
    virtual void set_ppm_correction(double ppm_correction) = 0;
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_TAG_BASED_DC_CORRECTION_FF_H */
