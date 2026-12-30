// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stdatomic.h>
enum { G3GapBatch=1, G3GapAlreadyLate, G3GapRebase, G3GapOversleep, G3GapLow, G3GapCallback,
       G3GapGuestMutex, G3GapGuestCond, G3GapGuestSema, G3GapGuestSleep, G3GapGuestEqueue,
       G3GapGuestWaitUnknown, G3GapGuestWaitIncomplete };
enum { G3GapSlots=48 };
typedef struct {
    uint64_t uptime, epoch, batch, a,b,c;
    unsigned kind;
    int port;
} G3GapEvent;
typedef struct { atomic_uint state; G3GapEvent event; } G3GapSlot;
typedef struct {
    G3GapSlot slots[G3GapSlots];
    atomic_uint cursor, dropped;
} G3GapRing;
// Single attempt, no producer wait, retry loop, allocation or log.
static inline bool g3GapPut(G3GapRing *r,G3GapEvent e) {
    unsigned i=atomic_fetch_add_explicit(&r->cursor,1,memory_order_relaxed)%G3GapSlots;
    G3GapSlot *s=&r->slots[i];
    unsigned free=0;
    if(!atomic_compare_exchange_strong_explicit(&s->state,&free,1,memory_order_acquire,memory_order_relaxed)) {
        atomic_fetch_add_explicit(&r->dropped,1,memory_order_relaxed);
        return false;
    }
    s->event=e;
    atomic_store_explicit(&s->state,2,memory_order_release);
    return true;
}
// Called by exactly one off-audio-thread consumer.
static inline bool g3GapTake(G3GapRing *r,unsigned i,G3GapEvent *e) {
    G3GapSlot *s=&r->slots[i];
    if(atomic_load_explicit(&s->state,memory_order_acquire)!=2) return false;
    *e=s->event;
    atomic_store_explicit(&s->state,0,memory_order_release);
    return true;
}
static inline bool g3GapSample(uint64_t now,uint64_t *next,uint64_t span) {
    if(now<*next) return false;
    *next=now+span;
    return true;
}
static inline unsigned g3GapPaceBefore(uint64_t now,uint64_t deadline,uint64_t period) {
    if(!deadline) return 0; // cold start, not a miss
    if(now<=deadline) return 0;
    return now-deadline>8*period ? G3GapRebase : G3GapAlreadyLate;
}
static inline bool g3GapOverslept(uint64_t start,uint64_t deadline,uint64_t wake) {
    return start<deadline && wake>deadline;
}
static inline bool g3GapLongCallback(uint64_t prior,uint64_t now,uint64_t period) {
    return prior && now>prior && now-prior>3*period;
}
// If queue delivery ever interleaves, a stale sample must not move the
// last return timestamp backwards. A raced observation is expendable.
static inline bool g3GapAdvanceCallback(_Atomic uint64_t *stamp,uint64_t now,uint64_t *prior) {
    uint64_t old=atomic_load_explicit(stamp,memory_order_relaxed);
    if(now<=old || !atomic_compare_exchange_strong_explicit(stamp,&old,now,memory_order_relaxed,memory_order_relaxed))
        return false;
    *prior=old;
    return true;
}
#ifdef G3_AUDIO_GAP_RUNTIME
bool g3_audio_gap_enabled(void);
void g3_audio_gap_configure(bool enabled); // game-start UI only
void g3_audio_gap_record(G3GapEvent event);
#endif
