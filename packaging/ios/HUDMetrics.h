// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <math.h>
#include <stdint.h>

// TouchNX nxnative's 30 s slow-frame window, using only confirmed originals.
// Keep one extra timestamp across the boundary for the first interval.
// The normal insertion is O(1); late Metal callbacks can split a gap.
enum { G3HUDHistory=4096 }; // > 30 s at 120 Hz
typedef struct {
    double shown[G3HUDHistory];
    unsigned first, count, target;
} G3HUDHistoryWindow;
static inline void g3HUDOriginal(G3HUDHistoryWindow *h,double time,unsigned target) {
    if (!target || !(time>0) || !isfinite(time)) return;
    if (h->target!=target) {
        h->target=target;
        h->count=0;
    }
    if (h->count==G3HUDHistory) {
        if (time<=h->shown[h->first]) return;
        h->first=(h->first+1)%G3HUDHistory;
        --h->count;
    }
    unsigned slot=h->first+h->count;
    while (slot>h->first && h->shown[(slot-1)%G3HUDHistory]>time) {
        h->shown[slot%G3HUDHistory]=h->shown[(slot-1)%G3HUDHistory];
        --slot;
    }
    h->shown[slot%G3HUDHistory]=time;
    ++h->count;
}
static inline double g3HUDSlowPercent(const G3HUDHistoryWindow *h,double now,unsigned hz) {
    if (!h->target || h->count<2) return -1;
    // Fractional rates alternate holds. Allow the longer scheduled hold.
    double period=hz ? ceil((double)hz/h->target)/hz : 1.0/h->target;
    unsigned slow=0,total=0;
    for (unsigned i=h->first+h->count-1;i>h->first;--i) {
        double end=h->shown[i%G3HUDHistory];
        if (end<=now-30) break;
        if (end>now) continue;
        double gap=end-h->shown[(i-1)%G3HUDHistory];
        slow+=gap>1.5*period+1e-6;
        ++total;
    }
    return total ? 100.0*slow/total : -1;
}

typedef struct {
    double time;
    uint64_t draws, replayNS, invalid, flows, flowNS;
} G3HUDGPUCounters;
typedef struct { double load, drawMS, flowMS; } G3HUDGPU;

static inline G3HUDGPU g3HUDGPURead(G3HUDGPUCounters *previous,G3HUDGPUCounters next) {
    G3HUDGPU result={-1,-1,-1};
    G3HUDGPUCounters base=*previous;
    *previous=next;
    double elapsed=next.time-base.time;
    if (!(base.time>0 && elapsed>=.25 && elapsed<1.5) ||
        next.draws<base.draws || next.replayNS<base.replayNS ||
        next.flows<base.flows || next.flowNS<base.flowNS) return result;
    double draw=(next.replayNS-base.replayNS)/1e6,flow=(next.flowNS-base.flowNS)/1e6;
    if (next.flows>base.flows && flow>0) result.flowMS=flow/(next.flows-base.flows);
    if (base.invalid!=next.invalid) return result;
    if (next.draws>base.draws && draw>0) result.drawMS=draw/(next.draws-base.draws);
    // GPU spans can overlap across queues. This estimates application load.
    if (draw+flow>0) result.load=fmin(100,(draw+flow)/(10*elapsed));
    return result;
}
