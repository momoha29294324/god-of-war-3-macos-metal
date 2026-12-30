// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

enum {
    G3WindowNormal=192u<<20, G3WindowTight=64u<<20, G3WindowStep=32u<<20,
    G3HeadroomCritical=256u<<20, G3HeadroomLow=512u<<20, G3HeadroomGoal=768u<<20,
    G3PressureTrimLimit=64
};
typedef enum { G3MemoryNormal, G3MemoryWarning, G3MemoryCritical } G3MemoryLevel;
typedef struct {
    uint64_t windowLimit, nextTrim;
    unsigned healthy;
    G3MemoryLevel previous;
    bool criticalHeadroom;
} G3CachePressure;

static inline void g3ConstrainWindows(G3CachePressure *state) {
    state->windowLimit=G3WindowTight;
    state->healthy=0;
}

// Called on the existing 100 ms replay sweep, never from the OS callback.
// Require ten healthy observations per step. Elapsed time in the background
// cannot grant a full cache, and raising a limit never allocates a buffer.
static inline uint64_t g3CacheSweep(G3CachePressure *state,uint64_t now,uint64_t available,
                                    G3MemoryLevel level,uint64_t charged,uint64_t budget) {
    const bool critical=available<G3HeadroomCritical;
    const bool escalated=level>state->previous || (critical && !state->criticalHeadroom);
    state->criticalHeadroom=critical;
    state->previous=level;
    if (level!=G3MemoryNormal || available<G3HeadroomLow) {
        g3ConstrainWindows(state);
        if (!escalated && (available>=G3HeadroomLow || now<state->nextTrim)) return 0;
        state->nextTrim=now+1000000000ull;
        uint64_t floor=level==G3MemoryCritical ? G3HeadroomCritical : G3HeadroomLow;
        return G3HeadroomGoal-(available<floor ? available : floor);
    }
    state->nextTrim=0;
    if (available<G3HeadroomGoal || charged>=budget/10*9 || budget-charged<G3WindowStep) {
        state->healthy=0;
    } else if (state->windowLimit<G3WindowNormal && ++state->healthy==10) {
        state->windowLimit+=G3WindowStep;
        state->healthy=0;
    }
    return 0;
}
