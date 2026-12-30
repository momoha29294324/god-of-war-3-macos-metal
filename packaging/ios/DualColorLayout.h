// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct { uint32_t pixel; bool uniform; } G3DualPixel;
bool g3ReadMappedBand(uintptr_t address,uint64_t physical,void *out,size_t bytes);
bool g3ReadDualPixel(uintptr_t address,size_t bytes,G3DualPixel *result);

// The ADR's admitted descriptor is base-console tile mode 14, BGRA8, 2x.
// Its existing proof assumes 128x64 macro tiles. A local 540p candidate
// permits only the verified single padding case, not arbitrary pitches.
static inline size_t g3DualColorBytes(unsigned w,unsigned h,unsigned pitch,bool local540) {
    if(!w || !h || w>4096 || h>4096) return 0;
    enum { MacroWidth=128, MacroHeight=64, BytesPerPixel2x=8 };
    const bool padded=local540 && w==960 && h==540;
    const unsigned expectedPitch=padded ? (w+MacroWidth-1)&~(MacroWidth-1) : w;
    if(pitch!=expectedPitch) return 0;
    return (size_t)pitch*((h+MacroHeight-1)&~(MacroHeight-1))*BytesPerPixel2x;
}
