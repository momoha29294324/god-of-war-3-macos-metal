// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stddef.h>
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint32_t width,height,guestPitch;
    uint64_t slotSpan;
} G3AirNativeWorldProfile;

static inline G3AirNativeWorldProfile g3AirNativeWorldProfile(unsigned w,unsigned h) {
    if (w==1680 && h==720) return (G3AirNativeWorldProfile){1680,720,1792,5505024};
    if (w==1280 && h==960) return (G3AirNativeWorldProfile){1280,960,1280,4915200};
    return (G3AirNativeWorldProfile){0};
}

static inline bool g3AirNativeWorldScanoutRow(G3AirNativeWorldProfile profile,
                                              unsigned w,unsigned h,size_t *row) {
    G3AirNativeWorldProfile expected=g3AirNativeWorldProfile(w,h);
    if (!row || !expected.width || profile.width!=w || profile.height!=h ||
        profile.guestPitch!=expected.guestPitch || profile.slotSpan!=expected.slotSpan) return false;
    // Independent Metal readback stride: exact live canvas, not guest tiling
    // and not row bytes inferred from the intended screenshot ratio.
    *row=((size_t)w*4u+255u)&~(size_t)255u;
    return true;
}
