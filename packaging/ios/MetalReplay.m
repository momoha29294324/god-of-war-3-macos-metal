// SPDX-License-Identifier: GPL-2.0-or-later
#import "MetalSubmit.h"
#import "QueueOrder.h"
#import "MetalReplay.h"
#include "LiveShader.h"
#include "NxTiming.h"
#include "RenderOptions.h"
#include "ReplayTiming.h"
#include "FirstBattleReplay.h"
#include "PerfPhases.h"
#import "MobileLifecycle.h"
#import "MobileLog.h"
#include "MobileEnv.h"
#import "Timeline.h"
#import "MeshQueries.h"
#include "Visibility.h"
#include "third_party/nxnative/dm/gfx/nvn/nvn_hmap.h"
#include <stdatomic.h>
#import <sys/mman.h>
#import <time.h>
#include "third_party/ps4-native-mac/gpu_cache_policy.inc"
#include <pthread.h>
#include "SegmentPolicy.h"
#include "NativePlayDefaults.h"
#include "UploadArena.h"
#include "VisibilityPool.h"
#include "GPUProfile.h"
#include "MetalRecord.h"
#include "CachePressure.h"
#if TARGET_OS_IOS
#include <os/proc.h>
#endif

static uint64_t g3AppHeadroom(void) {
#if TARGET_OS_IOS
    return os_proc_available_memory();
#else
    // macOS uses system pressure notifications and the Metal budget.
    return UINT64_MAX;
#endif
}

// One process-wide signal. Only the replay worker touches cache objects.
static _Atomic G3MemoryLevel g3MemoryLevel;
static void g3ObserveMemoryPressure(void) {
    static dispatch_once_t once;
    static dispatch_source_t source;
    dispatch_once(&once,^{
        source=dispatch_source_create(DISPATCH_SOURCE_TYPE_MEMORYPRESSURE,0,
            DISPATCH_MEMORYPRESSURE_NORMAL|DISPATCH_MEMORYPRESSURE_WARN|DISPATCH_MEMORYPRESSURE_CRITICAL,
            dispatch_get_global_queue(QOS_CLASS_DEFAULT,0));
        dispatch_source_set_event_handler(source,^{
            unsigned long flags=dispatch_source_get_data(source);
            G3MemoryLevel level=(flags&DISPATCH_MEMORYPRESSURE_CRITICAL) ? G3MemoryCritical :
                                (flags&DISPATCH_MEMORYPRESSURE_WARN) ? G3MemoryWarning : G3MemoryNormal;
            atomic_store_explicit(&g3MemoryLevel,level,memory_order_relaxed);
        });
        dispatch_activate(source);
    });
}

// nxnative mirror_readback / mirror_rb_land. The pool keeps the shared
// pages resident across submissions. A second GPU uses the synchronous
// path and can never take a buffer from another device.
static id<MTLDevice> g_dev;
static id<MTLResidencySet> g3Mirrors;
static void res_add(id<MTLBuffer> b) {
    os_unfair_lock_lock(&g_res_commit_mu);
    [g3Mirrors addAllocation:b]; [g3Mirrors commit];
    os_unfair_lock_unlock(&g_res_commit_mu);
}
static void res_remove(id<MTLBuffer> b) {
    os_unfair_lock_lock(&g_res_commit_mu);
    [g3Mirrors removeAllocation:b]; [g3Mirrors commit];
    os_unfair_lock_unlock(&g_res_commit_mu);
}
#include "third_party/nxnative/dm/gfx/nvn/texture_buffer.inc"
#include "third_party/nxnative/dm/gfx/nvn/mirror_buffers.inc"

extern int runtime_memory_metal_window(uintptr_t address, uint64_t size,
                                      uint64_t *physical, uint64_t *capacity);

enum { EncodersPerSegment = 48, WindowBytes = 4<<20 };

// One bounded immutable run of consecutive snapshots on the same Metal
// visibility buffer. Finalized by the serial producer before publication;
// the completion worker never mutates this list.
enum { G3QueryBatchMax=64 };
@interface G3QueryBatch : NSObject {
@public
    id<MTLBuffer> slots;
    unsigned n;
    struct { unsigned first,count; uintptr_t dst; } item[G3QueryBatchMax];
}
@end
@implementation G3QueryBatch
@end

// Like nxnative's submission ring, each slot owns the allocator, argument
// storage and deferred CPU effects until the queue reports completion.
@interface G3Flight : NSObject {
@public
#ifdef G3_IOS_FIRST_BATTLE
    G3BattleC1Flight c1Flight;
#endif
    // Small completion writes use the same physical range index as textures
    // and buffers. Overflow and remapping force a conservative wait.
    G3VisibilitySpans querySpans;
    G3QueryBatch *pendingQueries;
    G3MeshQueries *mesh;
    id<MTLTexture> feedback;
    uint64_t feedbackSize;
    G3Span writes[32];
    unsigned writeCount;
    uint64_t mapping;
    BOOL untracked, usesVA, deferBegin;
}
@property(nonatomic,strong) id<MTL4CommandAllocator> allocator;
@property(nonatomic,strong) id<MTL4CommandBuffer> commands;
@property(nonatomic,strong) id<MTLResidencySet> residency;
@property(nonatomic,strong) NSMutableArray *objects;
@property(nonatomic,strong) NSMutableArray<G3PostAction> *post;
@property(nonatomic) uint64_t fence, queryLo, queryHi;
@property(nonatomic) NSUInteger encoders;
@end
@implementation G3Flight
// Adapter for allocator_begin.inc. Its choice of allocator is unchanged.
// Only the worker can begin a new borrower behind an unacknowledged terminal.
- (void)beginCommandBufferWithAllocator:(id<MTL4CommandAllocator>)allocator {
    _allocator=allocator;
    if (!deferBegin) [_commands beginCommandBufferWithAllocator:allocator];
}
@end

// A range can be bound through multiple guest VAs. Key the Metal window
// by the underlying physical pages. Its independent map lives as long as
// the MTLBuffer, even if the guest unmaps a VA after submitting.
extern uint64_t runtime_memory_metal_generation(void);
@interface G3Region : NSObject {
@public
    G3Span span;
    uint64_t generation;
    id<MTLTexture> __strong sampled;
    NSData *sampleKey;
    id __strong textureOwner; // logical storage metadata, never a GPU texture
    uint64_t last_ns, alloc_bytes;
}
@end
@implementation G3Region
@end

// Screen interns immutable descriptors. Use identity for repeated binds only.
// Equal descriptors from different objects still go through the region map.
enum { G3SampleSlots=1024 };
static inline NSUInteger g3SampleSlot(NSData *key) {
    uintptr_t p=(uintptr_t)(__bridge void *)key;
    return ((p>>4)^(p>>14)) & (G3SampleSlots-1);
}

@interface G3Window : G3Region {
@public
    id<MTLBuffer> buffer;
    // Immutable for this independent mapping, even when a guest VA moves.
    G3Range range;
}
@end
@implementation G3Window
@end

// A view borrows a window retained by the active flight. The same physical
// bytes must be made resident again when the next flight begins.
enum { G3WindowSlots=64 };
typedef struct { uint64_t base,fence; G3Range range; } G3BoundWindow;
static inline NSUInteger g3WindowSlot(uint64_t base) {
    return (base/WindowBytes)%G3WindowSlots;
}

static inline G3Range g3WindowSlice(G3Range range,NSUInteger offset,NSUInteger bytes) {
    return (G3Range){range.gpuAddress+offset,(uint8_t *)range.contents+offset,bytes};
}

static void dropWindow(void *object) { CFRelease(object); }

@interface G3Occlusion : NSObject {
@public
    G3Visibility counter;
}
@end
@implementation G3Occlusion
@end

// dst resolves into the flight's own mapping, not a borrowed guest VA.
static int publishCounter(uintptr_t dst,const void *word,uint64_t length) {
    if (length!=8 || (dst&7)) return 0;
    __atomic_store_n((uint64_t *)dst,*(const uint64_t *)word,__ATOMIC_RELEASE);
    return 1;
}

// Sample the physical mapping on a stable epoch. The translator waits
// behind a writer on an uncached lookup; retry benign unrelated activity.
// A fragmented/invalid mapping and sustained churn both fail closed.
static BOOL g3StableResourceWindow(uintptr_t address,uint64_t bytes,uint64_t *lo,uint64_t *capacity,uint64_t *epoch) {
    if (!bytes) return NO;
    for (unsigned n=0;n<8;++n) {
        uint64_t before=runtime_memory_metal_generation();
        int mapped=runtime_memory_metal_window(address,bytes,lo,capacity);
        if ((before&1) || runtime_memory_metal_generation()!=before) continue;
        if (mapped<0 || *lo>*capacity || bytes>*capacity-*lo) return NO;
        *epoch=before;
        return YES;
    }
    return NO;
}

// Timeline actions run strictly in order (including an inline action when the
// queue is idle). Only that owner publishes, and only the PM4 worker consumes.
// Never touch the producer's range index from a feedback or event callback.
// Keep this object independent of Replay so a deferred action cannot retain it.
enum { G3PostedCapacity=256 };
typedef struct { uint64_t lo,bytes; } G3PostedRange;
@interface G3PostedWrites : NSObject {
@public
    _Atomic uint64_t head,tail;
    _Atomic bool overflow;
    NSMutableData *extra;
    G3PostedRange ring[G3PostedCapacity];
}
@end
@implementation G3PostedWrites
@end

static void postWrittenRange(G3PostedWrites *q,uint64_t lo,uint64_t bytes) {
    uint64_t head=atomic_load_explicit(&q->head,memory_order_relaxed);
    if (head-atomic_load_explicit(&q->tail,memory_order_acquire)==G3PostedCapacity) {
        // A burst of completion labels can outlive an entire ring before
        // the next draw. Keep its exact ranges instead of dropping every
        // render target. Only the overflow path needs synchronization.
        @synchronized (q) {
            if (!q->extra) q->extra=[NSMutableData new];
            G3PostedRange range={lo,bytes};
            [q->extra appendBytes:&range length:sizeof(range)];
            atomic_store_explicit(&q->overflow,true,memory_order_release);
        }
        return;
    }
    q->ring[head%G3PostedCapacity]=(G3PostedRange){lo,bytes};
    atomic_store_explicit(&q->head,head+1,memory_order_release);
}

static void g3ReplaySummary(const char *line) {
#if TARGET_OS_IOS
    g3_mobile_log_summary(line);
#else
    puts(line);
#endif
}

static const char *const labels[]={"target","dispatch","upload","hazard","readback","query","submit","present",
                                   "barrier","capacity","fullscreen","label","predicate","memory","dma","exposure","transfer","segment","longpass",
                                   "csinputs","csoutputs"};
_Static_assert(sizeof(labels)/sizeof(labels[0])==G3PassCount,"profile labels");

#if TARGET_OS_IOS
// Feedback can arrive after the producer has recycled its slot. Capture
// numbers at submission, never a G3Flight, guest data or NSError text.
typedef struct {
    uint64_t job,fence,draws;
    NSUInteger encoders;
    G3Reason reason;
    int slot;
    BOOL movie;
} G3CommitInfo;

static void logCommitFailure(G3CommitInfo info,NSError *error) {
    const char *domain=[error.domain isEqualToString:MTL4CommandQueueErrorDomain] ? "queue4" :
                       [error.domain isEqualToString:MTLCommandBufferErrorDomain] ? "buffer" : "other";
    g3_mobile_log("metal-guest-feedback-error code=%ld domain=%s job=%llu fence=%llu seal=%s slot=%d movie=%d encoders=%lu draws=%llu",
        (long)error.code,domain,info.job,info.fence,labels[info.reason],info.slot,info.movie,
        (unsigned long)info.encoders,info.draws);
}
#endif

enum { G3ExposureCopies=2 };
@implementation G3MetalReplay {
    G3PostedWrites *_postedWrites;
    uint64_t _lastLabelFence;
    G3Occlusion *_occlusion;
    // nxnative nvn_mtl.m:178,3337-3343. Keep the pool on its own
    // serial queue. Presentation allocators are separate.
    NSMutableArray<G3Flight *> *_freeFlights;
    id<MTL4CommandAllocator> g_alloc4[ALLOC_MAX];
    int g_alloc_n, g_alloc_cur, g_alloc_used;
    uint64_t g_alloc_fence[ALLOC_MAX], g_alloc_waits, g_alloc_grown;
    uint64_t g_alloc_frame, g_alloc_shared, g_alloc_shares;
    _Atomic uint64_t _allocatorFrame;
    BOOL _movieJob;
    uint64_t _movieWriters[16];
    int _videoSlot;
    id<MTLTexture> _scanoutSource, _scanoutOutput;
    _Atomic uint64_t _scanoutResizes, _scanoutMerged;
    G3Cut _cut;
    unsigned _aheadDraws;
    BOOL _queueQueries, _deferBegin;
    // Highest VideoOut fence without a producer-side enqueue barrier.
    uint64_t _videoEnqueue;
    _Atomic uint64_t _videoNotes[16];
    _Atomic uint64_t _queuedQueries, _queuedVideos, _earlyPasses;
    BOOL _passPublished;
    uint64_t _visibilityFence, _leadFrame, _leadThreshold;
    BOOL _ledBatch;
    _Atomic uint64_t _queryLeads, _queryLeadDraws;
    uint64_t _jobStartFence, _slowTransferOrdinal, _transferLeadFence;
    _Atomic uint64_t _transferLeads, _transferMaps, _transferMapNS;
    BOOL _strictWaits, _recording, _recordRequested, _mergeRequested, _merge, _exactQueries, _traceQueries, _optimizeMaterials, _batchQueries;
    NSMutableArray<id<MTLTexture>> *_newMaterials;
    _Atomic uint64_t _optimizedMaterials,_queryEvents,_queryGroups;
    id<MTL4CommandBuffer> _record;
    G3UploadArena _arena;
    G3VisibilityPool _visibilityPool;
    id<MTLBuffer> _zeroVertices;
    size_t _zeroCapacity;
    uint64_t _zeroLastUse;
    _Atomic uint64_t _zeroBytes, _zeroBinds;
    BOOL _arenaInitialized;
    id<MTLSharedEvent> _progress;
    uint64_t _committed;
    id<MTLDevice> _device;
    id<MTL4CommandQueue> _queue;
    G3Timeline *_timeline;
    G3Flight *_slots[G3PostCount], *_active;
    // Private RG16F targets detached from the surface map. Each row
    // corresponds to one logical size, including when scene scaling is on.
    id<MTLTexture> _exposureStorage[G3ExposureTargets][G3ExposureCopies];
    uint64_t _exposureFence[G3ExposureTargets][G3ExposureCopies];
    _Atomic unsigned _exposureHits,_exposureMisses;
    id<MTLTexture> _idleFeedback;
    uint64_t _idleFeedbackSize;
    _Atomic unsigned _feedbackHits,_feedbackAllocations;
    NSUInteger _flightCapacity;
    G3PhysicalIndex _index;
    NSMutableDictionary<id,G3Region *> *_regions;
    G3Region *_sampleSlots[G3SampleSlots];
    G3Region *_tiledSample;
    NSData *_tiledBytes;
    // Consecutive PM4 draws usually bind the same pair. Cache only the
    // lookup. Every draw still checks the live span, writes and mapping.
    G3Region *_boundColorRegion, *_boundDepthRegion;
    uintptr_t _boundColorKey, _boundDepthKey;
    nvn_hmap _windows;  // physical base -> retained G3Window; only the PM4 worker mutates it
    G3BoundWindow _boundWindows[G3WindowSlots];
    uint64_t _wired;
    G3CachePressure _cachePressure;
    ps4_gpumem_policy _memoryPolicy;
    ps4_gpumem_budget_state _pressure;
    ps4_gpumem_purge_state _purge;
    ps4_texcache_policy _texturePolicy;
    uint64_t _useTime, _lastSweep;
    _Atomic uint64_t _textureBytes, _hits, _misses, _stale, _evicted, _untracked, _uploads;
    NSMutableData *_evictItems;
    NSMutableArray<NSData *> *_evictKeys;
    uint64_t _issued, _retired;
    BOOL _profile;
    _Atomic bool _sceneTiming, _hudTiming;
    _Atomic uint64_t _sceneGPU, _sceneInvalid;
    os_unfair_lock _timingLock;
    G3ReplayTiming *_timing;
    uint64_t _gpuBySeal[G3PassCount];
    _Atomic uint64_t _wait, _commits, _passes, _copied, _shared;
    _Atomic uint64_t _breaks[G3PassCount], _seals[G3PassCount], _folds, _draws;
    _Atomic uint64_t _waitSlot, _waitResult, _waitNS[G3PassCount], _waitCount[G3PassCount];
    unsigned _frames;
}

- (instancetype)initWithDevice:(id<MTLDevice>)device queue:(id<MTL4CommandQueue>)queue error:(NSError **)error {
    if (!(self=[super init])) return nil;
    _device=device;
    _occlusion=[G3Occlusion new];
    _queue=queue;
    // GPU/device capacity, not the host OS, gates the amount of work that
    // can stand outstanding; all heavy slot resources are allocated lazily.
    uint64_t budget=device.recommendedMaxWorkingSetSize;
    _flightCapacity=g3FlightCapacity(budget);
    _timeline=[[G3Timeline alloc] initWithDevice:device capacity:MAX(_flightCapacity,16u)];
    if (!_timeline) return nil;
    nvn_hm_init(&_windows,sizeof(uint64_t));
    _cachePressure.windowLimit=G3WindowNormal;
    g3ObserveMemoryPressure();
    _regions=[NSMutableDictionary dictionary];
    _postedWrites=[G3PostedWrites new];
    const G3RenderOptions options=g3ReadRenderOptions(budget);
    _strictWaits=options.strictWaits;
    _profile=options.profile;
#if G3_PLAY_ASPECT
    _reuseExposure=g3RenderSwitch("G3_EXPOSURE_REUSE",true);
#endif
    if (_profile) {
        _timingLock=(os_unfair_lock)OS_UNFAIR_LOCK_INIT;
        _timing=calloc(1,sizeof(*_timing));
        if (!_timing) return nil;
    }
    _batchQueries=options.batchQueries;
    _optimizeMaterials=options.optimizeMaterials;
    if (_optimizeMaterials) _newMaterials=[NSMutableArray array];
    _exactQueries=options.exactQueries;
    _traceQueries=options.traceQueries;
    _recordRequested=options.recordRequested;
    _mergeRequested=options.merge;
    _queueQueries=!_strictWaits && !_mergeRequested && g3RenderSwitch("G3_QUEUE_QUERIES",true);
    // Read the vendored cut policy once at initialization, before any
    // encoder begins. Runtime controls require a clean process restart.
    const int cut=cut_draws(), busy=cut_busy_limit();
    const int split=pass_split_draws(), limit=pass_split_max();
    // Keep the original busy limit for explicit cut settings and merging.
    if (_recordRequested && !_mergeRequested && !getenv("DM_NVN_CUT_BUSY") &&
        !getenv("DM_NVN_CUT") && split==atoi(G3_NATIVE_PLAY_PASS_SPLIT) && !getenv("DM_NVN_PASS_SPLIT_MAX"))
        _aheadDraws=G3_NATIVE_PLAY_AHEAD_DRAWS;
    if (pthread_mutex_init(&_arena.lock,NULL)) return nil;
    _arenaInitialized=YES;
    _arena.device=device;
    _arena.resident=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!_arena.resident) return nil;
    _visibilityPool.device=device;
    _visibilityPool.resident=_arena.resident;
    if ((getenv("DM_NVN_GPUPROF") || getenv("G3_TEXTURE_USAGE_TRACE")) && !g3ProfileDevice) {
        g3ProfileDevice=device;
        g_ev=_timeline.signal;
        g_cur_frame=1;
    }
    _progress=[device newSharedEvent];
    if (!_progress) return nil;
    ps4_gpumem_policy_init(&_memoryPolicy,NSProcessInfo.processInfo.physicalMemory,options.budgetPct,
                           options.budgetMB,options.windowIdle);
    if (budget) _memoryPolicy.budget=MIN(_memoryPolicy.budget,budget);
    const char *cacheLimit=options.textureMB;
    if (!cacheLimit && budget<G3ReplayLargeBudget) cacheLimit="192";
    ps4_texcache_policy_init(&_texturePolicy,&_memoryPolicy,cacheLimit,options.textureKeep);
    printf("G3 core policy flight=%lu gpu_budget=%llu texture_budget=%llu record_request=%d cut=%d busy=%d split=%d split_limit=%d merge_request=%d query_batch=%d query_exact=%d material_layout=%d ahead_draws=%u\n",
           (unsigned long)_flightCapacity, (unsigned long long)_memoryPolicy.budget,
           (unsigned long long)_texturePolicy.budget, _recordRequested, cut, busy, split, limit,
           _mergeRequested, _batchQueries, _exactQueries, _optimizeMaterials, _aheadDraws);
    _evictItems=[NSMutableData data];
    _evictKeys=[NSMutableArray array];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=30;
    layout.maxTextureBindCount=G3StageTextureLimit;
    layout.maxSamplerStateBindCount=G3StageTextureLimit;
    _vertex=[device newArgumentTableWithDescriptor:layout error:error];
    _fragment=[device newArgumentTableWithDescriptor:layout error:error];
    if (!_vertex || !_fragment) return nil;
    _freeFlights=[NSMutableArray array];
    g_alloc_n=3;
    for (int i=0;i<g_alloc_n;i++) {
        g_alloc4[i]=[device newCommandAllocator];
        if (!g_alloc4[i]) return nil;
    }
    return self;
}

// Keep the original 512-entry upper bound on pending actions. Allocate
// command buffers and residency sets lazily, and retire as soon as done.
- (G3Flight *)flight:(NSUInteger)index error:(NSError **)error {
    if (_slots[index]) return _slots[index];
    if (_freeFlights.count) {
        G3Flight *idle=_freeFlights.lastObject;
        [_freeFlights removeLastObject];
        _slots[index]=idle;
        return idle;
    }
    G3Flight *f=[G3Flight new];
    f.commands=[_device newCommandBuffer];
    f.residency=[_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!f.commands || !f.residency) return nil;
    if (_recording) f.residency=g3PendingSet(f.residency);
    f.objects=[NSMutableArray array];
    f.post=[NSMutableArray array];
    _slots[index]=f;
    return f;
}

- (BOOL)enableRecording {
    if (_recording) return YES;
    if (!_recordRequested || _active || _issued || atomic_exchange(&g3RecordClaimed,true)) return NO;
    // The imported recorder has one producer. A second replay (including
    // a separate display queue) continues to use its own real objects.
    if (!rec_on()) {
        atomic_store(&g3RecordClaimed,false);
        return NO;
    }
    g3RecStats=_profile;
    _recording=YES;
    _merge=_mergeRequested;
    // nxnative dispatches the already selected merge policy on rec_thread.
    g3MergeEnabled=_merge;
    g_q4=_queue;
    g_rx_ev=_progress;
    g_rx_seq=g_rx_queued=g_rx_need_fence=g_sub_cmt=0;
    g3Buffers=g3Commits=g3Held=0;
    g3ResAdds=g3ResUpdates=g3ResTime=0;
    _arena.resident=g3PendingSet(_arena.resident);
    _visibilityPool.resident=_arena.resident;
    BOOL pack=g3RenderSwitch("G3_PACK_BINDINGS",true);
    _vertex=g3RecordingTable(_vertex,pack);
    _fragment=g3RecordingTable(_fragment,pack);
    return YES;
}

- (id<MTL4CommandBuffer>)commands {
    if (_recording) return _active ? _record : nil;
    return _active.commands;
}
#if defined(G3_RECORD_TEST)
- (void)testEncoderBlock:(dispatch_block_t)block {
    rec_cb_block(_record,^(id<MTL4CommandBuffer> cb) { (void)cb; block(); });
}
- (id<MTLResidencySet>)testRealResidency { return g3RealSet(_active.residency); }
#endif
- (id<MTLResidencySet>)residency { return _active.residency; }
- (BOOL)shouldSubmit { return _active.encoders>=EncodersPerSegment; }

// Resource recycling is optional progress. A fence's writes and notifications
// are driven by G3Timeline, including when the producer never submits again.
- (BOOL)waitFor:(uint64_t)fence error:(NSError **)error {
    uint64_t start=_profile ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
    BOOL ok=[_timeline wait:fence timeoutMS:10000 error:error];
    if (_profile) _wait+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
    return ok;
}
- (BOOL)retire:(NSError **)error {
    G3Flight *f=_slots[_retired%_flightCapacity];
    if (_profile && _timeline.done<f.fence) ++_waitSlot;
    if (f.fence!=_retired+1 || ![self waitFor:f.fence error:error]) return NO;
    // Payload retirement already completed before the published done value.
    // A later submission can share this allocator. Only the allocator
    // selector may reset it after the *last* borrower has completed.
    for (unsigned i=0;i<f->writeCount;i++) g3IndexUpdate(&_index,&f->writes[i],0);
    // Return at most one snapshot, after the last GPU reader and all
    // completion work for this flight. A second copy in a flight is private.
    if (f->feedback) {
        if (!_idleFeedback && !_pressure.over &&
            atomic_load_explicit(&g3MemoryLevel,memory_order_relaxed)==G3MemoryNormal) {
            _idleFeedback=f->feedback;
            _idleFeedbackSize=f->feedbackSize;
        }
        f->feedback=nil;
    }
    f->mesh=nil;
    f->writeCount=0;
    f->mapping=0;
    f->untracked=f->usesVA=NO;
    f.allocator=nil;
    _slots[_retired%_flightCapacity]=nil;
    if (_freeFlights.count<4) [_freeFlights addObject:f];
    _retired++;
    return YES;
}

- (void)advanceFrame {
    g3VisReleaseReaders(&_visibilityPool,_issued+!!_active);
    // Relearn each job. Segments do not advance the terminal fence ordinal.
    _transferLeadFence=_slowTransferOrdinal ? _issued+_slowTransferOrdinal : 0;
    _slowTransferOrdinal=0;
    _jobStartFence=_issued;
    if (_movieJob) {
        memset(_movieWriters,0,sizeof(_movieWriters));
        _movieJob=NO;
    }
    uint64_t frame=++_allocatorFrame;
    if (_profile && frame%60==0) {
        printf("Metal 4 allocator at %llu jobs: %d live, %llu shared, %llu grown, %llu waits total\n",
               frame,g_alloc_n,g_alloc_shares,g_alloc_grown,g_alloc_waits);
    }
}
- (BOOL)beginShared:(G3Flight *)f error:(NSError **)error {
    // No DM allocation profiling override. Fail safely on allocation or
    // timeline failure. The original pool selection/reset stays unchanged.
#define g_dev _device
#define g_done (_timeline.done)
#define g_cur_frame _allocatorFrame
    f->deferBegin=_deferBegin;
#define g_cb f
#define allocprof_level() 0
#define MDIE(...) do { if (error) *error=ae; return NO; } while (0)
#define mtl_wait_at(F,T,W) do { if (_profile) ++_waitSlot; if (![self waitFor:(F) error:error]) return NO; } while (0)
#include "third_party/nxnative/dm/gfx/nvn/allocator_begin.inc"
#undef mtl_wait_at
#undef MDIE
#undef allocprof_level
#undef g_cb
#undef g_cur_frame
#undef g_done
#undef g_dev
    return YES;
}

- (BOOL)begin:(NSError **)error {
    if (_timeline.failed) return [_timeline wait:_issued timeoutMS:0 error:error];
    if (_active) return YES;
    if (_issued-_retired==_flightCapacity && ![self retire:error]) return NO;
    uint64_t done=_timeline.done;
    while (_retired<done) if (![self retire:error]) return NO;
    G3Flight *next=[self flight:_issued%_flightCapacity error:error];
    if (!next) return NO;
    if (![self beginShared:next error:error]) return NO;
    // An allocator wait can advance both the timeline and arena reuse.
    done=_timeline.done;
    while (_retired<done) if (![self retire:error]) return NO;
    _active=next;
    _active.fence=_issued+1;
#ifdef G3_IOS_FIRST_BATTLE
    _active->c1Flight=(G3BattleC1Flight){0};
#endif
    _active->querySpans=(G3VisibilitySpans){0};
    _arena.done=_timeline.done;
#if defined(G3_HOST_EOP_PROBE)
    if (fixedFrame) {
        // Reuse completed pages from older jobs, never recycle this job's
        // own uploads before its last replay, even after a query wait.
        if (fixedFrame->reuseThrough==UINT64_MAX) fixedFrame->reuseThrough=_issued;
        _arena.done=MIN(_arena.done,fixedFrame->reuseThrough);
    }
#endif
    _arena.fence=_active.fence;
    g3Arena=&_arena;
    g3ArenaBegin();
    g3VisBegin(&_visibilityPool);
    g3Arena=NULL;
    _cut=(G3Cut){.open=1};
    _videoSlot=-1;
    _ledBatch=NO;
    _useTime=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    _active.encoders=0;
    _passPublished=NO;
    _active.queryLo=UINT64_MAX;
    _active.queryHi=0;
    if (_recording) _record=(id)[DmRecCB new];
    if (_deferBegin) {
        g3RecordBegin(_record,_active.commands,_active.allocator,_active.residency,_arena.resident);
        _deferBegin=NO;
    } else {
        [_active.commands useResidencySet:g3RealSet(_active.residency)];
        [_active.commands useResidencySet:g3RealSet(_arena.resident)];
        if (_recording) g_rx_cb=_active.commands;
    }
    return YES;
}

// All operations run on the serial PM4 producer. Detachment can follow
// a sample encoded in the current flight, even if the texture was written
// much earlier. Use the detaching flight, never the last writer, as fence.
- (void)retireExposure:(id<MTLTexture>)texture stage:(unsigned)stage {
    if (!_reuseExposure || !_active || stage>=G3ExposureTargets || _pressure.over ||
        atomic_load_explicit(&g3MemoryLevel,memory_order_relaxed)!=G3MemoryNormal) return;
    unsigned slot=G3ExposureCopies;
    for (unsigned i=0;i<G3ExposureCopies;++i) {
        if (_exposureStorage[stage][i]==texture) {
            _exposureFence[stage][i]=_active.fence;
            return;
        }
        if (!_exposureStorage[stage][i]) slot=i;
    }
    if (slot==G3ExposureCopies) return;
    _exposureStorage[stage][slot]=texture;
    _exposureFence[stage][slot]=_active.fence;
}

- (id<MTLTexture>)takeExposure:(unsigned)stage width:(NSUInteger)width height:(NSUInteger)height {
    if (!_reuseExposure || !_active || stage>=G3ExposureTargets) return nil;
    // begin: snapshots completion and caps it at job entry during fixed replay.
    for (unsigned i=0;i<G3ExposureCopies;++i) {
        if (_exposureFence[stage][i]>_arena.done) continue;
        id<MTLTexture> t=_exposureStorage[stage][i];
        if (!t) continue;
        _exposureStorage[stage][i]=nil;
        if (t.width!=width || t.height!=height) continue;
        if (_profile) ++_exposureHits;
        return t;
    }
    if (_profile) ++_exposureMisses;
    return nil;
}

- (uint64_t)releaseExposureStorage {
    uint64_t bytes=0;
    const uint64_t done=_timeline.done;
    for (unsigned stage=0;stage<G3ExposureTargets;++stage) {
        for (unsigned i=0;i<G3ExposureCopies;++i) {
            id<MTLTexture> t=_exposureStorage[stage][i];
            if (!t) continue;
            if (_exposureFence[stage][i]<=done) bytes+=t.allocatedSize;
            _exposureStorage[stage][i]=nil;
        }
    }
    return bytes;
}

- (id<MTLTexture>)feedbackTextureFor:(id<MTLTexture>)source logicalSize:(uint64_t)size {
    if (!_active || !source || source.sampleCount!=1 || !size || source.device!=_device) return nil;
    id<MTLTexture> copy=_idleFeedback;
    _idleFeedback=nil;
    if (copy && copy!=source && copy!=source.parentTexture && _idleFeedbackSize==size &&
        copy.pixelFormat==source.pixelFormat && copy.width==source.width && copy.height==source.height) {
        if (_profile) ++_feedbackHits;
    } else {
        copy=nil;
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:source.pixelFormat
                                                                                 width:source.width height:source.height mipmapped:NO];
        d.usage=MTLTextureUsageShaderRead;
        d.storageMode=MTLStorageModePrivate;
        copy=[_device newTextureWithDescriptor:d];
        if (!copy) return nil;
        if (_profile) ++_feedbackAllocations;
    }
    if (!_active->feedback) {
        _active->feedback=copy;
        _active->feedbackSize=size;
    }
    return copy;
}

- (void)encoded:(NSArray *)objects {
    [_active.objects addObject:objects];
    _active.encoders++;
    // Let the worker encode a completed pass while the PM4 thread builds
    // the next one. This publishes CPU records only. The existing cut and
    // terminal paths still own residency, queue commits and guest signals.
    if (!_recording || !g_rb_cur) return;
    // Start encoding the first group of short passes while the producer
    // prepares the rest. Bound small handoffs to one per command buffer.
    // A queued predecessor or an imminent cut already wakes the worker.
    if (g_rb_cur->n<REC_BLK/4) {
        if (_passPublished || g_rb_cur->n<G3PublishCalls/4 || g3CutReady(&_cut)) return;
        [self publishShortPass];
        return;
    }
    _passPublished=YES;
    rec_publish();
}

- (void)publishShortPass {
    if (_passPublished || !g_rb_cur || g_rb_cur->n<G3PublishCalls/4 ||
        atomic_load_explicit(&g_rx_queued,memory_order_acquire)) return;
    if (_profile) ++_earlyPasses;
    _passPublished=YES;
    rec_publish();
}

// A synchronous PSO lookup can leave the encoder idle even in the middle
// of a long pass. Transfer the producer's tail exactly like a full block.
// No encoder end, residency commit, guest signal or wait on the consumer.
- (void)publishBeforePipelineWait {
    if (_recording && _active && g_rb_cur && g_rb_cur->n) rec_publish();
}

- (void)onCompletion:(G3PostAction)action {
    if (_active && _batchQueries) _active->pendingQueries=nil; // never merge across labels, exposure or other CPU effects
    [_active.post addObject:[action copy]];
}

- (void)pendingWrite:(uint64_t)lo bytes:(NSUInteger)length flight:(G3Flight *)f {
    if (f->writeCount==sizeof(f->writes)/sizeof(*f->writes)) { f->untracked=YES; return; }
    G3Span *span=&f->writes[f->writeCount];
    *span=(G3Span){.lo=lo,.hi=lo+length,.lastWrite=f.fence,.kind=G3WritebackRange};
    if (g3IndexUpdate(&_index,span,1)) ++f->writeCount;
    else f->untracked=YES;
}
- (BOOL)afterGPU:(G3LabelAction)action defer:(BOOL)defer reason:(G3Reason)reason
    write:(uintptr_t)address bytes:(NSUInteger)bytes error:(NSError **)error {
    G3PostedWrites *published=_postedWrites;
    if (atomic_load_explicit(&published->overflow,memory_order_acquire)) [self consumePostedWrites];
    uint64_t gen=runtime_memory_metal_generation();
    G3PostAction publish=^BOOL {
        // The actual CPU store reports its physical destination while the
        // VMA is locked. Unrelated remaps during EOP delivery cannot dirty
        // the entire texture cache. Never follow a VA again after the store.
        uint64_t lo=UINT64_MAX;
        if (!action(&lo)) return NO;
        if (bytes) postWrittenRange(published,lo,lo==UINT64_MAX ? 0 : bytes);
        return YES;
    };
    if (![self afterGPU:publish defer:defer reason:reason error:error]) return NO;
    if (!bytes) return YES;
    // The CP is serial. An appended action can already be fully published.
    // Label writes follow their guest VA at publication; a mapping change
    // after scheduling must therefore invalidate a previously negative hit.
    uint64_t sequence=_issued+!!_active;
    if (sequence<=_timeline.done) return YES;
    G3Flight *f=_slots[(sequence-1)%_flightCapacity];
    uint64_t lo,cap;
    if (!f || f.fence!=sequence) return NO;
    if ((gen&1) || (f->usesVA && gen!=f->mapping) ||
        runtime_memory_metal_window(address,bytes,&lo,&cap)<0 ||
        (!_index.capacity && !g3IndexInit(&_index,cap))) {
        f->untracked=YES;
        return YES;
    }
    f->mapping=gen;
    f->usesVA=YES;
    // Do not let already registered aliases be read between the label's
    // CPU store and publication of its completion. Only overlapping entries
    // need a fence check on the fast path. A later remap is handled above.
    _lastLabelFence=sequence;
    g3IndexVisit(&_index,lo,bytes,^(G3Span *r) {
        if (r->kind==G3TargetRange || r->kind==G3ImageRange)
            r->pendingLabel=sequence;
    });
    [self pendingWrite:lo bytes:bytes flight:f];
    return YES;
}

- (BOOL)afterGPU:(G3PostAction)action defer:(BOOL)defer reason:(G3Reason)reason error:(NSError **)error {
    if (!_active) {
        if ([_timeline appendAction:action toFence:_issued]) {
            [_timeline notifyOnSignal:_issued];
            return YES;
        }
        if (_timeline.failed) return NO;
        if (_timeline.done==_issued) {
            // CP is serial. All earlier actions are fully published.
            if (action()) return YES;
            [_timeline fail:[NSError errorWithDomain:@"G3Timeline" code:2 userInfo:nil]];
            return NO;
        }
        // A concurrent owner already claimed the action list. Order a new
        // generation behind it instead of running guest writes in parallel.
    }
    if (![self begin:error]) return NO;
    [self onCompletion:action];
    return defer || [self submit:NO reason:reason error:error];
}

- (void)setHUDTiming:(BOOL)enabled {
    atomic_store(&_hudTiming,enabled);
}

- (void)setSceneTiming:(BOOL)enabled {
    atomic_store(&_sceneTiming,enabled);
}

- (uint64_t)sceneGPUTimeWithInvalidCount:(uint64_t *)invalid {
    *invalid=atomic_load(&_sceneInvalid);
    return atomic_load(&_sceneGPU);
}

- (void)recordGPUTime:(id<MTL4CommitFeedback>)feedback seal:(G3Reason)reason clock:(G3CommitClock *)clock {
    // The HUD and adaptive resolution can independently consume the same
    // monotonic feedback totals. Neither consumer resets the other's clock.
    const bool timing=atomic_load_explicit(&_sceneTiming,memory_order_relaxed) ||
                      atomic_load_explicit(&_hudTiming,memory_order_relaxed);
    if (!timing && !_profile) return;
    const double start=feedback.GPUStartTime,end=feedback.GPUEndTime;
    if (_profile) {
        // One feedback span per physical commit, including merged buffers.
        // The seal names the last boundary, not a shader or a single pass.
        G3ReplayStages stages={0};
        if (clock) {
            stages.submit=atomic_load(&clock->submit)*1.e-9;
            stages.encoded=atomic_load(&clock->encoded)*1.e-9;
            stages.ready=clock->ready*1.e-9;
            stages.job=clock->job;
        }
        os_unfair_lock_lock(&_timingLock);
        uint64_t before=_timing->stats.totalNS;
        g3ReplayCommit(_timing,start,end,reason==G3Query,reason==G3Present,stages);
        _gpuBySeal[reason]+=_timing->stats.totalNS-before;
        os_unfair_lock_unlock(&_timingLock);
    }
    if (timing) {
        if (start>0 && end>=start && isfinite(end)) _sceneGPU+=(uint64_t)((end-start)*1e9);
        else ++_sceneInvalid;
    }
}

- (void)breakPass:(G3Reason)reason draws:(NSUInteger)draws {
    if (_profile) { ++_breaks[reason]; _draws+=draws; }
    _cut.draws+=draws;
}
// A large batch can overlap the last running commit. Never stack another
// batch behind a queued recorder commit. Read queued before in-flight, as
// the recorder publishes the GPU sequence before decrementing queued.
static inline BOOL g3CanQueueAhead(unsigned minimum,uint64_t draws) {
    return minimum && draws>=minimum &&
        !atomic_load_explicit(&g_rx_queued,memory_order_acquire) && rx_inflight()<=1;
}

// nxnative sub_cut_ and rx_inflight. All segments share this generation's
// allocator and resident pages. Only the final command advances the guest
// timeline, releases references and allows the allocator to be reset.
- (unsigned)splitThreshold:(unsigned)draws splits:(unsigned)splits {
    int n=pass_split_draws(),limit=pass_split_max();
    if (n<=0 || (limit>0 && splits>=(unsigned)limit) ||
        _cut.draws+draws-_cut.start<(unsigned)n) return 0;
    G3Cut future=_cut;
    future.draws+=draws;
    if (!g3CutReady(&future)) return 0;
    BOOL ready=_recording ? !rx_work_pending() || (!_ledBatch && g3CanQueueAhead(_aheadDraws,future.draws-future.start))
                          : _progress.signaledValue>=_committed;
    return ready ? (unsigned)n : 0;
}
- (BOOL)cutAfterEncoder {
    if (!_active) return YES;
    // A slow transfer drained this batch in the previous job. At an existing
    // pass boundary let one smaller prefix run while PM4 prepares the tail.
    // Never reopen a pass or add a second queued segment for this prediction.
    BOOL transferLead=_transferLeadFence && _transferLeadFence==_active.fence &&
        !_cut.start && !_movieJob && !_active.queryHi && _active.encoders &&
        _cut.open && !_cut.pending && !_cut.copy && g3CanQueueAhead(32,_cut.draws);
    BOOL normalCut=g3CutReady(&_cut);
    if (!normalCut && !transferLead) return YES;
    int limit=cut_busy_limit();
    BOOL lead=NO;
    if (!_merge && !_cut.copy && limit>0) {
        uint64_t pending=_recording ? atomic_load_explicit(&g_rx_queued,memory_order_acquire)+rx_inflight()
                                    : _committed-_progress.signaledValue;
        BOOL busy=pending>=(unsigned)limit &&
            !(_recording && !_ledBatch && pending==1 && g3CanQueueAhead(_aheadDraws,_cut.draws-_cut.start));
        if (normalCut && !busy) transferLead=NO;
        if (busy && !transferLead) {
            // The last job blocked on an already submitted ZPASS. Queue
            // one closed, independent batch immediately behind this job's
            // query, even if older commits are still executing. Never
            // split an open pass for this or wait for the recorder here.
            if (!_leadFrame || _leadFrame!=_allocatorFrame || !_visibilityFence ||
                _visibilityFence!=_issued || _cut.start || _cut.draws<_leadThreshold ||
                !_active.encoders || _active.queryHi ||
                // The predecessor itself may still be in the recorder.
                // No segment of this new flight has been handed off yet.
                atomic_load_explicit(&g_rx_queued,memory_order_acquire)>(unsigned)_active->deferBegin ||
                _timeline.signal.signaledValue>=_issued) {
                // encoded: expected this cut to publish. While an older
                // commit keeps the GPU busy, let the worker encode the
                // next closed pass without advancing the segment boundary.
                if (_recording && _active.encoders) [self publishShortPass];
                return YES;
            }
            lead=YES;
        }
    }
    BOOL forceCopy=_cut.copy;
    if (![self flushScanout:NULL]) return NO;
    _cut.copy=0;
    G3Flight *f=_active;
    id<MTL4CommandBuffer> next=[_device newCommandBuffer];
    if (!next) return NO;
    if (!_recording) [f.residency commit];
    [_arena.resident commit];
    if (!_recording) [f.commands endCommandBuffer];
    [f.objects addObject:f.commands];
    MTL4CommitOptions *opt=[MTL4CommitOptions new];
#if TARGET_OS_IOS
    const G3CommitInfo info={_allocatorFrame+1,f.fence,_cut.draws-_cut.start,f.encoders,G3Segment,_videoSlot,_movieJob};
#endif
    G3CommitClock *clock=_profile ? g3StartClock(opt) : nil;
    [opt addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        [self recordGPUTime:feedback seal:G3Segment clock:clock];
        if (feedback.error) {
            [_timeline fail:feedback.error];
#if TARGET_OS_IOS
            logCommitFailure(info,feedback.error);
#endif
            if (_onFailure) _onFailure(feedback.error);
        }
    }];
    if (_recording) {
        g3RecordSegment(_record,opt,forceCopy,next,f.allocator,f.residency,_arena.resident);
    } else {
        id<MTL4CommandBuffer> batch[]={f.commands};
        if (clock) g3CommandEncoded(opt);
        if (!g3CommitMetal4(_queue,batch,1,opt,YES,NULL,^{
                if (clock) g3CommandSubmitting(opt);
            },^{
                [_queue signalEvent:_progress value:++_committed];
            })) {
            NSError *failure=[NSError errorWithDomain:@"G3Submit" code:1 userInfo:nil];
            [_timeline fail:failure];
            if (_onFailure) _onFailure(failure);
            return NO;
        }
        [next beginCommandBufferWithAllocator:f.allocator];
        [next useResidencySet:f.residency];
        [next useResidencySet:_arena.resident];
    }
    // When the busy limit defers a segment, the recorded draws are still
    // waiting. Keep the threshold reached until a real cut hands them off.
    if (lead) {
        _leadFrame=0;
        if (_profile) { ++_queryLeads; _queryLeadDraws+=_cut.draws; }
    }
    if (transferLead && _profile) ++_transferLeads;
    if (lead || transferLead) _ledBatch=YES;
    _cut.start=_cut.draws;
    G3_GRAPH(fprintf(g3GraphFile,"commit %u segment\n",g_seg));
    if (g3ProfileDevice) ++g_seg;
    if (_profile) { _passes+=f.encoders; ++_commits; ++_seals[G3Segment]; }
    f.encoders=0;
    _passPublished=NO;
    f.commands=next;
    if (_recording) {
        // A real cut changes command-buffer identity, a busy skip does not.
        // Clients may retain the previous handle to distinguish these cases.
        _record=(id)[DmRecCB new];
    }
    return YES;
}

- (void)foldedClear { if (_profile) ++_folds; }
- (BOOL)submit:(BOOL)wait error:(NSError **)error {
    return [self submit:wait reason:wait ? G3Readback : G3Submit error:error];
}
#ifdef G3_IOS_FIRST_BATTLE
- (void)markBattleCalibrationDraw:(BOOL)d2 {
    if (!_active) return;
    unsigned *flip=d2 ? &_active->c1Flight.d2Flip : &_active->c1Flight.volumeFlip;
    if (!*flip) *flip=g3FirstBattleCalibrationMark(d2);
}
#endif
- (void)markMovie { _movieJob=YES; }

// Guest draws sample the scene texture. Only the fixed-size VideoOut copy
// can be deferred. Compare actual allocations so a rebound slot cannot
// absorb an earlier write. Keep both textures alive until encoding.
- (BOOL)deferScanoutFrom:(id<MTLTexture>)source into:(id<MTLTexture>)output error:(NSError **)error {
    if (!_active || !source || !output || source==output || !_encodeScanout) return NO;
    if (_scanoutSource==source && _scanoutOutput==output) {
        if (_profile) ++_scanoutMerged;
        return YES;
    }
    if (![self flushScanout:error]) return NO;
    _scanoutSource=source;
    _scanoutOutput=output;
    return YES;
}

- (BOOL)flushScanout:(NSError **)error {
    if (!_scanoutSource) return YES;
    if (!_active || !_encodeScanout || !_encodeScanout(_scanoutSource,_scanoutOutput,error)) return NO;
    _scanoutSource=nil;
    _scanoutOutput=nil;
    if (_profile) ++_scanoutResizes;
    return YES;
}

- (BOOL)videoSlotEnqueued:(unsigned)slot {
    if (slot>=16) return NO;
    uint64_t note=atomic_load_explicit(&_videoNotes[slot],memory_order_acquire);
    return !note || atomic_load_explicit(&g_sub_cmt,memory_order_acquire)>=note;
}

- (BOOL)submitVideoSlot:(unsigned)slot error:(NSError **)error {
    if (!_active || slot>=16) return NO;
    // A movie can clear and composite into the same registered surface
    // in two consecutive submissions before its interrupt EOP. Complete
    // the first writer before committing the second. Leave other slots
    // and ordinary gameplay asynchronous.
    if (_movieJob) {
        uint64_t prior=_movieWriters[slot];
        if (prior && ![self waitResult:prior reason:G3Present error:error]) return NO;
        _movieWriters[slot]=_active.fence;
    }
    _videoSlot=(int)slot;
    return [self submit:NO reason:G3Present error:error];
}

- (BOOL)submit:(BOOL)wait reason:(G3Reason)reason error:(NSError **)error {
    // A final slot write need not have a successor. Preserve the enqueue
    // barrier even for an empty job seal, memory wait or readback.
    if (!_active && _videoEnqueue) {
        if (!g3WaitForRecordedCommit(_videoEnqueue)) {
            if (error) *error=[NSError errorWithDomain:@"G3Record" code:2 userInfo:nil];
            return NO;
        }
        _videoEnqueue=0;
        _deferBegin=NO;
    }
    if (_active) {
        if (![self flushScanout:error]) return NO;
        G3Flight *f=_active;
        // Material.inc finished every replaceRegion on these immutable
        // CPU-uploaded textures before caching them. Submit is a true
        // encoder boundary: order the optional layout optimization *after*
        // first use and before later encoders on this same native queue.
        // Never touch render targets, readbacks, guest backing or writeable
        // textures. The flight owns the exact allocations until completion.
        if (_newMaterials.count) {
            id<MTL4ComputeCommandEncoder> e=[self.commands computeCommandEncoder];
            if (!e) return NO;
            orderedCompute(e);
            g3ProfileStart(e,'B',nil);
            for (id<MTLTexture> t in _newMaterials) {
                [f.residency addAllocation:t];
                G3_GRAPH(g3GraphImage("optimize",0,t));
                [e optimizeContentsForGPUAccess:t];
            }
            g3ProfileEnd(e,0,'B');
            [e endEncoding];
            if (_profile) _optimizedMaterials+=_newMaterials.count;
            [self encoded:[_newMaterials copy]];
            [_newMaterials removeAllObjects];
        }
        f->pendingQueries=nil;
        _active=nil;
        uint64_t sequence=f.fence;
        G3Timeline *timeline=_timeline;
        NSMutableArray *objects=f.objects;
#if defined(G3_HOST_EOP_PROBE)
        if (fixedFrame) [fixedFrame->flightObjects addObjectsFromArray:objects];
#endif
        id<MTLResidencySet> residency=f.residency;
        if (![timeline registerFence:sequence actions:f.post retirement:^{
            [residency removeAllAllocations];
            [residency commit];
            [objects removeAllObjects];
        }]) return NO;
        [f.post removeAllObjects];
        g3Arena=&_arena;
        uint64_t fence=sequence;
#include "third_party/nxnative/dm/gfx/nvn/allocator_seal.inc"
        g3ArenaCommit(sequence);
        g3VisSeal(&_visibilityPool,sequence);
        g3Arena=NULL;
        [_arena.resident commit];
        if (!_recording) [f.residency commit];
        MTL4CommitOptions *options=[MTL4CommitOptions new];
#if TARGET_OS_IOS
        const G3CommitInfo info={_allocatorFrame+1,sequence,_cut.draws-_cut.start,f.encoders,reason,_videoSlot,_movieJob};
#endif
#ifdef G3_IOS_FIRST_BATTLE
        const G3BattleC1Flight calibration=f->c1Flight;
#endif
        // The callback owns only the immutable sequence, never the recyclable slot.
        G3CommitClock *clock=_profile ? g3StartClock(options) : nil;
        [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
            [self recordGPUTime:feedback seal:reason clock:clock];
            [timeline feedback:sequence error:feedback.error];
#ifdef G3_IOS_FIRST_BATTLE
            if (!feedback.error) g3FirstBattleCalibrationMetal(calibration,sequence,true);
#endif
#if TARGET_OS_IOS
            if (feedback.error) logCommitFailure(info,feedback.error);
#endif
            if (feedback.error) {
                NSLog(@"Metal 4 submission %llu failed: %@",sequence,feedback.error);
                if (_onFailure) _onFailure(feedback.error);
            }
        }];
        // Like GOW3rehooked RecordBlocks, prepare the next passes while the recorder enqueues
        // the registered writer. Keep every commit and EOP in order. Allow
        // at most one unacknowledged video writer before a synchronous join.
        if (_recording) {
            G3TerminalMode mode=G3RecordSync;
            if (!wait && !_movieJob) {
                if (_queueQueries && reason==G3Query && f.queryHi && _videoSlot<0)
                    mode=G3RecordQuery;
                else if (_aheadDraws && !_strictWaits && reason==G3Present && _videoSlot>=0 &&
                         !f.queryHi && atomic_load_explicit(&g_sub_cmt,memory_order_acquire)>=_videoEnqueue)
                    mode=G3RecordVideo;
            }
            if (!g3RecordTerminal(_record,options,f.residency,timeline,sequence,mode)) {
                NSError *failure=[NSError errorWithDomain:@"G3Record" code:2
                    userInfo:@{NSLocalizedDescriptionKey:@"Metal 4 segment encoding failed"}];
                [timeline fail:failure];
                if (error) *error=failure;
                return NO;
            }
            _deferBegin=mode!=G3RecordSync;
            if (mode==G3RecordVideo) {
                _videoEnqueue=sequence;
                atomic_store_explicit(&_videoNotes[_videoSlot],sequence,memory_order_release);
                if (_profile) ++_queuedVideos;
            } else if (mode==G3RecordSync) {
                // This note also covers every earlier writer on the queue.
                _videoEnqueue=0;
            } else if (_profile) ++_queuedQueries;
        } else {
            [f.commands endCommandBuffer];
            id<MTL4CommandBuffer> batch[]={f.commands};
            if (clock) g3CommandEncoded(options);
            if (!g3CommitMetal4(_queue,batch,1,options,YES,NULL,^{
                    if (clock) g3CommandSubmitting(options);
                },^{
                    [_queue signalEvent:timeline.signal value:sequence];
                    [_queue signalEvent:_progress value:++_committed];
                })) {
                NSError *failure=[NSError errorWithDomain:@"G3Submit" code:2 userInfo:nil];
                [timeline fail:failure];
                if (error) *error=failure;
                return NO;
            }
#ifdef G3_IOS_FIRST_BATTLE
            g3FirstBattleCalibrationMetal(calibration,sequence,false);
#endif
        }
        G3_GRAPH(fprintf(g3GraphFile,"commit %u %s\n",g_seg,labels[reason]));
        if (g3ProfileDevice) ++g_seg;
        ++_issued;
        if (_useTime-_lastSweep>=100000000ull && ![self sweepCaches]) return NO;
        if (_profile) { _passes+=f.encoders; ++_commits; ++_seals[reason]; }
    }
    if (reason==G3Submit) g3ProfileSeal(_issued);
#if defined(G3_HOST_EOP_PROBE)
    if (fixedFrame && reason==G3Submit) {
        rec_drain();
        if (![self waitFor:_issued error:error]) return NO;
        fixedFinish(g3RealSet(_arena.resident));
    }
#endif
    // A WAIT_REG_MEM can follow an already sealed EOP. Attribute the
    // stall to the consumer independently of which packet caused a commit.
    return !wait || [self waitResult:_issued reason:reason error:error];
}
- (BOOL)submitTransferPreparing:(BOOL (NS_NOESCAPE ^)(void))prepare error:(NSError **)error {
    if (!_active || ![self submit:NO reason:G3DispatchReadback error:error]) return NO;
    uint64_t fence=_issued;
    uint64_t start=_profile ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
    BOOL ok=prepare();
    if (_profile) {
        ++_transferMaps;
        _transferMapNS+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
    }
    // Even a failed map must retire the transfer before scratch can be reused.
    if (!ok) {
        [self waitFor:fence error:error];
        return NO;
    }
    return [self waitResult:fence reason:G3DispatchReadback error:error];
}
- (BOOL)waitResult:(uint64_t)fence reason:(G3Reason)reason error:(NSError **)error {
    if (_retired<fence) {
        const BOOL trailingQuery=reason==G3Predicate && _recording && _aheadDraws &&
            _active && fence==_issued && fence==_visibilityFence;
        const BOOL transfer=reason==G3DispatchReadback && _recording && _aheadDraws &&
            !_strictWaits && !_movieJob && _cut.draws>=64 && fence>_jobStartFence;
        const BOOL measure=
#if G3_NX_AGGREGATES
            YES;
#else
            _profile || trailingQuery || transfer;
#endif
        uint64_t start=measure && _timeline.done<fence ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
        if (reason==G3Predicate && !_strictWaits) {
            BOOL ok=[_timeline waitForWrites:fence timeoutMS:10000 error:error];
            if (_profile && start) _wait+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
            if (!ok) return NO;
        } else if (![self waitFor:fence error:error]) return NO;
        if (start) {
            uint64_t elapsed=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
            if (transfer && elapsed>=4*NSEC_PER_MSEC && !_slowTransferOrdinal)
                _slowTransferOrdinal=fence-_jobStartFence;
            // Expire at the next job boundary. Fast queries, strict waits
            // and explicit segmentation policies keep normal queue depth.
            if (trailingQuery && elapsed>=4*NSEC_PER_MSEC) {
                // Aim for the last large batch before the predicate. Leave
                // one batch of slack for changes in the next job's draw count.
                _leadFrame=_allocatorFrame+1;
                _leadThreshold=MAX(_cut.draws,_aheadDraws*2ull)-_aheadDraws;
            }
#if G3_NX_AGGREGATES
            g3NxResultWait(elapsed);
#endif
            if (_profile) {
                ++_waitResult;
                ++_waitCount[reason];
                _waitNS[reason]+=elapsed;
            }
        }
    }
    return YES;
}

- (uint64_t)uploadEpoch { return _active ? _arena.epoch : 0; }
- (G3Range)allocate:(NSUInteger)bytes {
    G3_PHASE_SCOPE(arenaTiming,GTArenaAlloc);
    if (!_active || !bytes || bytes>32u*1024*1024) return (G3Range){0};
    NSUInteger size=(bytes+255)&~255ul;
    size_t offset;
    // The serial producer owns this page until arena_commit. Reserve the
    // same aligned slice as arena_alloc without a Metal buffer handoff.
    NvArena *__unsafe_unretained page=_arena.current;
    if (page && page->used+size<=page->len) {
        offset=page->used;
        page->used+=size;
    } else {
        g3Arena=&_arena;
        const uint64_t madeBefore=_arena.made;
        __strong id<MTLBuffer> buffer=nil;
        offset=arena_alloc(size,&buffer);
        g3Arena=NULL;
        if (!buffer) return (G3Range){0};
        if (_arena.made!=madeBefore) {
            G3_PHASE_COUNT(GPArenaPages,1);
            G3_PHASE_COUNT(GPArenaPageBytes,buffer.length);
        }
    }
    G3_PHASE_COUNT(GPArenaAlloc,1);
    G3_PHASE_COUNT(GPArenaAsked,bytes);
    G3_PHASE_COUNT(GPArenaAligned,size);
    if (_profile) _copied+=bytes;
    return (G3Range){_arena.current->gpu+offset,_arena.current->cpu+offset,size};
}

- (void)dealloc {
    if (_recording) {
        // Drain before releasing either table, including a failed open pass.
        rec_drain();
        if (g_rx_enc) [(id<MTL4CommandEncoder>)g_rx_enc endEncoding];
        g_rx_enc=nil;
        g_rx_cb=nil;
        g3RecFailed=false;
        g_q4=nil;
        g_rx_ev=nil;
        atomic_store(&g3RecordClaimed,false);
    }
    if (_arenaInitialized) pthread_mutex_destroy(&_arena.lock);
    free(_timing);
    g3IndexDestroy(&_index);
    nvn_hm_clear(&_windows,dropWindow);
    free(_windows.keys);
    free(_windows.vals);
}

- (void)forget:(id)key {
    G3Region *r=_regions[key];
    if (!r) return;
    if (r->sampled) {
        if (r==_tiledSample) { _tiledSample=nil; _tiledBytes=nil; }
        // Eviction and replacement can arrive through an equal key.
        NSUInteger slot=g3SampleSlot(r->sampleKey);
        if (_sampleSlots[slot]==r) _sampleSlots[slot]=nil;
        _textureBytes-=r->alloc_bytes;
    }
    g3IndexUpdate(&_index,&r->span,0);
    if (r==_boundColorRegion) _boundColorRegion=nil;
    if (r==_boundDepthRegion) _boundDepthRegion=nil;
    [_regions removeObjectForKey:key];
}

static inline void g3InvalidateSpan(G3Span *span,G3ColorInvalidation why,uint64_t changes) {
    if (!span->version) span->invalidation=why;
    span->version+=changes;
}

// Called before checking a cached generation and before installing a new
// one. A completed label must not invalidate an allocation created afterwards.
- (void)consumePostedWrites {
    // This queue belongs to the replay for its entire lifetime.
    G3PostedWrites *__unsafe_unretained q=_postedWrites;
    uint64_t tail=atomic_load_explicit(&q->tail,memory_order_relaxed);
    uint64_t head=atomic_load_explicit(&q->head,memory_order_acquire);
    if (head==tail && !atomic_load_explicit(&q->overflow,memory_order_acquire)) return;
    BOOL all=NO;
    while (tail<head) {
        G3PostedRange range=q->ring[tail++%G3PostedCapacity];
        if (!range.bytes) all=YES;
        if (!all) [self invalidatePhysical:range.lo bytes:range.bytes cause:G3ColorLabel];
    }
    atomic_store_explicit(&q->tail,tail,memory_order_release);
    if (atomic_load_explicit(&q->overflow,memory_order_acquire)) {
        __attribute__((objc_precise_lifetime)) NSData *extra;
        @synchronized (q) {
            extra=q->extra;
            q->extra=nil;
            atomic_store_explicit(&q->overflow,false,memory_order_release);
        }
        const G3PostedRange *ranges=extra.bytes;
        for (NSUInteger i=0;i<extra.length/sizeof(*ranges);i++) {
            if (!ranges[i].bytes) all=YES;
            if (!all) [self invalidatePhysical:ranges[i].lo bytes:ranges[i].bytes cause:G3ColorLabel];
        }
    }
    if (all) for (G3Region *region in _regions.allValues) g3InvalidateSpan(&region->span,G3ColorFragmented,1);
}

// Stage the new physical registration before replacing a live owner.
// A failed new view must not remove the old owner's physical alias index.
- (BOOL)track:(id)key kind:(unsigned)kind address:(uintptr_t)address bytes:(NSUInteger)bytes {
    return [self track:key kind:kind address:address bytes:bytes expectedEpoch:UINT64_MAX];
}
- (BOOL)track:(id)key kind:(unsigned)kind address:(uintptr_t)address bytes:(NSUInteger)bytes expectedEpoch:(uint64_t)expected {
    if (!key) return NO;
    [self consumePostedWrites];
    for (unsigned n=0;n<3;++n) {
        uint64_t lo,capacity,epoch;
        if (!g3StableResourceWindow(address,bytes,&lo,&capacity,&epoch) ||
            (expected!=UINT64_MAX && expected!=epoch)) return NO;
        if (!_index.capacity && !g3IndexInit(&_index,capacity)) return NO;
        G3Region *r=[G3Region new];
        r->generation=epoch;
        r->span=(G3Span){.lo=lo,.hi=lo+bytes,.guest=address,.kind=kind,.lastRead=_issued+1};
        if (_lastLabelFence && _lastLabelFence>_timeline.done) {
            g3IndexVisit(&_index,lo,bytes,^(G3Span *s) {
                if (s->kind==G3WritebackRange && s->lastWrite>r->span.pendingLabel)
                    r->span.pendingLabel=s->lastWrite;
            });
        }
        if (!g3IndexUpdate(&_index,&r->span,1)) return NO;
        if (runtime_memory_metal_generation()!=epoch) {
            g3IndexUpdate(&_index,&r->span,0);
            continue;
        }
        [self forget:key];
        _regions[key]=r;
        return YES;
    }
    return NO;
}
- (BOOL)validDepthAt:(uintptr_t)address owner:(G3DepthOwnerState *)owner {
    if (!_boundDepthRegion || _boundDepthKey!=address) {
        _boundDepthRegion=_regions[@(address)];
        _boundDepthKey=address;
    }
    return [self validRegion:_boundDepthRegion depthOwner:owner];
}
- (BOOL)valid:(id)key { return [self validRegion:_regions[key] depthOwner:NULL]; }
- (BOOL)valid:(id)key depthOwner:(G3DepthOwnerState *)owner {
    return [self validRegion:_regions[key] depthOwner:owner];
}
- (BOOL)validRegion:(G3Region *)r depthOwner:(G3DepthOwnerState *)owner {
    if (!r || r->span.version) {
        if(owner) *owner=r ? G3DepthOwnerInvalidated : G3DepthOwnerUnregistered;
        return NO;
    }
    if (r->span.pendingLabel) {
        if (r->span.pendingLabel>_timeline.done) {
            if(owner) *owner=G3DepthOwnerPendingWrite;
            return NO;
        }
        r->span.pendingLabel=0;
    }
    [self consumePostedWrites];
    if (r->span.version) {
        if(owner) *owner=G3DepthOwnerInvalidated;
        return NO;
    }
    uint64_t epoch=runtime_memory_metal_generation();
    if (r->generation!=epoch || (epoch&1)) {
        uint64_t lo,capacity;
        if (!g3StableResourceWindow(r->span.guest,r->span.hi-r->span.lo,&lo,&capacity,&epoch)) {
            if(owner) *owner=G3DepthOwnerMappingUnstable;
            return NO;
        }
        if(lo!=r->span.lo) {
            if(owner) *owner=G3DepthOwnerRemapped;
            return NO;
        }
        r->generation=epoch;
    }
    r->span.lastRead=_issued+1;
    return YES;
}

- (BOOL)registerTextureTarget:(uintptr_t)address bytes:(NSUInteger)bytes owner:(id)owner {
    NSNumber *key=@(address);
    if (![self track:key kind:G3TargetRange address:address bytes:bytes]) return NO;
    G3Region *r=_regions[key];
    r->textureOwner=owner;
    return YES;
}

- (BOOL)validTextureTarget:(uintptr_t)address owner:(id)owner status:(G3ColorStatus *)status {
    if (!_boundColorRegion || _boundColorKey!=address) {
        _boundColorRegion=_regions[@(address)];
        _boundColorKey=address;
    }
    G3Region *r=_boundColorRegion;
    if (!r || r->span.kind!=G3TargetRange || r->textureOwner!=owner) {
        if (status) *status=(G3ColorStatus){G3DepthOwnerUnregistered,r ? G3ColorOwnerMismatch : G3ColorNoWrite};
        return NO;
    }
    BOOL valid=[self validRegion:r depthOwner:status ? &status->owner : NULL];
    if (status) {
        if (valid) status->owner=G3DepthOwnerValid;
        status->cause=r->span.invalidation;
    }
    return valid;
}

- (void)storedTextureTarget:(uintptr_t)address owner:(id)owner {
    G3Region *source=_regions[@(address)];
    if (!source || source->span.kind!=G3TargetRange || source->textureOwner!=owner) return;
    // Store belongs to the physical allocation captured at encode time. An
    // unrelated mapping update cannot cancel this write or move it to a new
    // VA backing. Revalidate the mapping separately before the next lookup.
    uint64_t sequence=_issued+!!_active;
    source->span.lastWrite=sequence;
    g3IndexVisit(&_index,source->span.lo,source->span.hi-source->span.lo,^(G3Span *s) {
        if (s==&source->span || s->kind==G3WritebackRange || s->kind==G3BufferRange) return;
        // An exact same-root name shares the pixels. Partial ranges or an
        // unrelated GPU texture never adopt this name and must refresh.
        if (s->kind==G3TargetRange && s->lo==source->span.lo && s->hi==source->span.hi) {
            G3Region *peer=self->_regions[@(s->guest)];
            if (owner && peer && &peer->span==s && peer->textureOwner==owner) {
                s->lastWrite=sequence;
                return;
            }
        }
        s->lastWrite=sequence;
        g3InvalidateSpan(s,G3ColorTargetStore,1);
    });
}

// A candidate storage rename consults the existing physical registration,
// not just a virtual address or the Metal resource ID. Strict fail-closed
// on remaps or writes; do not mutate the content epoch for a storage copy.
- (BOOL)textureTargetStamp:(G3TextureTargetStamp *)stamp address:(uintptr_t)address {
    [self consumePostedWrites];
    return [self snapshotTextureTarget:stamp address:address];
}

#if G3_AIR_NATIVE_HORPLUS_SPOTS || G3_AIR_GLYPH_ROI || defined(G3_HOST_EOP_PROBE)
// These actions do not publish guest state or change query coalescing.
- (void)onHorReadback:(void (^)(void))readback {
    [_active.post addObject:[^BOOL{ readback(); return YES; } copy]];
}
#endif
#if G3_AIR_NATIVE_HORPLUS_SPOTS
- (BOOL)peekTextureTarget:(G3TextureTargetStamp *)stamp address:(uintptr_t)address {
    G3PostedWrites *q=_postedWrites;
    const uint64_t tail=atomic_load_explicit(&q->tail,memory_order_acquire);
    if (atomic_load_explicit(&q->head,memory_order_acquire)!=tail ||
        atomic_load_explicit(&q->overflow,memory_order_acquire)) return NO;
    return [self snapshotTextureTarget:stamp address:address] &&
           atomic_load_explicit(&q->head,memory_order_acquire)==tail &&
           !atomic_load_explicit(&q->overflow,memory_order_acquire);
}
#endif
- (BOOL)snapshotTextureTarget:(G3TextureTargetStamp *)stamp address:(uintptr_t)address {
    G3Region *r=_regions[@(address)];
    if (!r || r->span.kind!=G3TargetRange || r->span.version) return NO;
    uint64_t generation,lo,capacity;
    if (!g3StableResourceWindow(address,r->span.hi-r->span.lo,&lo,&capacity,&generation) || lo!=r->span.lo)
        return NO;
    __block BOOL pending=NO;
    const uint64_t done=_timeline.done;
    g3IndexVisit(&_index,lo,r->span.hi-lo,^(G3Span *s) {
        if (s->kind==G3WritebackRange && s->lastWrite>done) pending=YES;
    });
    if (pending || runtime_memory_metal_generation()!=generation) return NO;
    *stamp=(G3TextureTargetStamp){lo,r->span.hi,generation,r->span.version,r->span.lastWrite};
    return YES;
}

- (BOOL)motionMaterial:(uintptr_t)address bytes:(NSUInteger)bytes
                 color:(uintptr_t)color depth:(uintptr_t)depth stencil:(uintptr_t)stencil {
    // The tile pass already published the two attachment writes. Require
    // disjoint physical memory for the full BC chain including skipped mips.
    if (!address || !bytes || !color || !depth || !stencil) return NO;
    [self consumePostedWrites];
    G3TextureTargetStamp c,z;
    if (![self snapshotTextureTarget:&c address:color] || ![self snapshotTextureTarget:&z address:depth] ||
        c.map!=z.map || (z.hi-z.lo)%4) return NO;
    uint64_t lo,cap,map,s,stencilBytes=(z.hi-z.lo)/4;
    if (!g3StableResourceWindow(address,bytes,&lo,&cap,&map) || map!=c.map ||
        !g3StableResourceWindow(stencil,stencilBytes,&s,&cap,&map) || map!=c.map)
        return NO;
    uint64_t hi=lo+bytes;
    return (hi<=c.lo || lo>=c.hi) && (hi<=z.lo || lo>=z.hi) && (hi<=s || lo>=s+stencilBytes);
}

- (BOOL)independentFill:(uintptr_t)color depth:(uintptr_t)depth stencil:(uintptr_t)stencil {
    if (!color || !depth || !stencil || color==depth || color==stencil) return NO;
    [self consumePostedWrites];
    G3TextureTargetStamp a,z;
    if (![self snapshotTextureTarget:&a address:color] || ![self snapshotTextureTarget:&z address:depth] ||
        a.map!=z.map || (a.lo<z.hi && z.lo<a.hi)) return NO;
    // GNM D32 has a separate one-byte stencil plane per depth sample.
    // Only the depth range is in the target registry.
    uint64_t lo,capacity,epoch,bytes=(z.hi-z.lo)/4;
    return !((z.hi-z.lo)%4) && g3StableResourceWindow(stencil,bytes,&lo,&capacity,&epoch) &&
           epoch==a.map && (a.hi<=lo || lo+bytes<=a.lo);
}


// The GNM encoder owns both indexes. The slot saves only the map lookup.
// All hits must still check posted writes, aliases and the current VA mapping.
- (id<MTLTexture>)sampled:(NSData *)key {
    return [self sampled:key requiredWidth:0 wasTracked:NULL];
}
- (id<MTLTexture>)sampled:(NSData *)key requiredWidth:(NSUInteger)width wasTracked:(BOOL *)tracked {
    return [self sampled:key requiredWidth:width wasTracked:tracked matchTiled:NULL];
}
- (id<MTLTexture>)sampled:(NSData *)key requiredWidth:(NSUInteger)width wasTracked:(BOOL *)tracked
              matchTiled:(int (*)(uintptr_t,const void *,uint64_t))matches {
    NSUInteger slot=g3SampleSlot(key);
    G3Region *r=_sampleSlots[slot];
    if (!r || r->sampleKey!=key) {
        r=_regions[key];
        if (r && r->sampleKey==key) _sampleSlots[slot]=r;
    }
    if (tracked) *tracked=r && r->sampled!=nil;
    if (r && r->sampled && (!width || r->sampled.width==width) && [self validRegion:r depthOwner:NULL]) {
        r->last_ns=_useTime;
        if (_profile) ++_hits;
        return r->sampled;
    }
    // A tiled transfer can invalidate an image without changing any
    // bytes. Compare the entire padded backing under the VM lock. Keep the
    // old texture immutable, even when previous draws are still in flight.
    if (matches && r && r==_tiledSample && r->span.version && !width) {
        NSData *bytes=_tiledBytes;
        uint64_t epoch=runtime_memory_metal_generation();
        // Renew the physical index and pending label dependencies as for
        // a fresh upload. A remap during comparison invalidates the match.
        if (!(epoch&1) && r->generation==epoch &&
            matches(r->span.guest,bytes.bytes,bytes.length) &&
            [self registerSampled:r->sampled key:key address:r->span.guest
                            bytes:bytes.length generation:epoch upload:NO]) {
            [self rememberTiledBytes:bytes forKey:key];
            if (_profile) ++_hits;
            return r->sampled;
        }
    }
    if (_profile) {
        ++_misses;
        if (r) ++_stale;
    }
    return nil;
}
- (BOOL)cacheSampled:(id<MTLTexture>)image key:(NSData *)key address:(uintptr_t)address bytes:(NSUInteger)bytes
           generation:(uint64_t)expected {
    return [self registerSampled:image key:key address:address bytes:bytes generation:expected upload:YES];
}
- (BOOL)registerSampled:(id<MTLTexture>)image key:(NSData *)key address:(uintptr_t)address
                  bytes:(NSUInteger)bytes generation:(uint64_t)expected upload:(BOOL)upload {
    if (_profile && upload) _uploads+=bytes;
    if (!image || (expected&1) || ![self track:key kind:G3ImageRange address:address bytes:bytes expectedEpoch:expected]) {
        if (_profile) ++_untracked;
        return NO;
    }
    G3Region *r=_regions[key];
    r->last_ns=_useTime;
    r->sampleKey=[key copy];
    r->sampled=image;
    if (upload && _optimizeMaterials && _active && image.storageMode==MTLStorageModeShared &&
        image.usage==MTLTextureUsageShaderRead && image.allowGPUOptimizedContents)
        [_newMaterials addObject:image];
    r->alloc_bytes=image.allocatedSize;
    _textureBytes+=r->alloc_bytes;
    return YES;
}

// Keep only the last repeatedly uploaded tiled image. The caller transfers
// its private snapshot and never mutates it after registration.
- (void)rememberTiledBytes:(NSData *)bytes forKey:(NSData *)key {
    G3Region *r=_regions[key];
    if (!r || !r->sampled || bytes.length!=r->span.hi-r->span.lo ||
        bytes.length>8u*1024*1024 || _cachePressure.windowLimit==G3WindowTight) return;
    _tiledSample=r;
    _tiledBytes=bytes;
}
// PS4 Native TextureCache::EvictSampled, adapted to the existing ObjC
// resource index. Keep GPU-owned surfaces separate. Flight resources
// hold independent strong references until their own command retires.
- (BOOL)sweepCaches {
    _lastSweep=_useTime;
    uint64_t charged=_device.currentAllocatedSize;
    ps4_gpumem_budget_update(&_pressure,&_memoryPolicy,charged);
    int purge=ps4_gpumem_purge_due(&_purge,_pressure.over,charged);
    const uint64_t available=g3AppHeadroom();
    const G3MemoryLevel level=atomic_load_explicit(&g3MemoryLevel,memory_order_relaxed);
    uint64_t target=g3CacheSweep(&_cachePressure,_useTime,available,level,charged,_memoryPolicy.budget);
    uint64_t bytes=_textureBytes;
    if (purge || target || level!=G3MemoryNormal || available<G3HeadroomLow) {
        _tiledSample=nil;
        _tiledBytes=nil;
        _idleFeedback=nil;
        [self releaseExposureStorage];
    }
    if (!purge && target && bytes) {
        // nxnative-style proactive trim. Reuse the same age and completion
        // checks as budget eviction. Never lower the configured cache budget.
        ps4_texcache_policy policy=_texturePolicy;
        policy.budget=policy.low_water=bytes>target ? bytes-target : 0;
        if (level==G3MemoryCritical || available<G3HeadroomCritical)
            policy.keep_ns=policy.press_ns;
        [self trimSampled:policy purge:NO limit:G3PressureTrimLimit];
    } else if (ps4_texcache_evict_due(&_texturePolicy,bytes,purge)) {
        [self trimSampled:_texturePolicy purge:purge limit:UINT64_MAX];
    }
    return [self trimWindowsTo:_cachePressure.windowLimit];
}

// A failed large allocation may leave usable storage in the cache even
// when there is no room to create another texture. Detach it from both
// indexes before the caller overwrites every mip. Never recycle targets.
- (id<MTLTexture>)takeCompletedTexture:(MTLTextureDescriptor *)desc {
    if (!_textureBytes || desc.textureType!=MTLTextureType2D) return nil;
    uint64_t done=_timeline.done;
    G3Region *oldest=nil;
    MTLTextureSwizzleChannels wanted=desc.swizzle;
    for (id key in _regions) {
        G3Region *r=_regions[key];
        if (!r->sampled || r->span.lastRead>done || (oldest && oldest->last_ns<=r->last_ns)) continue;
        id<MTLTexture> t=r->sampled;
        if (t.width!=desc.width || t.height!=desc.height || t.pixelFormat!=desc.pixelFormat ||
            t.textureType!=desc.textureType || t.mipmapLevelCount!=desc.mipmapLevelCount ||
            t.storageMode!=desc.storageMode || t.usage!=desc.usage || t.parentTexture) continue;
        MTLTextureSwizzleChannels s=t.swizzle;
        if (s.red==wanted.red && s.green==wanted.green && s.blue==wanted.blue && s.alpha==wanted.alpha)
            oldest=r;
    }
    if (!oldest) return nil;
    id<MTLTexture> texture=oldest->sampled;
    [self forget:oldest->sampleKey];
    return texture;
}

- (uint64_t)reclaimSampledTextures {
    // An actual allocation failed. Waive only the idle-time threshold,
    // never the last GPU reader's completion fence.
    ps4_texcache_policy policy=_texturePolicy;
    policy.press_ns=0;
    uint64_t feedbackBytes=_idleFeedback.allocatedSize+[self releaseExposureStorage];
    _tiledSample=nil;
    _tiledBytes=nil;
    _idleFeedback=nil;
    return [self trimSampled:policy purge:YES limit:UINT64_MAX]+feedbackBytes;
}

- (uint64_t)trimSampled:(ps4_texcache_policy)policy purge:(int)purge limit:(uint64_t)limit {
    if (!_textureBytes) return 0;
    _evictItems.length=_regions.count*sizeof(ps4_texcache_item);
    ps4_texcache_item *items=_evictItems.mutableBytes;
    uint64_t count=0,total=0,freed=0;
    for (id key in _regions) {
        G3Region *r=_regions[key];
        if (!r->sampled) continue;
        items[count]=(ps4_texcache_item){r->last_ns,r->span.lastRead,r->alloc_bytes,count};
        [_evictKeys addObject:key];
        ++count;
        total+=r->alloc_bytes;
    }
    uint64_t n=ps4_texcache_select(items,count,total,&policy,purge,_useTime,_timeline.done,&freed);
    if (n>limit) {
        n=limit;
        freed=0;
        for (uint64_t i=0;i<n;++i) freed+=items[i].bytes;
    }
    for (uint64_t i=0;i<n;++i) {
        [self forget:_evictKeys[items[i].id]];
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        g3PhaseEvicted();
#endif
    }
    [_evictKeys removeAllObjects];
    if (_profile) _evicted+=n;
    return freed;
}
// A missing VA entry does not rule out a live physical alias or a
// pending write. If an old surface outlived its mapping, require fully
// disjoint storage before reading either a clear or actual guest pixels.
- (uint64_t)dualColorBacking:(uintptr_t)address bytes:(NSUInteger)bytes physical:(uint64_t *)physical {
    [self consumePostedWrites];
    G3Region *old=_regions[@(address)];
    uint64_t lo,capacity,epoch;
    if (!g3StableResourceWindow(address,bytes,&lo,&capacity,&epoch)) return 0;
    if (old && (old->span.kind!=G3TargetRange ||
                (lo<old->span.hi && old->span.lo<lo+bytes))) return 0;
    uint64_t done=_timeline.done;
    __block BOOL busy=NO;
    g3IndexVisit(&_index,lo,bytes,^(G3Span *r) {
        if ((r->kind==G3TargetRange && !r->version) || r->pendingLabel>done ||
            (r->kind==G3WritebackRange && r->lastWrite>done)) busy=YES;
    });
    if (busy || runtime_memory_metal_generation()!=epoch) return 0;
    if (physical) *physical=lo;
    return epoch;
}

- (BOOL)backingCurrent:(uintptr_t)address bytes:(NSUInteger)bytes {
    [self consumePostedWrites];
    uint64_t lo,capacity;
    if (runtime_memory_metal_window(address,bytes,&lo,&capacity)<0) return NO;
    __block BOOL current=YES;
    g3IndexVisit(&_index,lo,bytes,^(G3Span *r) {
        if (!r->version && r->kind==G3TargetRange) current=NO;
    });
    return current;
}
- (void)wrote:(uintptr_t)address bytes:(NSUInteger)bytes {
    uint64_t lo,capacity;
    if (runtime_memory_metal_window(address,bytes,&lo,&capacity)<0) {
        // Fragmented CPU mappings have no single physical interval.
        for (G3Region *r in _regions.allValues) g3InvalidateSpan(&r->span,G3ColorFragmented,1);
        return;
    }
    [self invalidatePhysical:lo bytes:bytes cause:G3ColorDMA];
}
- (void)invalidatePhysical:(uint64_t)lo bytes:(uint64_t)bytes cause:(G3ColorInvalidation)cause {
    uint64_t sequence=_issued+!!_active;
    g3IndexVisit(&_index,lo,bytes,^(G3Span *r) {
        if (r->kind==G3WritebackRange) return;
        r->lastWrite=sequence;
        g3InvalidateSpan(r,cause,1);
    });
}
// The pinned writer established a single physical translation. Invalidate
// each overlapping owner once, testing partial aliases against actual words
// so a hole between tiles (or a clipped edge) remains valid.
- (void)wrotePixels32:(const uint32_t *)map count:(size_t)count physicalBase:(uint64_t)base {
    if (!count) return;
    uint32_t low=UINT32_MAX,high=0;
    for (size_t i=0;i<count;i++) {
        low=MIN(low,map[i]);
        high=MAX(high,map[i]);
    }
    const uint64_t lo=base+low,end=base+high+4,sequence=_issued+!!_active;
    g3IndexVisit(&_index,lo,end-lo,^(G3Span *r) {
        if (r->kind==G3WritebackRange) return;
        if (r->lo>lo || r->hi<end) {
            size_t i=0;
            for (;i<count;i++) {
                uint64_t at=base+map[i];
                if (at<r->hi && at+4>r->lo) break;
            }
            if (i==count) return;
        }
        r->lastWrite=sequence;
        g3InvalidateSpan(r,G3ColorWriteback,1);
    });
}
// Query the shared nxnative physical index once for a group of writes.
// The covering span is only a broad-phase query. Each candidate must
// intersect an actual run, including when the runs wrap between tiles.
- (void)wroteRuns:(const uint32_t *)runs count:(size_t)count physical:(const uint64_t *)physical {
    if (!count) return;
    uint64_t lo=UINT64_MAX,end=0;
    for (size_t i=0;i<count;i++) {
        const uint64_t at=physical[i],bytes=runs[i*2+1];
        if (at==UINT64_MAX || bytes>UINT64_MAX-at) {
            // A single store crossed non-contiguous physical mappings.
            for (G3Region *region in _regions.allValues) g3InvalidateSpan(&region->span,G3ColorFragmented,1);
            return;
        }
        lo=MIN(lo,at);
        end=MAX(end,at+bytes);
    }
    const uint64_t sequence=_issued+!!_active;
    g3IndexVisit(&_index,lo,end-lo,^(G3Span *r) {
        if (r->kind==G3WritebackRange) return;
        if (r->lo<=lo && r->hi>=end) {
            r->lastWrite=sequence;
            g3InvalidateSpan(r,G3ColorWriteback,count);
            return;
        }
        for (size_t i=0;i<count;i++) {
            uint64_t at=physical[i];
            if (at<r->hi && at+runs[i*2+1]>r->lo) {
                r->lastWrite=sequence;
                g3InvalidateSpan(r,G3ColorWriteback,1);
            }
        }
    });
}
- (BOOL)overlap:(uintptr_t)first with:(uintptr_t)second bytes:(NSUInteger)bytes {
    if (first==second) return YES;
    uint64_t a,b,cap;
    return runtime_memory_metal_window(first,bytes,&a,&cap)>=0 &&
           runtime_memory_metal_window(second,bytes,&b,&cap)>=0 &&
           a<b+bytes && b<a+bytes;
}
- (G3Range)guestRange:(uintptr_t)address bytes:(NSUInteger)bytes {
#if defined(G3_HOST_EOP_PROBE)
    if (fixedFrame) return (G3Range){0}; // Force the existing stream/index snapshots.
#endif
    if (bytes<1024) return (G3Range){0};
    return [self sharedWindow:address bytes:bytes physical:NULL];
}
- (BOOL)dropWindowAt:(uint64_t)base {
    G3Window *old=(__bridge_transfer G3Window *)nvn_hm_del(&_windows,&base);
    if (!old) return NO;
    G3BoundWindow *bound=&_boundWindows[g3WindowSlot(base)];
    if (bound->base==base) bound->range.length=0;
    g3IndexUpdate(&_index,&old->span,0);
    _wired-=old->range.length;
    return YES;
}

// A flight retains every mapping it uses. Evicting its index entry would
// allocate another mmap and Metal buffer on the next access, while the
// first is still wired. Trim any excess once those flights have completed.
- (BOOL)trimWindowsTo:(uint64_t)limit {
    if (_wired<=limit) return YES;
    const uint64_t done=_timeline.done;
    while (_wired>limit) {
        G3Window *oldest=nil;
        for (uint32_t i=0;i<_windows.cap;i++) {
            G3Window *w=(__bridge G3Window *)_windows.vals[i];
            if (w && w->span.lastRead<=done && (!oldest || w->span.lastRead<oldest->span.lastRead))
                oldest=w;
        }
        if (!oldest) break;
        if (![self dropWindowAt:oldest->span.lo]) return NO;
    }
    return YES;
}

- (int64_t)reclaimIdleWindows {
    // Each retained no-copy buffer has its own mmap of the guest pages.
    // Leave room for textures after the first allocation failure instead
    // of immediately rebuilding the full 192 MiB mapping cache.
    g3ConstrainWindows(&_cachePressure);
    uint64_t before=_wired,done=_timeline.done;
    // Deleting shifts entries in this open-addressed table. Recheck the
    // slot that was just vacated. The table is owned by the PM4 worker.
    for (uint32_t i=0;i<_windows.cap;) {
        G3Window *window=(__bridge G3Window *)_windows.vals[i];
        if (!window || window->span.lastRead>done) { ++i; continue; }
        if (![self dropWindowAt:window->span.lo]) return -1;
    }
    return before-_wired;
}

- (G3Range)sharedWindow:(uintptr_t)address bytes:(NSUInteger)bytes physical:(uint64_t *)resolved {
    if (!_active || !address || (address&3) || !bytes || bytes>32u*1024*1024) return (G3Range){0};
    uint64_t physical,capacity;
    int fd=runtime_memory_metal_window(address,bytes,&physical,&capacity);
    if (fd<0) return (G3Range){0};
    uint64_t base=physical&~(uint64_t)(WindowBytes-1);
    NSUInteger offset=physical-base;
    // Translate every guest VA first, even when the last draw used it.
    // Only the physical lookup and per-flight registration can be reused.
    G3BoundWindow *bound=&_boundWindows[g3WindowSlot(base)];
    if (bound->base==base && bound->fence==_issued+1 && offset+bytes<=bound->range.length) {
        if (resolved) *resolved=physical;
        if (_profile) _shared+=bytes;
        return g3WindowSlice(bound->range,offset,bytes);
    }
    G3Window *window=(__bridge G3Window *)nvn_hm_get(&_windows,&base);
    if (!window || offset+bytes>window->range.length) {
        NSUInteger span=(offset+bytes+WindowBytes-1)&~(NSUInteger)(WindowBytes-1);
        span=MIN(span,capacity-base);
        void *p=mmap(NULL,span,PROT_READ|PROT_WRITE,MAP_SHARED,fd,(off_t)base);
        if (p==MAP_FAILED) return (G3Range){0};
        window=[G3Window new];
        window->buffer=[_device newBufferWithBytesNoCopy:p length:span options:MTLResourceStorageModeShared
                              deallocator:^(void *data,NSUInteger size) { munmap(data,size); }];
        if (!window->buffer) { munmap(p,span); return (G3Range){0}; }
        window->range=(G3Range){window->buffer.gpuAddress,window->buffer.contents,window->buffer.length};
        if (!_index.capacity && !g3IndexInit(&_index,capacity)) return (G3Range){0};
        // A larger same-base mapping supersedes a shorter one. Its
        // original buffer stays owned by any flight already using it.
        if (nvn_hm_get(&_windows,&base) && ![self dropWindowAt:base]) return (G3Range){0};
        uint64_t limit=_cachePressure.windowLimit;
        if (![self trimWindowsTo:limit>span ? limit-span : 0]) return (G3Range){0};
        window->span=(G3Span){.lo=base,.hi=base+span,.kind=G3BufferRange};
        if (!g3IndexUpdate(&_index,&window->span,1)) return (G3Range){0};
        _wired+=span;
        nvn_hm_put(&_windows,&base,(__bridge_retained void *)window);
    }
    if (window->span.lastRead!=_active.fence) {
        [_active.residency addAllocation:window->buffer];
        [_active.objects addObject:window];
        window->span.lastRead=_active.fence;
    }
    if (resolved) *resolved=physical;
    if (_profile) _shared+=bytes;
    *bound=(G3BoundWindow){base,window->span.lastRead,window->range};
    return g3WindowSlice(window->range,offset,bytes);
}

// PS4 Native OcclEventDone. Track the physical extent conservatively for
// all pending generations. A predicate must see both words on every backend,
// including writes through an alias from a preceding command buffer.
- (uint64_t)producerFence:(uintptr_t)address bytes:(NSUInteger)bytes {
    // Like GOW3rehooked's FlushDeferredFor, intersect just the bytes
    // consumed by the CP. Predicates read 8 counter pairs, labels one word.
    uint64_t done=_timeline.done,latest=_issued+!!_active,lo,cap;
    if (latest<=done) return 0;
    if (runtime_memory_metal_window(address,bytes,&lo,&cap)<0 || lo>UINT64_MAX-bytes) {
        if (_traceQueries && _allocatorFrame%60==0) printf("G3 predicate unmapped F%llu seq=%llu\n",(uint64_t)_allocatorFrame,latest);
        return latest;
    }
    __block uint64_t write=0;
    g3IndexVisit(&_index,lo,bytes,^(G3Span *r) {
        if (r->kind==G3WritebackRange && r->lastWrite>write) write=r->lastWrite;
    });
    uint64_t gen=runtime_memory_metal_generation();
    for (uint64_t seq=latest;seq>done;--seq) {
        G3Flight *f=_slots[(seq-1)%_flightCapacity];
        if (!f || f.fence!=seq) {
            if (_traceQueries && _allocatorFrame%60==0) printf("G3 predicate unknown flight F%llu seq=%llu\n",(uint64_t)_allocatorFrame,latest);
            return latest;
        }
        BOOL unmapped=f->untracked || (f->usesVA && f->mapping!=gen);
        BOOL envelope=f.queryHi && lo<f.queryHi && lo+bytes>f.queryLo;
        BOOL exact=envelope && (_exactQueries || _traceQueries ? g3VisOverlapsRange(&f->querySpans,lo,bytes) : YES);
        if (unmapped || write==seq || envelope) {
            if (_traceQueries && _allocatorFrame%60==0)
                printf("G3 predicate F%llu phys=%llx seq=%llu issued=%llu done=%llu unmapped=%d write=%d envelope=%d exact=%d overflow=%u\n",
                       (uint64_t)_allocatorFrame,lo,seq,_issued,done,unmapped,write==seq,envelope,exact,f->querySpans.overflow);
            if (unmapped || write==seq || (_exactQueries ? exact : envelope)) return seq;
        }
    }
    return 0;
}
- (BOOL)waitLabel:(uintptr_t)address error:(NSError **)error {
    if (_active) return NO;
    if (_timeline.failed) return [_timeline wait:_issued timeoutMS:0 error:error];
    uint64_t producer=[self producerFence:address bytes:4];
    return !producer || [self waitResult:producer reason:G3WaitMemory error:error];
}
- (BOOL)pendingVisibility:(uintptr_t)address { return [self producerFence:address bytes:128]!=0; }
- (id<MTLBuffer>)meshPredicate:(uintptr_t)address slot:(unsigned *)slot {
    if (!_gpuPredicates || _strictWaits || !slot || _timeline.failed) return nil;
    uint64_t before=runtime_memory_metal_generation();
    uint64_t seq=[self producerFence:address bytes:128];
    if (!seq || seq>_issued || seq<=_timeline.done) return nil;
    G3Flight *f=_slots[(seq-1)%_flightCapacity];
    if (!f || f.fence!=seq || f->untracked || !f->mesh) return nil;
    G3MeshQueries *m=f->mesh;
    uint64_t lo,cap,gen;
    if (m->invalid || !m->source || before!=m->generation || !g3StableResourceWindow(address,128,&lo,&cap,&gen) ||
        gen!=m->generation || (f->usesVA && gen!=f->mapping)) return nil;
    for (unsigned k=0;k<f->writeCount;++k)
        if (lo<f->writes[k].hi && lo+128>f->writes[k].lo) return nil;
    unsigned i=g3MeshIndex(lo);
    if (!m->entries[i].slotPlusOne || m->entries[i].physical!=lo) return nil;
    *slot=m->entries[i].slotPlusOne-1;
    // A later commit may retire this producer while the same predicate
    // is still live. Keep its slots out of vis_take through the last reader.
    g3VisHoldReader(&_visibilityPool,m->source);
    return m->source;
}
- (BOOL)waitPredicate:(uintptr_t)address needsSeal:(BOOL *)seal error:(NSError **)error {
    *seal=NO;
    if (_timeline.failed) return [_timeline wait:_issued timeoutMS:0 error:error];
    uint64_t producer=[self producerFence:address bytes:128];
    if (!producer) return YES;
    if (_profile && _allocatorFrame%60==0)
        printf("Metal 4 predicate at %llu jobs: active=%d, trailing=%llu, segment draws=%llu, encoders=%lu\n",
               (uint64_t)_allocatorFrame,producer>_issued,_issued+!!_active-producer,_cut.draws,_active.encoders);
    if (producer>_issued) { *seal=YES; return YES; }
    return [self waitResult:producer reason:G3Predicate error:error];
}
// nxnative zero_buf. The per-flight resources hold any superseded
// generation through the last command using it, including split segments.
- (id<MTLBuffer>)growZeroVertices:(size_t)need {
#define g_dev _device
#define zb _zeroVertices
#define zn _zeroCapacity
#define res_add(b) do { [_active.objects addObject:(b)]; [_active.residency addAllocation:(b)]; _zeroLastUse=_active.fence; } while (0)
#define defer_obj_release(b) ((void)(b))
#include "third_party/nxnative/dm/gfx/nvn/zero_buffer.inc"
#undef defer_obj_release
#undef res_add
#undef zn
#undef zb
#undef g_dev
}
- (G3Range)zeroVertexRange:(NSUInteger)bytes {
    if (!_active || !bytes || bytes>(32u<<20)) return (G3Range){0};
    if (bytes>_zeroCapacity && ![self growZeroVertices:bytes]) return (G3Range){0};
    if (_zeroLastUse!=_active.fence) {
        [_active.objects addObject:_zeroVertices];
        [_active.residency addAllocation:_zeroVertices];
        _zeroLastUse=_active.fence;
    }
    if (_profile) { ++_zeroBinds; _zeroBytes+=bytes; }
    return (G3Range){_zeroVertices.gpuAddress,_zeroVertices.contents,bytes};
}
- (id<MTLBuffer>)visibilityBufferFrom:(unsigned *)first {
    if (!_active || !first) return nil;
    _visibilityPool.done=_timeline.done;
#if defined(G3_HOST_EOP_PROBE)
    if (fixedFrame) _visibilityPool.done=MIN(_visibilityPool.done,fixedFrame->reuseThrough);
#endif
    return g3VisBuffer(&_visibilityPool,first,_active.residency,_active.objects);
}
- (BOOL)consumeVisibility:(unsigned)slots {
    return _active && g3VisConsume(&_visibilityPool,slots);
}
- (BOOL)sealVisibility:(NSError **)error {
    // Keep partial counts in the ordered post stream. A later predicate can
    // now wait for just this query group without closing a newer encoder.
    if (!_active.queryHi) return [self cutAfterEncoder];
    if (![self submit:NO reason:G3Query error:error]) return NO;
    _visibilityFence=_issued;
    return [self begin:error];
}

- (BOOL)visibility:(id<MTLBuffer>)slots from:(unsigned)first count:(unsigned)count event:(uintptr_t)address {
    if (!_active || (count && ((uint64_t)first+count>slots.length/8 || !slots.contents))) return NO;
    uintptr_t dst=0;
    uint64_t lo=0,gen=_gpuPredicates ? runtime_memory_metal_generation() : 0;
    if (address) {
        if (!g3VisibilityEventValid(address,8)) return NO;
        G3Range range=[self sharedWindow:address bytes:120 physical:&lo];
        if (!range.contents || ((uintptr_t)range.contents&7)) return NO;
        dst=(uintptr_t)range.contents;
        _active.queryLo=MIN(_active.queryLo,lo);
        _active.queryHi=MAX(_active.queryHi,lo+120);
        if (_exactQueries || _traceQueries) g3VisTrack(&_active->querySpans,lo);
        if (_traceQueries && _allocatorFrame%60==0)
            printf("G3 ZPASS F%llu phys=%llx seq=%llu slots=%u draws=%llu enc=%lu\n",
                   (uint64_t)_allocatorFrame,lo,_active.fence,count,_cut.draws,_active.encoders);
        if (_profile && _allocatorFrame%60==0 && _active.queryLo==lo && _active.queryHi==lo+120)
            printf("Metal 4 first ZPASS at %llu jobs: generation=%llu, segment draws=%llu, encoders=%lu\n",
                   (uint64_t)_allocatorFrame,_active.fence,_cut.draws,_active.encoders);
    }
    if (_gpuPredicates && !_strictWaits) {
        if (!_active->mesh) _active->mesh=[G3MeshQueries new];
        if (gen!=runtime_memory_metal_generation()) _active->mesh->invalid=YES;
        g3MeshEvent(_active->mesh,address!=0,lo,gen,slots,first,count);
    }
    G3Occlusion *owner=_occlusion;
    if (_batchQueries) {
        G3QueryBatch *b=_active->pendingQueries;
        if (!b || b->n==G3QueryBatchMax || b->slots!=slots) {
            b=[G3QueryBatch new];
            b->slots=slots;
            [self onCompletion:^BOOL{
                const uint64_t *values=b->slots.contents;
                for (unsigned i=0;i<b->n;i++) {
                    const __typeof__(b->item[0]) *q=&b->item[i];
                    if (q->count && !g3VisibilityAdd(&owner->counter,values+q->first,q->count)) return NO;
                    if (q->dst && !g3VisibilityEvent(&owner->counter,q->dst,8,publishCounter)) return NO;
                }
                return YES;
            }];
            _active->pendingQueries=b;
            if (_profile) ++_queryGroups;
        }
        b->item[b->n++]=(__typeof__(b->item[0])){first,count,dst};
        if (_profile) ++_queryEvents;
        return YES;
    }
    [self onCompletion:^BOOL{
        if (count && !g3VisibilityAdd(&owner->counter,(const uint64_t *)slots.contents+first,count)) return NO;
        return !dst || g3VisibilityEvent(&owner->counter,dst,8,publishCounter);
    }];
    return YES;
}

- (BOOL)mirrorExposure:(id<MTLTexture>)source address:(uintptr_t)address {
    if (!_active || source.pixelFormat!=MTLPixelFormatRG16Float || source.width!=1 ||
        source.height!=1 || source.sampleCount!=1 || source.device!=_device) return NO;
    static dispatch_once_t once;
    dispatch_once(&once,^{
        g_dev=_device;
        g3Mirrors=[g_dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    });
    if (_device!=g_dev || !g3Mirrors) return NO;

    // Resolve and retain the original physical page through this flight.
    // A late completion must never follow a remapped virtual address.
    uint64_t offset;
    G3Range dst=[self sharedWindow:address bytes:4 physical:&offset];
    if (!dst.contents) return NO;
    id<MTLBuffer> staged=mrbuf_get(4);
    if (!staged) return NO;
    [self.commands useResidencySet:g3Mirrors];
    [_active.residency addAllocation:source.parentTexture ?: source];
    id<MTL4ComputeCommandEncoder> copy=[self.commands computeCommandEncoder];
    if (!copy) { mrbuf_put(staged); return NO; }
    orderedCompute(copy);
    g3ProfileStart(copy,'B',nil);
    G3_GRAPH(g3GraphImage("readback",0,source));
    enc_b_copy_texture_buffer(copy,source,0,0,MTLOriginMake(0,0,0),MTLSizeMake(1,1,1),staged,0,4,4);
    g3ProfileEnd(copy,0,'B');
    [copy endEncoding];
    [self encoded:@[source,staged]];
    uint64_t sequence=_active.fence;
    [self pendingWrite:offset bytes:4 flight:_active];
    g3IndexVisit(&_index,offset,4,^(G3Span *s) {
        if (s->kind==G3WritebackRange) return;
        s->lastWrite=sequence;
        if (s->kind!=G3BufferRange && !(s->kind==G3TargetRange && s->guest==address &&
                                      s->lo==offset && s->hi==offset+4)) g3InvalidateSpan(s,G3ColorExposure,1);
    });
    [self onCompletion:^BOOL{
        __atomic_store_n((uint32_t *)dst.contents,*(const uint32_t *)staged.contents,__ATOMIC_RELEASE);
        mrbuf_put(staged);
        return YES;
    }];
    return YES;
}

- (void)profilePacingFrom:(uint64_t)start to:(uint64_t)end {
    if (!_profile) return;
    os_unfair_lock_lock(&_timingLock);
    g3ReplaySleep(_timing,start*1.e-9,end*1.e-9);
    os_unfair_lock_unlock(&_timingLock);
}

- (void)profileFrame {
    if (!_profile || ++_frames%60) return;
    if (_batchQueries) printf("Metal 4 query publication at %u: %llu events in %llu ordered blocks\n",
            _frames,atomic_exchange(&_queryEvents,0),atomic_exchange(&_queryGroups,0));
    if (_optimizeMaterials) printf("Metal 4 GPU material layouts at %u: %llu new textures\n",_frames,atomic_exchange(&_optimizedMaterials,0));
    uint64_t commits=atomic_exchange(&_commits,0);
    uint64_t buffers=0,held=0,adds=0,updates=0,resTime=0;
    if (_recording) {
        os_unfair_lock_lock(&g_res_commit_mu);
        commits=g3Commits; buffers=g3Buffers; held=g3Held;
        g3Commits=g3Buffers=g3Held=0;
        adds=g3ResAdds; updates=g3ResUpdates; resTime=g3ResTime;
        g3ResAdds=g3ResUpdates=g3ResTime=0;
        os_unfair_lock_unlock(&g_res_commit_mu);
    }
    uint64_t bySeal[G3PassCount];
    os_unfair_lock_lock(&_timingLock);
    G3ReplayStats gpu=g3TakeReplayTiming(_timing);
    memcpy(bySeal,_gpuBySeal,sizeof(bySeal));
    memset(_gpuBySeal,0,sizeof(_gpuBySeal));
    os_unfair_lock_unlock(&_timingLock);
#define ReplayFormat "Metal 4 replay at %u (60 outputs): GPU %.2f ms, worker wait %.2f ms, %.1f passes, %.1f commits, %.1f MiB shared, %.1f MiB staged per output"
#if TARGET_OS_IOS
    // Repeat the effective policy so a rotated device log still describes
    // the measured window. A requested recorder may not own this queue.
    g3_mobile_log("Metal 4 policy at %u flight=%lu split=%d ahead_draws=%u publish_calls=%u",
        _frames,(unsigned long)_flightCapacity,pass_split_draws(),_recording ? _aheadDraws : 0,
        _recording ? (unsigned)G3PublishCalls : 0);
    g3_mobile_log(ReplayFormat,
#else
    printf(ReplayFormat "\n",
#endif
        _frames,gpu.totalNS/6e7,atomic_exchange(&_wait,0)/6e7,
        atomic_exchange(&_passes,0)/60.,commits/60.,
        atomic_exchange(&_shared,0)/62914560.,atomic_exchange(&_copied,0)/62914560.);
#undef ReplayFormat
    if (_merge) printf("Metal 4 batches at %u: %.2f buffers, %.2f commits, %.2f saved, %.2f held per output\n",
        _frames,buffers/60.,commits/60.,(buffers-commits)/60.,held/60.);
    if (_recording) {
        char record[256];
        snprintf(record,sizeof(record),"Metal 4 record at %u: %.1f calls, %.3f ms encode CPU, %.3f ms drain, %.1f drains, %.2f backpressure stalls per output",
            _frames,atomic_exchange(&g3RecCalls,0)/60.,atomic_exchange(&g3RecCPU,0)/6e7,
            atomic_exchange(&g3RecWait,0)/6e7,atomic_exchange(&g3RecDrains,0)/60.,
            atomic_exchange(&g3RecStalls,0)/60.);
        g3ReplaySummary(record);
        snprintf(record,sizeof(record),"Metal 4 flight residency at %u: %.1f adds, %.2f commits, %.3f ms commit wall per output",
                 _frames,adds/60.,updates/60.,resTime/6e7);
        g3ReplaySummary(record);
        snprintf(record,sizeof(record),"Metal 4 handoff at %u: %.2f async queries, %.1f records saved per output, %.2f early pass handoffs, %.2f async video writers",
                 _frames,atomic_exchange(&_queuedQueries,0)/60.,atomic_exchange(&g3RecSavings,0)/60.,
                 atomic_exchange(&_earlyPasses,0)/60.,atomic_exchange(&_queuedVideos,0)/60.);
        g3ReplaySummary(record);
    }
    char transfer[192];
    snprintf(transfer,sizeof(transfer),"Metal 4 transfer at %u early_segments=%llu tiled_maps=%llu map_ms_per_output=%.3f",
             _frames,atomic_exchange(&_transferLeads,0),atomic_exchange(&_transferMaps,0),
             atomic_exchange(&_transferMapNS,0)/6e7);
    g3ReplaySummary(transfer);
    uint64_t nullInputs=atomic_exchange(&_zeroBinds,0);
    if (nullInputs) printf("Metal 4 null vertex inputs at %u: %.1f bindings, %.3f MiB reused per output\n",
         _frames,nullInputs/60.,atomic_exchange(&_zeroBytes,0)/(60.*1048576.));
    if (_exposureHits || _exposureMisses)
        printf("Metal 4 exposure storage cumulative: reuse=%u misses=%u\n",_exposureHits,_exposureMisses);
    if (_feedbackHits || _feedbackAllocations) {
        printf("Metal 4 feedback snapshots cumulative: reuse=%u allocations=%u\n",_feedbackHits,_feedbackAllocations);
    }
    char textures[256];
    snprintf(textures,sizeof(textures),"Metal 4 sampled textures at %u: %.1f hits, %.1f uploads (%.2f MiB), %.1f stale, %.1f untracked, %.1f evictions per output, %.1f MiB cached",
        _frames,atomic_exchange(&_hits,0)/60.,atomic_exchange(&_misses,0)/60.,
        atomic_exchange(&_uploads,0)/(60.*1048576.),atomic_exchange(&_stale,0)/60.,
        atomic_exchange(&_untracked,0)/60.,atomic_exchange(&_evicted,0)/60.,_textureBytes/1048576.);
    g3ReplaySummary(textures);
    char line[1024];
    size_t n=snprintf(line,sizeof(line),
        "Metal 4 geometry %.1f draws, %.1f folded clears, waits slot=%.1f result=%.1f, missing GPU samples=%llu. Breaks/commits per output",
        atomic_exchange(&_draws,0)/60.,atomic_exchange(&_folds,0)/60.,
        atomic_exchange(&_waitSlot,0)/60.,atomic_exchange(&_waitResult,0)/60.,(uint64_t)gpu.invalid);
    for (unsigned i=0;i<G3PassCount && n<sizeof(line);i++) {
        uint64_t b=atomic_exchange(&_breaks[i],0),s=atomic_exchange(&_seals[i],0);
        if (b||s) n+=snprintf(line+n,sizeof(line)-n," %s=%.1f/%.1f",labels[i],b/60.,s/60.);
    }
    g3ReplaySummary(line);
    n=snprintf(line,sizeof(line),"Metal 4 GPU spans at %u samples=%u invalid=%u overflow=%u",
               _frames,gpu.samples,gpu.invalid,gpu.overflow);
    if (gpu.covered>=0)
        n+=snprintf(line+n,sizeof(line)-n," covered_ms=%.3f gap_ms=%.3f max_gap_ms=%.3f after_query_ms=%.3f",
                    gpu.covered*1000/60,gpu.gaps*1000/60,gpu.longestGap*1000,gpu.afterQuery*1000/60);
    if (gpu.covered>=0)
        n+=snprintf(line+n,sizeof(line)-n," producer_ms=%.3f recorder_ms=%.3f precommit_ms=%.3f queued_ms=%.3f unknown_ms=%.3f after_present_ms=%.3f",
                    gpu.producer*1000/60,gpu.recorder*1000/60,gpu.preCommit*1000/60,
                    gpu.queued*1000/60,gpu.unknown*1000/60,gpu.afterPresent*1000/60);
    n+=snprintf(line+n,sizeof(line)-n," query_leads=%llu lead_draws=%llu",
                atomic_exchange(&_queryLeads,0),atomic_exchange(&_queryLeadDraws,0));
    n+=snprintf(line+n,sizeof(line)-n," resizes=%llu merged_resizes=%llu",
                atomic_exchange(&_scanoutResizes,0),atomic_exchange(&_scanoutMerged,0));
    n+=snprintf(line+n,sizeof(line)-n," (ms per output by seal)");
    for (unsigned i=0;i<G3PassCount && n<sizeof(line);i++)
        if (bySeal[i]) n+=snprintf(line+n,sizeof(line)-n," %s=%.3f",labels[i],bySeal[i]/6e7);
    g3ReplaySummary(line);
    if (gpu.covered>=0) {
        snprintf(line,sizeof(line),"Metal 4 producer at %u before_submit_ms=%.3f boundary_ms=%.3f snapshot_ms=%.3f "
                 "dispatch_ms=%.3f pm4_ms=%.3f flip_wait_ms=%.3f untracked_ms=%.3f "
                 "pacing_overlap_ms=%.3f after_present_overlap_ms=%.3f prior_flip_overlap_ms=%.3f",
                 _frames,gpu.beforeJob*1000/60,gpu.boundary*1000/60,gpu.snapshot*1000/60,
                 gpu.dispatch*1000/60,gpu.worker*1000/60,gpu.flipWait*1000/60,gpu.noJob*1000/60,
                 gpu.pacedProducer*1000/60,gpu.postPresentProducer*1000/60,gpu.priorFlip*1000/60);
        g3ReplaySummary(line);
    }
    n=snprintf(line,sizeof(line),"Metal 4 result waits at %u (count/ms per output)",_frames);
    for (unsigned i=0;i<G3PassCount && n<sizeof(line);i++) {
        uint64_t count=atomic_exchange(&_waitCount[i],0),ns=atomic_exchange(&_waitNS[i],0);
        if (count||ns) n+=snprintf(line+n,sizeof(line)-n," %s=%.1f/%.2f",labels[i],count/60.,ns/6e7);
    }
    g3ReplaySummary(line);
}
@end
