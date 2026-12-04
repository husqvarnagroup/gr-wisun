/* -*- c++ -*- */
/*
 * Copyright 2026 GARDENA GmbH.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */

#ifndef INCLUDED_WISUN_RSSI_TAG_CC_H
#define INCLUDED_WISUN_RSSI_TAG_CC_H

#include <gnuradio/sync_block.h>
#include <gnuradio/wisun/api.h>

namespace gr {
namespace wisun {

/*!
 * \brief Block to add evenly spaced tags with values for current (i.e. last n samples)
 * RSSI.
 * \ingroup wisun
 *
 */
class WISUN_API rssi_tag_cc : virtual public gr::sync_block
{
public:
    typedef std::shared_ptr<rssi_tag_cc> sptr;

    /*!
     * \brief Return a shared_ptr to a new instance of wisun::rssi_tag_cc.
     * \param n_samples Number of samples to use for one RSSI value tag
     * \param offset Offset [dB] added to every value, e.g. to turn dBFS into dBm with a
     * calibration of the receiver gain ahead of this block
     *
     * To avoid accidental use of raw pointers, wisun::rssi_tag_cc's
     * constructor is in a private implementation
     * class. wisun::rssi_tag_cc::make is the public interface for
     * creating new instances.
     */
    static sptr make(const uint32_t n_samples, const double offset = 0);

    /*!
     * \brief Set the offset [dB] added to every RSSI value.
     *
     * Takes effect from the next tag on; for a receiver gain changed at run time.
     */
    virtual void set_offset(double offset) = 0;
};

} // namespace wisun
} // namespace gr

#endif /* INCLUDED_WISUN_RSSI_TAG_CC_H */
