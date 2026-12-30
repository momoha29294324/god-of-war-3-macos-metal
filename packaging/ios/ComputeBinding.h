// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

// One V# resolves to a virtual and physical byte range. Overlapping ranges
// from the same backing object must share one staging allocation.
typedef struct {
    uintptr_t address;
    uint64_t physical, bytes;
    int fd;
    unsigned root;
} G3ComputeView;
typedef struct { uint64_t lo,hi; int fd; } G3ComputeSpan;

static inline unsigned g3ComputeRoot(const G3ComputeView *views,unsigned i) {
    while (views[i].root!=i) i=views[i].root;
    return i;
}
static inline bool g3ComputeOverlap(uint64_t a,uint64_t an,uint64_t b,uint64_t bn) {
    return a<b+bn && b<a+an;
}
static inline bool g3ComputePlan(G3ComputeView *views,unsigned count,G3ComputeSpan *spans) {
    if (!views || !spans || count>12) return false;
    for (unsigned i=0;i<count;i++) {
        spans[i]=(G3ComputeSpan){0};views[i].root=i;
        if (!views[i].bytes) continue;
        if (views[i].fd<0 || views[i].bytes>32u*1024*1024 ||
            views[i].physical>UINT64_MAX-views[i].bytes) return false;
        for (unsigned j=0;j<i;j++) {
            if (!views[j].bytes || views[j].fd!=views[i].fd ||
                !g3ComputeOverlap(views[j].physical,views[j].bytes,views[i].physical,views[i].bytes)) continue;
            views[g3ComputeRoot(views,i)].root=g3ComputeRoot(views,j);
        }
    }
    for (unsigned i=0;i<count;i++) {
        if (!views[i].bytes) continue;
        G3ComputeSpan *span=&spans[g3ComputeRoot(views,i)];
        uint64_t end=views[i].physical+views[i].bytes;
        if (!span->hi) *span=(G3ComputeSpan){views[i].physical,end,views[i].fd};
        else {if (views[i].physical<span->lo) span->lo=views[i].physical;if (end>span->hi) span->hi=end;}
    }
    for (unsigned i=0;i<count;i++) if (spans[i].hi-spans[i].lo>32u*1024*1024) return false;
    return true;
}
