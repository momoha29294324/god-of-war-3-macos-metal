// SPDX-License-Identifier: MIT
// Explicit-rate policy and midpoint clock from nxnative nvn_fg.inc.
#pragma once
#include <math.h>
#include <string.h>

enum { FG_TICK_EMPTY, FG_TICK_ORIGINAL, FG_TICK_GENERATED };
typedef struct {
    double last, intervals[8], fps, stable_since;
    int samples, have_last, target, mode, stable;
} G3FGCadence;

static inline int fg_screen_rate(int hz) { return hz >= 114 ? 120 : hz == 80 ? 80 : hz >= 57 ? 60 : hz > 0 ? hz : 0; }
static inline void fg_observe(G3FGCadence *state,double now, int screen_rate, unsigned source_limit) {
    if (isfinite(now)) {
        if (state->have_last) {
            double dt = now - state->last; state->last = now;
            if (isfinite(dt) && dt > 0) {
                if (state->samples == 8) { memmove(state->intervals, state->intervals + 1, 7 * sizeof(double)); state->samples--; }
                state->intervals[state->samples++] = fmin(1. / 15, fmax(1. / 120, dt));
                if (state->samples >= 4 && !(state->samples & 1)) {
                    double sorted[8]; memcpy(sorted, state->intervals, state->samples * sizeof(double));
                    for (int i = 1; i < state->samples; i++) { double v = sorted[i]; int j = i; while (j && sorted[j - 1] > v) { sorted[j] = sorted[j - 1]; j--; } sorted[j] = v; }
                    int cut = state->samples / 4; double sum = 0; for (int i = cut; i < state->samples - cut; i++) sum += sorted[i];
                    state->fps = (state->samples - 2 * cut) / sum;
                }
            } else state->samples = 0;
        } else { state->have_last = 1; state->last = now; }
    }
    if (source_limit > 0) {
        // Explicit targets keep the display cadence through short bursts in the source.
        if (source_limit == 24) state->target = 48;
        else if (source_limit == 40 && screen_rate >= 80) state->target = 80;
        else state->target = source_limit > 30 && screen_rate == 120 ? 120 : 60;
    }
    int can_interpolate = screen_rate>=60 || (state->target == 48 && screen_rate > 0);
    state->mode = state->samples < 8 || !(state->fps > 0) ? 0 : state->fps >= state->target - fmax(1., state->target * .05) ? 1 : can_interpolate ? 3 : 2;
}
static inline int fg_frame_for_update(double target, double refresh, double original_at, double midpoint,
                               int original_ready, int generated_ready) {
    if (!original_ready) return FG_TICK_EMPTY;
    // Round both targets against the same refresh clock, with the original taking priority.
    // A midpoint can land exactly between two ticks (24 fps at 120 Hz).
    // Resolve ties consistently despite rounding of absolute timestamps.
    double boundary = target + refresh / 2 + 1e-9;
    if (boundary >= original_at) return FG_TICK_ORIGINAL;
    if (generated_ready && boundary >= midpoint && boundary < midpoint + refresh)
        return FG_TICK_GENERATED;
    return FG_TICK_EMPTY;
}

static inline double g3PairTime(double ideal, int target, double seed, double refresh) {
    if (target == 48 || target == 80) return ideal - .5 / target;
    if (seed > 0) ideal = seed + round((ideal - seed) / refresh) * refresh;
    return ideal - refresh / 2;
}
