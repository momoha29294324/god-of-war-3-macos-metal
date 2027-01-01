// SPDX-License-Identifier: GPL-2.0-or-later
// nxnative's producer/consumer scheduler. See third_party/nxnative/README.md.
// A replay generation is the outer limit of a batch. No pending PM4 action
// (ZPASS, EOP, readback, query or flip) may be carried into the next one.
#pragma once
#include <os/lock.h>
#include <objc/runtime.h>
#include <time.h>
#include "ReplayTiming.h"
#include "third_party/nxnative/dm/gfx/nvn/rx_res_op.inc"

// Profiling only. A physical batch keeps the last options object and its
// feedback handler. No pointer into a recyclable flight crosses threads.
@interface G3CommitClock : NSObject {
@public
    uint64_t ready;
    G3ProducerTimes job;
    _Atomic uint64_t encoded,submit;
}
@end
@implementation G3CommitClock
@end
static char g3ClockKey;
static G3CommitClock *g3StartClock(MTL4CommitOptions *options) {
    G3CommitClock *clock=[G3CommitClock new];
    objc_setAssociatedObject(options,&g3ClockKey,clock,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    clock->ready=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
#if G3_PLAY_ASPECT
    clock->job=g3ProducerTimes;
#endif
    return clock;
}
static void g3CommandEncoded(MTL4CommitOptions *options) {
    G3CommitClock *clock=objc_getAssociatedObject(options,&g3ClockKey);
    if (clock) atomic_store(&clock->encoded,clock_gettime_nsec_np(CLOCK_UPTIME_RAW));
}
static void g3CommandSubmitting(MTL4CommitOptions *options) {
    G3CommitClock *clock=objc_getAssociatedObject(options,&g3ClockKey);
    if (clock) atomic_store(&clock->submit,clock_gettime_nsec_np(CLOCK_UPTIME_RAW));
}

// One producer per set. As in res_q_put, keep additions alive without
// mutating a set while the encode thread applies it in queue.commit.
// Only the commit path needs the shared lock. Reuse the allocation vector.
static void *realloc_or_die(void *p,size_t n,const char *tag) {
    void *out=realloc(p,n);
    if (!out) MDIE("out of memory for %s",tag);
    return out;
}
@interface G3QueuedSet : NSObject {
@public
    id<MTLResidencySet> real;
    res_op *ops;
    size_t used,capacity,published;
    // A flight only grows until its terminal fence. Keep the retained
    // prefix (and thus the identity cache) across all its segment cuts.
    // Entries borrow their identity from the retained pending operations.
    // A collision only causes another add, never a missing allocation.
    const void *pendingAdds[256];
    unsigned kept; // retirements since the real set was last emptied
}
@end
// Successive flights bind nearly the same textures. Emptying and refilling the
// real set costs a kernel update per flight. Keep its contents for a few
// retirements: extra resident allocations are harmless, and a released one
// leaves within G3KeptFlights reuses. Only new allocations need a commit.
enum { G3KeptFlights=32, G3KeptAllocations=1024 };
static bool g3KeepResidency(void) {
    static int keep=-1;
    if (keep<0) keep=g3RenderSwitch("G3_KEEP_RESIDENCY",false);
    return keep;
}
static void g3SetPut(G3QueuedSet *s,id<MTLAllocation> obj,int adding);
#define g_res_q s->ops
#define g_res_qn s->used
#define g_res_qcap s->capacity
#define res_q_put(r,add) g3SetPut(G3QueuedSet *s,r,add)
#include "third_party/nxnative/dm/gfx/nvn/rx_res_put.inc"
#undef res_q_put
#undef g_res_qcap
#undef g_res_qn
#undef g_res_q

@implementation G3QueuedSet
static inline unsigned g3AllocationSlot(id<MTLAllocation> r) {
    uintptr_t bits=(uintptr_t)(__bridge void *)r;
    return ((bits>>4)^(bits>>12))&255;
}
- (void)addAllocation:(id<MTLAllocation>)r {
    unsigned i=g3AllocationSlot(r);
    if (r && pendingAdds[i]==(__bridge void *)r) return;
    pendingAdds[i]=(__bridge void *)r;
    g3SetPut(self,r,1);
}
- (void)removeAllocation:(id<MTLAllocation>)r {
    if (published) MDIE("removing an allocation from a published Metal flight");
    pendingAdds[g3AllocationSlot(r)]=NULL;
    g3SetPut(self,r,0);
}
- (void)discardPending {
    res_op *q=ops;
    size_t n=used;
    published=used=0;
    memset(pendingAdds,0,sizeof pendingAdds);
#include "third_party/nxnative/dm/gfx/nvn/rx_res_drop.inc"
}
- (void)removeAllAllocations {
    [self discardPending];
    os_unfair_lock_lock(&g_res_commit_mu);
    if (g3KeepResidency() && ++kept<G3KeptFlights && real.allocationCount<G3KeptAllocations) {
        os_unfair_lock_unlock(&g_res_commit_mu);
        return;
    }
    kept=0;
    [real removeAllAllocations];
    [real commit];
    os_unfair_lock_unlock(&g_res_commit_mu);
}
- (void)commit {
    if (used==published) return;
    if (published) MDIE("synchronous mutation of a published Metal flight");
    res_op *q=ops;
    size_t n=used;
    id<MTLResidencySet> g_res=real;
    os_unfair_lock_lock(&g_res_commit_mu);
#include "third_party/nxnative/dm/gfx/nvn/rx_res_apply.inc"
    os_unfair_lock_unlock(&g_res_commit_mu);
    [self discardPending];
}
- (void)dealloc { [self discardPending]; free(ops); }
@end
static id<MTLResidencySet> g3PendingSet(id<MTLResidencySet> set) {
    G3QueuedSet *s=[G3QueuedSet new];
    s->real=set;
    return (id)s;
}
static id<MTLResidencySet> g3RealSet(id<MTLResidencySet> set) {
    return [set isKindOfClass:G3QueuedSet.class] ? ((G3QueuedSet *)set)->real : set;
}

// Only rec_thread touches this pointer. The scheduler may hold intermediate
// buffers, but never a terminal buffer, so every merged batch has one flight.
static id<MTLResidencySet> g3DirtyFlight;
static uint64_t g3ResAdds,g3ResUpdates,g3ResTime;

// The producer can grow/realloc ops immediately after recording the cut.
// Snapshot only new pointers. Their +1s stay in ops until fence retirement.
// Persistent arena additions/removals still use the ordered synchronous path.
static NSData *g3FlightAdditions(G3QueuedSet *s) {
    size_t count=s->used-s->published;
    if (!count) return nil;
    NSMutableData *data=[NSMutableData dataWithLength:count*sizeof(id)];
    if (!data) MDIE("out of memory for Metal flight residency");
    __unsafe_unretained id<MTLAllocation> *items=(__unsafe_unretained id<MTLAllocation> *)data.mutableBytes;
    for (size_t i=0;i<count;i++) {
        res_op op=s->ops[s->published+i];
        if (!op.add) MDIE("expected append-only Metal flight residency");
        items[i]=(__bridge id<MTLAllocation>)op.o;
    }
    s->published=s->used;
    return data;
}

// GNM allocation writes are synchronous. No NVN shadow-copy queue.
// A held segment has no guest callback. Its only effects are GPU stats
// and failure reporting, both measured exactly once per physical commit.
typedef MTL4CommitOptions DmCommitFB;
static id<MTL4CommandQueue> g_q4;
static _Atomic uint64_t g_sub_cmt;
static bool g3MergeEnabled;
static uint64_t g3Buffers,g3Commits,g3Held;
static int rx_merge_on(void) { return g3MergeEnabled; }
#include "third_party/nxnative/dm/gfx/nvn/rec_note.inc"
#include "third_party/nxnative/dm/gfx/nvn/rx_types.inc"
static const uint64_t hold=0;
#include "third_party/nxnative/dm/gfx/nvn/rx_progress.inc"
#include "third_party/nxnative/dm/gfx/nvn/rx_cut.inc"
#include "third_party/nxnative/dm/gfx/nvn/rx_pending.inc"

#include "third_party/nxnative/dm/gfx/nvn/rx_commit.inc"
    // Only a terminal buffer may own a timeline callback. Never fabricate
    // GPU times for individual members using a commit-wide feedback span.
    MTL4CommitOptions *options=cur ? own : g_rx_fb[n-1];
    for (int i=0;i<n;i++) {
        buffers[i]=g_rx_held_cb[i];
        g_rx_held_cb[i]=nil;
        g_rx_fb[i]=nil;
    }
    if (cur) buffers[n]=g_rx_cb;
#include "third_party/nxnative/dm/gfx/nvn/rx_seal.inc"
    if (ubc) MDIE("unexpected asynchronous GNM upload");
    if (g3DirtyFlight) {
        // Includes a timed idle flush with no current command buffer.
        uint64_t start=g3RecStats ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
        os_unfair_lock_lock(&g_res_commit_mu);
        [g3DirtyFlight commit];
        if (g3RecStats) {
            ++g3ResUpdates;
            g3ResTime+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
        }
        os_unfair_lock_unlock(&g_res_commit_mu);
        g3DirtyFlight=nil;
    }
    if (!g3RecFailed) {
        if (!g3CommitMetal4(g_q4,buffers,(NSUInteger)cnt,options,YES,NULL,^{
                os_unfair_lock_lock(&g_res_commit_mu);
                if (g3RecStats) g3CommandSubmitting(options);
            },^{
                rx_mark_locked();
                if (g3RecStats) { g3Buffers+=cnt; ++g3Commits; g3Held+=n; }
                os_unfair_lock_unlock(&g_res_commit_mu);
            })) g3RecFailed=true;
    }
#include "third_party/nxnative/dm/gfx/nvn/rx_retire.inc"

#ifdef G3_RECORD_TEST
// Observe published segments without waking the worker or flushing it.
bool g3TestPublished(uint64_t *buffers,uint64_t *held) {
    if (atomic_load_explicit(&g_rx_queued,memory_order_acquire)) return false;
    os_unfair_lock_lock(&g_res_commit_mu);
    *buffers=g3Buffers; *held=g3Held;
    os_unfair_lock_unlock(&g_res_commit_mu);
    return true;
}
#endif
