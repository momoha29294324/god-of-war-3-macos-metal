// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <math.h>
#include <stdbool.h>
#include <stdint.h>

// One pending retained invalidation, at most two actual terminal GPU
// submissions owned by the presenter across link/resize/scene transitions.
enum { G3Link30MaxInFlight = 2 };
typedef struct {
    uint64_t picture;
    bool retained,bridged;
    double lastTarget,nextTarget,lastCallback,callbackInterval;
} G3Link30Phase;
static inline bool g3Link30Pending(G3Link30Phase state,uint64_t picture) {
    return picture && (state.retained || picture!=state.picture);
}
// Observe callbacks even when there is no new picture. A callback that was
// missed must not stretch the nearest-tick window to cover multiple ticks.
static inline bool g3Link30Observe(G3Link30Phase *state,double target,double interval) {
    if (!isfinite(target) || target<=0 || target<=state->lastCallback) return false;
    const double gap=target-state->lastCallback;
    const bool explicitPeriod=isfinite(interval) && interval>0 && interval<=1.0/30.0;
    // Metal supplies targets only. One missing 60 Hz callback looks like a
    // 30 Hz period. Doubling the tolerance would skip a second slot in
    // Admit (ticks 0,3,6 instead of 0,3,5). Trust a second long interval
    // for a real rate change, or the fallback link's explicit period.
    state->bridged=!explicitPeriod && !state->bridged && state->lastCallback>0 &&
                   fabs(state->callbackInterval-1.0/60.0)<.001 && fabs(gap-1.0/30.0)<.002;
    if (explicitPeriod)
        state->callbackInterval=interval;
    else if (!state->bridged && state->lastCallback>0 && gap<=1.0/30.0+.002)
        state->callbackInterval=fmin(gap,1.0/30.0);
    state->lastCallback=target;
    return true;
}
// Give the first lone snapshot one source period to build a reserve.
// The display clock drains it even if no further game frame arrives.
static inline bool g3Link30Prime(G3Link30Phase *state,bool buffered,bool pair,double target) {
    if (state->lastTarget>0) return false;
    if (!buffered || pair) { state->nextTarget=0; return false; }
    if (state->nextTarget>0) return false;
    state->nextTarget=target+1.0/30.0;
    return true;
}
static inline bool g3Link30Due(G3Link30Phase state,double target) {
    if (!isfinite(target) || target<=0 || target<=state.lastTarget) return false;
    // Use the nearest physical tick to the independent 30Hz phase; on
    // non-multiple rates the gaps alternate rather than locking to a divisor.
    return state.nextTarget<=0 || target+.5*state.callbackInterval>=state.nextTarget;
}
static inline void g3Link30Admit(G3Link30Phase *state,uint64_t picture,double target) {
    const double period=1.0/30.0;
    state->picture=picture; state->retained=false; state->lastTarget=target;
    // A late source can use the intermediate 60 Hz tick. Start the next
    // 30 FPS slot there instead of catching up just one tick later.
    const bool halfStep=fabs(state->callbackInterval-period*.5)<.001 &&
                        target-state->nextTarget>period*.25;
    // Do not accumulate debt during a stalled display or an idle guest.
    // For a short missed tick, skip elapsed slots rather than issuing a burst.
    if (state->nextTarget<=0 || halfStep || target-state->nextTarget>2*period)
        state->nextTarget=target+period;
    else {
        state->nextTarget+=period;
        if (state->nextTarget<=target+.5*state->callbackInterval)
            state->nextTarget+=period;
    }
    if (state->nextTarget<=target+.5*state->callbackInterval)
        state->nextTarget=target+period;
}
static inline void g3Link30Invalidate(G3Link30Phase *state) { state->retained=true; }

// Only count successful, distinct submissions. When pictures arrive just
// after a 30 Hz callback, ask for an intermediate opportunity, keeping the
// same admission limit. Avoid switching for isolated hitches or idle scenes.
typedef struct {
    double elapsed;
    unsigned intervals,stable,spare;
    bool fine,slow;
} G3Link30Cadence;
static inline unsigned g3Link30Request(G3Link30Cadence *s,double gap,uint64_t copies) {
    if (!copies || !isfinite(gap) || gap<=0 || gap>.1) {
        s->elapsed=0;
        s->intervals=s->stable=s->spare=0;
        return 0;
    }
    // Count time, not missed callbacks. A 20 FPS source has alternating
    // 33/67 ms gaps at 30 Hz, but uniform 50 ms gaps at 60 Hz.
    s->elapsed+=gap;
    if (copies>1) ++s->spare;
    if (++s->intervals<30) return 0;
    double elapsed=s->elapsed;
    unsigned spare=s->spare;
    s->elapsed=0;
    s->intervals=s->spare=0;
    if (!s->fine) {
        if (elapsed<1.05 || elapsed>1.52) return 0;
        s->fine=true;
        return 60;
    }
    // A 33 FPS burst can still be followed by 25 FPS combat. Keep the
    // intermediate tick until at least one in three intervals has an
    // extra source (40 or more copies per 30 presents). A stalled scene
    // can back off independently, never by adding fast and slow windows.
    const bool slow=elapsed>=1.60;
    if (!slow && (elapsed>1.025 || spare<10)) { s->stable=0; return 0; }
    if (slow!=s->slow) s->stable=0;
    s->slow=slow;
    if (++s->stable<3) return 0;
    *s=(G3Link30Cadence){0};
    return 30;
}

// Diagnostics only: request cadence and real presented cadence are separate.
typedef struct { double first,last,maxGap; unsigned count,bridged; } G3Link30Targets;
static inline bool g3Link30TargetNote(G3Link30Targets *w,double target) {
    if (!isfinite(target) || target<=0 || target<=w->last) return false;
    if (!w->count) w->first=target;
    else if (target-w->last>w->maxGap) w->maxGap=target-w->last;
    w->last=target;
    return ++w->count==120;
}
