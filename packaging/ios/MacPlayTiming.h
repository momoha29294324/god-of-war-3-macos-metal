// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "PlayFrameRate.h"

// Match the desktop movie detector's 250 ms hold across decoded pictures.
static inline bool g3MacCanUnlock(int limit,unsigned hold,bool variable,uint64_t now,uint64_t picture) {
    return (!limit || limit>60) && hold==1 && variable &&
           (!picture || (now>picture && now-picture>250000000ull));
}

typedef struct { double previous; } G3MacClock;

// The stock step floors short intervals at 1/59.94 s. Average adjacent
// *measured* intervals instead. Each contributes half to each of two steps,
// so early/late pairs do not advance the simulation twice for one long tick.
// Discard history on fixed steps, pauses and the game's four-frame stall cap.
static inline float g3MacVariableStep(G3MacClock *clock,float original,double elapsed,bool active) {
    if (!active || !(elapsed>0 && elapsed<=4.0/59.94) || !(original>0)) {
        clock->previous=0;
        return original;
    }
    double step=clock->previous ? (clock->previous+elapsed)*0.5 : elapsed;
    clock->previous=elapsed;
    return (float)step;
}
