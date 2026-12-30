// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

// Main-queue launch identity. A dismissed attempt cannot show or close a
// later attempt's overlay, including when a worker outlives its UI budget.
typedef struct { uint64_t serial, active; } G3PreparationAttempt;
static inline uint64_t g3PreparationBegin(G3PreparationAttempt *state) {
    if (!++state->serial) ++state->serial;
    return state->active=state->serial;
}
static inline bool g3PreparationMatches(G3PreparationAttempt state,uint64_t attempt) {
    return attempt && state.active==attempt;
}
static inline bool g3PreparationFinish(G3PreparationAttempt *state,uint64_t attempt) {
    if (!g3PreparationMatches(*state,attempt)) return false;
    state->active=0;
    return true;
}
