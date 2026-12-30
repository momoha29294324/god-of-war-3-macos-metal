// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    uint64_t begin,end,epoch,resource;
    int backing;
} G3ComputePairSpan;

// Only the recognized ambient/volume images, whose PM4 adapter already
// validates every descriptor word. The format is linear, single-level.
static inline uint32_t g3PS4ComputeBytes(uint64_t program,const uint32_t *t) {
    const bool volume=program==0x40e31a6e2c3526e4ULL;
    if (!volume && program!=0x35e6d1c958998c1eULL) return 0;
    if (((t[1]>>20)&1023)!=(volume?0x1cc:10) || t[2]!=(volume?0x7c03f:0x1c007) ||
        t[3]!=(volume?0xa0800977:0xd0800fac) || t[4]!=(volume?0x7e00f:0x1e005)) return 0;
    const uint32_t pitch=1+((t[4]>>13)&16383), height=1+((t[2]>>14)&16383);
    const uint32_t depth=1+(t[4]&8191);
    return pitch*height*depth*(volume?8u:4u);
}
static inline bool g3PS4ComputeSeparate(G3ComputePairSpan a,G3ComputePairSpan b) {
    return a.begin<a.end && b.begin<b.end && a.epoch==b.epoch && !(a.epoch&1) &&
           a.resource && b.resource && a.resource!=b.resource && a.backing>=0 && a.backing==b.backing &&
           (a.end<=b.begin || b.end<=a.begin);
}
