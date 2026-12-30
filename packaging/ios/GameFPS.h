// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "HUDMetrics.h"
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>

// A flip consumes at most one new draw of its own slot, never another
// slot's draw. -1 is the VideoOut blank request. Not a pixel comparison.
static inline bool g3TakeRenderedSlot(_Atomic(unsigned) *slots,int index) {
    if (index<0 || index>=16) return false;
    unsigned mask=1u<<index;
    return (atomic_fetch_and(slots,~mask)&mask)!=0;
}

typedef struct { uint64_t count; double time; } G3FPSSample;
static inline double g3GameFPS(G3FPSSample *previous,uint64_t count,double now) {
    double elapsed=now-previous->time;
    double rate=elapsed>0 && count>=previous->count ? (count-previous->count)/elapsed : -1;
    *previous=(G3FPSSample){count,now};
    return rate;
}


// Transfer the framebuffer dimensions together so readers never see the
// width of one VideoOut mode and the height of another after reconfiguration.
typedef struct {
    uint64_t count, size;
    bool displayPrimary;
    double displayFPS, originalFPS, slowPercent;
    G3HUDGPU gpu;
    uint64_t drawableSize;
    bool frameGen;
} G3HUDFrame;
static inline uint64_t g3VideoOutSize(uint32_t width,uint32_t height) {
    return width && height ? (uint64_t)width<<32 | height : 0;
}
// HUD abbreviates each actual pixel size by its short edge (TouchNX style).
static inline uint32_t g3HudShortEdge(uint64_t size) {
    uint32_t width=(uint32_t)(size>>32), height=(uint32_t)size;
    return width<height ? width : height;
}
