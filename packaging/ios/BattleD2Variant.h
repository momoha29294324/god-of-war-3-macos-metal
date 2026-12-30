// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

static inline bool g3D2Eligible(bool pinned,uint64_t vs,uint64_t ps,unsigned width,unsigned height,
                               unsigned samples,unsigned format,unsigned depthControl,unsigned mask) {
    return pinned && vs==UINT64_C(0x3ea8243d8634f5c0) && ps==UINT64_C(0x3ea8243dc299f63d) &&
        width==1280 && height==720 && samples==2 && format==0x28e28 && depthControl==0x22 && mask==0xf;
}
static inline bool g3D2PlainGuestTexture(unsigned shape,unsigned layersMinusOne) {
    return shape==9 || shape==14 || (shape==13 && layersMinusOne==0);
}
