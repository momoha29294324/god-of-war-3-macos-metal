// SPDX-License-Identifier: GPL-2.0-or-later
// Queue-local adapter for nxnative vis_take and rp_begin_ex. The CP has
// one producer but its dispatch queue may move between threads.
#pragma once
#include "third_party/nxnative/dm/gfx/nvn/visibility_types.inc"

typedef struct {
    vis_buf ring[VIS_RING];
    int n, current;
    __strong id<MTLBuffer> buf;
    uint32_t used, dirty[VIS_RING];
    BOOL readers[VIS_RING];
    uint64_t done;
    __strong id<MTLDevice> device;
    __strong id<MTLResidencySet> resident;
} G3VisibilityPool;

static _Thread_local G3VisibilityPool *g3Vis;
#define g_vis_ring (g3Vis->ring)
#define g_vis_ring_i (g3Vis->current)
#define g_vis_ring_n (g3Vis->n)
#define g_vis (g3Vis->buf)
#define g_vis_n (g3Vis->used)
#define g_dev (g3Vis->device)
#define g_done (g3Vis->done)
#define res_add(b) do { if (b) [g3Vis->resident addAllocation:(b)]; } while (0)
#include "third_party/nxnative/dm/gfx/nvn/visibility_take.inc"
#undef res_add

static void g3VisBegin(G3VisibilityPool *pool) {
    g3Vis=pool;
    g_vis=nil;
    g_vis_n=0;
#include "third_party/nxnative/dm/gfx/nvn/visibility_begin.inc"
    g3Vis=NULL;
}

static id<MTLBuffer> g3VisBuffer(G3VisibilityPool *pool, unsigned *first,
                                 id<MTLResidencySet> transient, NSMutableArray *objects) {
    g3Vis=pool;
    // Only the overflow branch in rp_begin_ex adds a transient allocation.
    // All ring buffers use the queue's persistent residency set in vis_take.
#define res_add(b) do { if (b) { [transient addAllocation:(b)]; [objects addObject:(b)]; } } while (0)
#define defer_obj_release(b) ((void)(b)) // held by the flight until retire
#include "third_party/nxnative/dm/gfx/nvn/visibility_pass.inc"
#undef defer_obj_release
#undef res_add
    g3Vis=NULL;
    if (!pool->buf.contents) return nil;
    // Only the contiguous prefix consumed by the previous owner can
    // contain GPU counts. New and overflow buffers get a full first clear.
    if (!pool->used) {
        unsigned n=VIS_SLOTS;
        if (pool->current>=0 && pool->ring[pool->current].buf==pool->buf)
            n=pool->dirty[pool->current] ?: VIS_SLOTS;
        memset(pool->buf.contents,0,n*sizeof(uint64_t));
    }
    *first=pool->used;
    return pool->buf;
}

static BOOL g3VisConsume(G3VisibilityPool *pool,unsigned slots) {
    if (!pool->buf || slots>VIS_SLOTS-pool->used) return NO;
    pool->used+=slots;
    // A transient overflow buffer must not shrink the full ring prefix.
    if (pool->current>=0 && pool->ring[pool->current].buf==pool->buf)
        pool->dirty[pool->current]=pool->used;
    return YES;
}

// The serial CP only borrows sealed results. No other thread chooses or
// clears ring entries. Overflow buffers are retained by the consuming
// batch and are never selected by vis_take.
static inline void g3VisHoldReader(G3VisibilityPool *pool,id<MTLBuffer> counts) {
    for (int i=0;i<pool->n;i++) if (pool->ring[i].buf==counts) {
        pool->readers[i]=YES;
        pool->ring[i].fence=UINT64_MAX;
        return;
    }
}

static inline void g3VisReleaseReaders(G3VisibilityPool *pool,uint64_t last) {
    for (int i=0;i<pool->n;i++) if (pool->readers[i]) {
        pool->ring[i].fence=last;
        pool->readers[i]=NO;
    }
}

static void g3VisSeal(G3VisibilityPool *pool,uint64_t fence) {
    g3Vis=pool;
#include "third_party/nxnative/dm/gfx/nvn/visibility_seal.inc"
    g3Vis=NULL;
}
#undef g_done
#undef g_dev
#undef g_vis_n
#undef g_vis
#undef g_vis_ring_n
#undef g_vis_ring_i
#undef g_vis_ring
