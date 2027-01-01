// SPDX-License-Identifier: GPL-2.0-or-later
// Metal 4 adapter for seedds/nxnative nvn_rec.h. See third_party/nxnative/README.md.
// A single PM4 producer snapshots the Metal calls. Mutable guest memory is
// still read on the original path. Only Metal execution moves to rec_thread.
#pragma once
#include <objc/runtime.h>
#include <stdio.h>
#include <stdarg.h>

static __attribute__((noreturn,format(printf,1,2))) void g3RecordFatal(const char *fmt,...) {
    va_list args;
    va_start(args,fmt);
    vfprintf(stderr,fmt,args);
    va_end(args);
    fputc('\n',stderr);
    abort();
}
#define MDIE g3RecordFatal
#define MLOG(fmt,...) fprintf(stderr,"Metal 4 " fmt "\n",##__VA_ARGS__)
#include "third_party/nxnative/dm/gfx/nvn/rec_types.inc"
#undef MLOG

// The PS4 queue owns the real command buffer, allocator, events and feedback.
// A terminal note follows the queue signal for synchronous handoffs. Only teardown drains the worker.
static _Atomic int g_rx_drain, g_rx_held;
static _Atomic bool g3RecordClaimed;
static bool g3RecFailed, g3RecStats;
static unsigned g3AllocatedBlocks;
enum { G3MaxBlocks=16, G3DispatchThreads=0x10000, G3CopyAll, G3OptimizeTexture, G3Bindings };
enum { G3BindAddress, G3BindTextureID, G3BindSamplerID, G3BindingLimit=6 };
_Static_assert(2+2*G3BindingLimit<=sizeof(((rec_t *)0)->a)/sizeof(uint64_t),"record payload");
// Owned by rec_thread until the end of its current block.
static uint64_t g3BlockSavings;
static _Atomic uint64_t g3RecSavings;
static _Atomic uint64_t g3RecCPU, g3RecWait, g3RecCalls, g3RecDrains, g3RecStalls;

#include "MetalBatches.h"
#include "third_party/nxnative/dm/gfx/nvn/rec_exec.inc"
#include "third_party/nxnative/dm/gfx/nvn/rx_ready.inc"
#include "third_party/nxnative/dm/gfx/nvn/rx_end.inc"
    case G3Bindings: {
        __unsafe_unretained id<MTL4ArgumentTable> table=rec_id(a[0]);
        for (unsigned i=0;i<a[1];++i) {
            uint64_t key=a[2+2*i], value=a[3+2*i];
            switch (key&3) {
                case G3BindAddress: [table setAddress:value atIndex:key>>2]; break;
                case G3BindTextureID: [table setTexture:(MTLResourceID){value} atIndex:key>>2]; break;
                case G3BindSamplerID: [table setSamplerState:(MTLResourceID){value} atIndex:key>>2]; break;
                default: MDIE("invalid Metal argument table operation");
            }
        }
        g3BlockSavings+=a[1]-1;
        break;
    }
    case G3OptimizeTexture:
        [(id<MTL4ComputeCommandEncoder>)e optimizeContentsForGPUAccess:rec_id(a[0])];
        break;
    case G3CopyAll:
        [(id<MTL4ComputeCommandEncoder>)e copyFromTexture:rec_id(a[0]) toTexture:rec_id(a[1])];
        break;
    case G3DispatchThreads:
        [(id<MTL4ComputeCommandEncoder>)e dispatchThreads:MTLSizeMake(a[0],a[1],a[2])
            threadsPerThreadgroup:MTLSizeMake(a[3],a[4],a[5])];
        break;
#include "third_party/nxnative/dm/gfx/nvn/rec_calls.inc"
#if defined(G3_HOST_EOP_PROBE)
#include "FixedReplay.inc"
#endif

static inline void g3ExecuteRecorded(const rec_t *r) {
#if defined(G3_HOST_EOP_PROBE)
    if (fixedFrame) fixedRecord(r);
#endif
    rec_exec(r);
    if ((r->op==RO_RE_BEGIN || r->op==RO_CE_BEGIN) && !g_rx_enc) g3RecFailed=true;
}

#define rec_exec g3ExecuteRecorded
// Keep nxnative's storage and the pass-boundary flush threshold intact.
// Hand full chunks to the encoder sooner during long runs of draws.
enum { G3PublishCalls=768 };
_Static_assert(G3PublishCalls<=REC_BLK,"published chunk must fit the recorder block");
#ifdef G3_RECORD_TEST
static _Atomic unsigned g3LargestChunk;
unsigned g3TestLargestChunk(void) { return atomic_load(&g3LargestChunk); }
#endif
#include "../../src/thread_qos.h"
static int g3EncoderQos(qos_class_t wanted,int relative) {
    return pthread_set_qos_class_self_np(g3_thread_qos("dm-encode",wanted),relative);
}
#define pthread_set_qos_class_self_np g3EncoderQos
#include "third_party/nxnative/dm/gfx/nvn/rec_worker.inc"
#undef pthread_set_qos_class_self_np
#ifdef G3_RECORD_TEST
        if ((unsigned)b->n>atomic_load(&g3LargestChunk)) atomic_store(&g3LargestChunk,b->n);
#endif
        uint64_t cpu=g3RecStats ? clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) : 0;
        g3BlockSavings=0;
        // Keep upstream's autorelease pool and execution order per block.
#include "third_party/nxnative/dm/gfx/nvn/rec_execute.inc"
        if (g3RecStats) {
            g3RecCPU+=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)-cpu;
            g3RecCalls+=b->n+g3BlockSavings;
            g3RecSavings+=g3BlockSavings;
        }
// The slow allocation path and fast append path must agree on fullness.
#define REC_BLK G3PublishCalls
#include "third_party/nxnative/dm/gfx/nvn/rec_blocks.inc"
#undef rec_exec
        // Bound producer lead even if a single guest job never seals. Only
        // the slow path takes this mutex. The worker broadcasts on idle.
        if (!g_rb_free && g3AllocatedBlocks==G3MaxBlocks) {
            if (g3RecStats) ++g3RecStalls;
            while (!g_rb_free) pthread_cond_wait(&g_rb_idle,&g_rb_mu);
        }
        if (!g_rb_free) ++g3AllocatedBlocks;
#define ws_on() (g3RecStats)
#define ws_t0() (g3RecStats ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0)
#define ws_put(kind,start,blocked) do { ++g3RecDrains; if (blocked) g3RecWait+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-(start); } while (0)
#include "third_party/nxnative/dm/gfx/nvn/rec_producer.inc"
#undef REC_BLK
#undef ws_put
#undef ws_t0
#undef ws_on
#include "third_party/nxnative/dm/gfx/nvn/rec_proxy.inc"
#if defined(G3_HOST_EOP_PROBE)
#include "FixedRun.inc"
#endif
// Pack only consecutive writes to one table in the producer-owned tail.
// Every draw, barrier, table change or publication ends the run. Repeated
// slots are replayed in order. Like DmRecTable, borrow the replay's table
// until rec_drain. Strided addresses and buffer resources stay standalone.
static inline void g3PutBinding(__unsafe_unretained DmRecTable *table,unsigned kind,
                                NSUInteger index,uint64_t value) {
    uint64_t owner=(uintptr_t)(__bridge void *)table->real;
    rec_blk *b=g_rb_cur;
    rec_t *r=b && b->n ? &b->r[b->n-1] : NULL;
    if (!r || r->op!=G3Bindings || r->a[0]!=owner || r->a[1]>=G3BindingLimit) {
        r=rec_put(G3Bindings,0);
        r->a[0]=owner;
        r->a[1]=0;
    }
    unsigned offset=2+2*r->a[1]++;
    r->a[offset]=(index<<2)|kind;
    r->a[offset+1]=value;
}
@interface G3PackedTable : DmRecTable
@end
@implementation G3PackedTable
- (void)setAddress:(uint64_t)gpu atIndex:(NSUInteger)i { g3PutBinding(self,G3BindAddress,i,gpu); }
- (void)setTexture:(MTLResourceID)t atIndex:(NSUInteger)i { g3PutBinding(self,G3BindTextureID,i,t._impl); }
- (void)setSamplerState:(MTLResourceID)t atIndex:(NSUInteger)i { g3PutBinding(self,G3BindSamplerID,i,t._impl); }
@end
static id g3RecordingTable(id table,BOOL pack) {
    if (!pack) return rec_table(table);
    G3PackedTable *proxy=[G3PackedTable new];
    proxy->real=table;
    return proxy;
}

// Keep NVN's recorded RO_COMMIT path. GNM's synchronous path lives in
// MetalReplay and retains the queue's original feedback and fence ownership.
#define ubc_head() 0
#include "third_party/nxnative/dm/gfx/nvn/rx_submit.inc"
    MDIE("expected a Metal 4 command buffer stand-in");
}
#undef ubc_head

static void g3RecordClose(id proxy,MTL4CommitOptions *options,int mode,id<MTLResidencySet> set) {
    G3QueuedSet *flight=(G3QueuedSet *)set;
    NSData *adds=g3FlightAdditions(flight);
    rec_cb_block(proxy,^(id<MTL4CommandBuffer> cb) {
        if (!cb || g_rx_enc) g3RecFailed=true;
        if (!g_rx_enc) [cb endCommandBuffer];
        if (g3RecStats) g3CommandEncoded(options);
        if (adds) {
            if (g3DirtyFlight && g3DirtyFlight!=flight->real) MDIE("merged different Metal flights");
            NSUInteger count=adds.length/sizeof(id);
            const __unsafe_unretained id<MTLAllocation> *list=(const __unsafe_unretained id<MTLAllocation> *)adds.bytes;
#if defined(G3_HOST_EOP_PROBE)
            if (fixedFrame) {
                const __unsafe_unretained id *items=(const __unsafe_unretained id *)adds.bytes;
                for (NSUInteger i=0;i<count;++i) [fixedFrame->resources addObject:items[i]];
            }
#endif
            os_unfair_lock_lock(&g_res_commit_mu);
            if (g3KeepResidency()) {
                NSUInteger fresh=0;
                for (NSUInteger i=0;i<count;++i) {
                    if ([flight->real containsAllocation:list[i]]) continue;
                    [flight->real addAllocation:list[i]];
                    ++fresh;
                }
                count=fresh;
            } else [flight->real addAllocations:list count:count];
            if (count) g3DirtyFlight=flight->real;
            if (g3RecStats) g3ResAdds+=count;
            os_unfair_lock_unlock(&g_res_commit_mu);
        }
    });
    rec_commit(proxy,options,mode);
}

static void g3RecordBegin(id proxy,id<MTL4CommandBuffer> next,id<MTL4CommandAllocator> allocator,
                          id<MTLResidencySet> set,id<MTLResidencySet> arena) {
    // Successive buffers share a Metal allocator. It cannot begin the next
    // buffer on the producer while rec_thread is still ending the last one.
    rec_cb_block(proxy,^(id<MTL4CommandBuffer> unused) {
        (void)unused;
        g_rx_cb=next;
        [next beginCommandBufferWithAllocator:allocator];
        os_unfair_lock_lock(&g_res_commit_mu);
        [next useResidencySet:g3RealSet(set)];
        [next useResidencySet:g3RealSet(arena)];
        os_unfair_lock_unlock(&g_res_commit_mu);
    });
}

static void g3RecordSegment(id proxy,MTL4CommitOptions *options,BOOL copy,
                            id<MTL4CommandBuffer> next,id<MTL4CommandAllocator> allocator,
                            id<MTLResidencySet> set,id<MTLResidencySet> arena) {
    g3RecordClose(proxy,options,copy ? REC_CMT_NOW : REC_CMT_SEG,set);
    rec_publish();
    g3RecordBegin(proxy,next,allocator,set,arena);
}

// A note acknowledges queue submission including the timeline signal.
// Waiting on it never waits for GPU completion.
static BOOL g3WaitForRecordedCommit(uint64_t sequence) {
    uint64_t start=g3RecStats ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
    rec_note_wait(&g_sub_cmt,sequence);
    if (g3RecStats) { ++g3RecDrains; g3RecWait+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start; }
    return !g3RecFailed;
}

typedef enum { G3RecordSync, G3RecordQuery, G3RecordVideo } G3TerminalMode;
static BOOL g3RecordTerminal(id proxy,MTL4CommitOptions *options,id<MTLResidencySet> set,
                             G3Timeline *timeline,uint64_t sequence,G3TerminalMode mode) {
    g3RecordClose(proxy,options,REC_CMT_NOW,set);
    rec_cb_block(proxy,^(id<MTL4CommandBuffer> unused) {
        (void)unused;
        if (g3RecFailed) {
            if (mode!=G3RecordSync) [timeline fail:[NSError errorWithDomain:@"G3Record" code:2
                userInfo:@{NSLocalizedDescriptionKey:@"Metal 4 deferred submission failed"}]];
        } else {
            [g_q4 signalEvent:timeline.signal value:sequence];
        }
    });
    // Query prefixes immediately begin a successor. A registered writer
    // may be the last work in the job, so always provide its own note.
    if (mode!=G3RecordQuery) {
        rec_t *r=rec_put(RO_NOTE,0);
        r->a[0]=(uintptr_t)&g_sub_cmt;
        r->a[1]=sequence;
    }
    rec_publish();
    return mode!=G3RecordSync || g3WaitForRecordedCommit(sequence);
}

#undef MDIE

// The PS4 depth conversion uses exact grids, including partial edge groups.
@implementation DmRecEnc (G3Grid)
- (void)optimizeContentsForGPUAccess:(id)texture {
    rec_t *r=rec_put(G3OptimizeTexture,1);
    r->a[0]=rec_obj(texture);
}
- (void)copyFromTexture:(id)source toTexture:(id)destination {
    rec_t *r=rec_put(G3CopyAll,2);
    r->a[0]=rec_obj(source); r->a[1]=rec_obj(destination);
}
- (void)dispatchThreads:(MTLSize)n threadsPerThreadgroup:(MTLSize)t {
    rec_t *r=rec_put(G3DispatchThreads,0);
    r->a[0]=n.width; r->a[1]=n.height; r->a[2]=n.depth;
    r->a[3]=t.width; r->a[4]=t.height; r->a[5]=t.depth;
}
@end

@implementation DmRecCB (G3Residency)
- (void)useResidencySet:(id<MTLResidencySet>)set {
    rec_cb_block(self,^(id<MTL4CommandBuffer> cb) { [cb useResidencySet:g3RealSet(set)]; });
}
@end
