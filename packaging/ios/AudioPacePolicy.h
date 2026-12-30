// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>

// 48 kHz Play ports produce 256..2048 frames. Keep about 43 ms of PCM
// including the block being submitted, even on larger guest quanta.
enum { G3AudioReserveFrames=2048, G3AudioFadeFrames=96 };
static inline int g3AudioReserve(int frames) {
    return (G3AudioReserveFrames+frames-1)/frames;
}

// Recover lost time gradually. A late wake must not let the output thread
// lap the mixer's two halves. Keep the periodic clock separate from this
// floor so ordinary wake jitter doesn't accumulate into permanent drift.
static inline uint64_t g3AudioWake(uint64_t deadline,uint64_t previous,uint64_t period) {
    uint64_t earliest=previous+period*17/20;
    return previous && earliest>deadline ? earliest : deadline;
}
