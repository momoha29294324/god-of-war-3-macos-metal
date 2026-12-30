// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "SceneSize.h"

typedef struct {
    uint64_t start, last, renders, gpu, invalid;
    uint64_t shortStart, shortRenders, shortGPU;
    unsigned pressure, slow, fast, preset, target;
} G3AdaptiveScene;

// Express the selected pixel limit in the same 16:9 base heights as the
// presets, including the extra vertical field on a 4:3 display.
static inline unsigned g3AdaptiveCeiling(G3PlayExtent limit) {
    unsigned base=(limit.width*9+8)/16;
    return base<limit.height ? base : limit.height;
}

static inline G3PlayExtent g3AdaptiveExtent(unsigned preset,G3PlayExtent limit) {
    unsigned ceiling=g3AdaptiveCeiling(limit);
    if (preset>=ceiling) return limit;
    unsigned w=g3SceneEdge(limit.width,ceiling,preset);
    unsigned h=g3SceneEdge(limit.height,ceiling,preset);
    return (G3PlayExtent){w ? w : 1,h ? h : 1};
}

// Keep the original low-resolution steps. Allow a light scene to climb
// all the way to the exact selected size, including non-preset limits.
static inline unsigned g3NextSceneStep(unsigned height) {
    if (height==540) return 720;
    if (height==900) return 1080;
    return height*5/4;
}

static inline unsigned g3AdaptiveLevel(unsigned preset,unsigned ceiling,bool up) {
    unsigned previous=360;
    for (unsigned step=432;step<ceiling;step=g3NextSceneStep(step)) {
        if (up && step>preset) return step;
        if (!up && step>=preset) break;
        previous=step;
    }
    return up || ceiling<360 ? ceiling : previous;
}

// Compare both time measurements with the same fraction of a source frame.
// Only scale the thresholds, never the timeouts or the guest clock.
static inline uint64_t g3AdaptiveBudget(uint64_t nsAt60,unsigned target) {
    return nsAt60*60/target;
}

// Sample completed game draws, independent of HUD, repeat flips and display
// rate. GPU feedback can straddle a window, so require sustained pressure.
// A switch drains outstanding work. Ignore its cost and long loading gaps.
static inline unsigned g3AdaptiveStep(G3AdaptiveScene *s,unsigned ceiling,uint64_t now,uint64_t renders,
                                      uint64_t gpu,uint64_t invalid,bool fastTopStep,unsigned sourceFPS) {
    // Fixed-step movies, low caps and unlocked replay retain the 60 Hz policy.
    const unsigned target=sourceFPS==120 || sourceFPS==80 ? sourceFPS : 60;
    // Do not stay below the usual floor after leaving a small custom limit.
    unsigned preset=s->preset<360 ? 432 : s->preset;
    if (preset>ceiling) preset=ceiling;
    if (preset!=s->preset || target!=s->target) s->start=0;
    if (!s->start || now<=s->last || now-s->last>250000000 || renders<s->shortRenders ||
        invalid!=s->invalid || gpu<s->shortGPU) {
        *s=(G3AdaptiveScene){.start=now,.last=now,.renders=renders,.gpu=gpu,.invalid=invalid,.preset=preset,
                             .shortStart=now,.shortRenders=renders,.shortGPU=gpu,.target=target};
        return preset;
    }
    s->last=now;
    // At 20 FPS two full windows would keep a heavy scene over budget for
    // three seconds. Require two separate bursts so a lone hitch can't resize.
    const uint64_t n=renders-s->shortRenders;
    if (n>=6) {
        const uint64_t wallNs=(now-s->shortStart)/n, gpuNs=(gpu-s->shortGPU)/n;
        // A light menu can promote the Mac to 540p or above. The first
        // battle can consume most of the GPU budget while missing the
        // 22 ms trigger. Recover one step without rushing to 360p.
        const bool topHeavy=fastTopStep && preset>=540 &&
            wallNs>=g3AdaptiveBudget(19000000,target) && gpuNs>=g3AdaptiveBudget(14000000,target);
        const bool severe=wallNs>=g3AdaptiveBudget(33000000,target) && gpuNs>=g3AdaptiveBudget(25000000,target);
        const bool heavy=wallNs>=g3AdaptiveBudget(22000000,target) && gpuNs>=g3AdaptiveBudget(17000000,target);
        const unsigned pressure=severe ? 2 : (topHeavy || heavy) ? 1 : 0;
        if (pressure && s->pressure && preset>360) {
            // Skip a second drain and texture migration under severe load.
            unsigned next=g3AdaptiveLevel(preset,ceiling,false);
            if (pressure==2 && s->pressure==2) next=g3AdaptiveLevel(next,ceiling,false);
            *s=(G3AdaptiveScene){.preset=next};
            return next;
        }
        if (pressure) s->fast=0;
        s->pressure=pressure;
        s->shortStart=now;
        s->shortRenders=renders;
        s->shortGPU=gpu;
    }
    const uint64_t count=renders-s->renders;
    if (count<30 && now-s->start<2000000000) return preset;
    unsigned next=preset;
    if (count>=12) {
        const uint64_t wallNs=(now-s->start)/count, gpuNs=(gpu-s->gpu)/count;
        // Don't sacrifice resolution for a CPU stall or a paced cutscene.
        s->slow=wallNs>g3AdaptiveBudget(17500000,target) && gpuNs>g3AdaptiveBudget(14000000,target)
            ? (s->slow<2 ? s->slow+1 : 2) : 0;
        // Moving up costs up to 1.78x the pixels. Reserve that headroom.
        s->fast=wallNs<g3AdaptiveBudget(17000000,target) && gpuNs && gpuNs<g3AdaptiveBudget(9500000,target)
            ? (s->fast<8 ? s->fast+1 : 8) : 0;
        if (s->slow>=2 && preset>360) next=g3AdaptiveLevel(preset,ceiling,false);
        if (s->fast>=8 && preset<ceiling) next=g3AdaptiveLevel(preset,ceiling,true);
    } else {
        *s=(G3AdaptiveScene){.preset=preset};
        return preset;
    }
    if (next!=preset) *s=(G3AdaptiveScene){.preset=next};
    else { s->start=now; s->renders=renders; s->gpu=gpu; }
    return next;
}
