// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct { unsigned volumeFlip,d2Flip; } G3BattleC1Flight;
typedef struct {
    unsigned intro,skip,candidate,transfer,volumeCommit,volumeGPU,d2Commit,d2GPU;
    unsigned volumeFlip,d2Flip;
    uint64_t candidateBytes,volumeFence,d2Fence;
} G3BattleC1;

static inline bool g3C1Candidate(G3BattleC1 *s,unsigned output,uint64_t bytes) {
    if (s->candidate || !s->intro || !s->skip ||
        output<s->skip || output>6000 || bytes<1000000) return false;
    s->candidate=output; s->candidateBytes=bytes; return true;
}

static inline void g3C1Record(G3BattleC1 *s,G3BattleC1Flight flight,uint64_t fence,bool gpu) {
    if (s->intro && flight.volumeFlip>=s->intro && (!s->volumeFence || s->volumeFence==fence)) {
        s->volumeFlip=flight.volumeFlip; s->volumeFence=fence;
        if (gpu) s->volumeGPU=1; else s->volumeCommit=1;
    }
    if (s->candidate && flight.d2Flip>=s->candidate && (!s->d2Fence || s->d2Fence==fence)) {
        s->d2Flip=flight.d2Flip; s->d2Fence=fence;
        if (gpu) s->d2GPU=1; else s->d2Commit=1;
    }
}

static inline bool g3C1Verified(const G3BattleC1 *s) {
    return s->intro && s->skip>s->intro && s->candidate>=s->skip && s->candidate<=6000 &&
        s->volumeCommit && s->volumeGPU && s->d2Commit && s->d2GPU &&
        s->transfer>=s->volumeFlip && s->d2Flip>=s->transfer &&
        s->d2Flip>=s->candidate && s->d2Flip-s->candidate<=120 &&
        s->volumeFence && s->d2Fence>=s->volumeFence;
}
