// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// 32-bit BGRA * 2 samples, legacy tile 14. The checked stock tiler
// independently gives 128×64 macro tiles for these parameters. Only the
// explicit observed SRD pitch may be used; never borrow the VideoOut pitch.
static inline size_t g3AirDualPaddedCandidate(unsigned width,unsigned height,
    unsigned actualPitch,unsigned expectedObservedPitch,uint64_t sourceVM,uint64_t sourceOwner,
    uint64_t requiredSecond,uint64_t secondVM,uint64_t secondOwner) {
    if (width!=1680 || height!=720 ||
        (expectedObservedPitch!=1680 && expectedObservedPitch!=1792) ||
        actualPitch!=expectedObservedPitch || !requiredSecond) return 0;
    const uint64_t required=(uint64_t)((actualPitch+127u)&~127u)*((height+63u)&~63u)*8u;
    if (sourceVM<required || sourceOwner<required ||
        secondVM<requiredSecond || secondOwner<requiredSecond) return 0;
    return (size_t)required;
}

#if G3_PLAY_ASPECT || G3_AIR_NATIVE_DUAL_PADDED_PROOF
#include "PlayAspect.h"
#include "DualColorLayout.h"

static inline size_t g3PlayPaddedSource(unsigned width,unsigned height,unsigned pitch) {
#if G3_PLAY_ASPECT
    const G3PlayExtent live=g3PlayBoundExtent();
    if (width!=live.width || height!=live.height) return 0;
#else
    if (width!=1680 || height!=720) return 0;
#endif
    if (width==pitch || pitch!=g3PlayPitch(width) || width*9==height*16) return 0;
    return (size_t)pitch*((height+63u)&~63u)*8u;
}

static inline bool g3PlayDualAttachments(const uint32_t *c,unsigned pitch,size_t bytes) {
    if (!bytes || !pitch) return false;
    const uint32_t tileMax=pitch/8u-1u;
    const uint32_t pitchWord=tileMax|(tileMax<<20); // CB_COLOR_PITCH and FMASK_TILE_MAX
    const uint32_t slice=(uint32_t)(bytes/(8u*64u)-1u);
    return c[0x319]==pitchWord && c[0x328]==pitchWord &&
           c[0x31a]==slice && c[0x329]==slice && c[0x31d]==0x1ca && c[0x32c]==0x1ce;
}

bool g3PlayDualLease(uintptr_t,uintptr_t,uintptr_t,size_t,G3DualPixel *);
#endif
