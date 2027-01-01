// SPDX-License-Identifier: GPL-2.0-or-later
#import "MetalSubmit.h"
#import "Screen.h"
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
#include "DisplayFPS.h"
#include "PacingObservation.h"
#include <os/lock.h>
typedef struct {
    os_unfair_lock guard;
    G3PaceObservation samples;
    uint64_t windowStart, latestCopy;
    _Atomic(uint64_t) writeSerial, slotWriter[16];
} G3ScreenPacing;
#endif
#include "PrePlayGraphics.h"
#if G3_PLAY_ASPECT
#include "AdaptiveScene.h"
#import "TextureCapture.h"
// One atomic request carries the camera, validated render limit (1..16384)
// and dynamic toggle across the UI and PM4 threads.
typedef struct { G3PlayExtent picture; uint16_t width,height; bool adaptive; } G3SceneRequest;
static G3PlayExtent sceneLimit(G3SceneRequest request) {
    return (G3PlayExtent){request.width,request.height};
}
static G3PlayExtent initialScene(G3SceneRequest request) {
    return request.adaptive ? g3AdaptiveExtent(432,sceneLimit(request)) : sceneLimit(request);
}
#import "SpatialOutput.h"
#import <mach-o/getsect.h>
#import <mach-o/ldsyms.h>
G3PlayQuality g3ActiveQuality;
#endif
#include "MetalDisplayLink30.h"
#include "DualColorLayout.h"
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_DUAL_PADDED_PROOF
#include "AirNativeDualPadded.h"
#endif
#include "EopReceipt.h"
#include "FirstBattleReplay.h"
#include "BattleD2Variant.h"
#include "PerfPhases.h"
#import "GameFPS.h"
#import "MobileLifecycle.h"
#import "MobileLog.h"
#include "RenderDiagnostic.h"
#include "MobileEnv.h"
#include "RenderOptions.h"
#include "NxTiming.h"
#import "MetalReplay.h"
#import "PredicateDraw.h"
#include "PS4NativeCopyChain.h"
#include "PS4NativeComputePair.h"
#import "PostArguments.h"
#import "AuxBinding.h"
#include "UniformSnapshot.h"
#import "MetalPipelines.h"
#include "PsoLookahead.h"
#import "DrawState.h"
#import "MaterialGroup.h"
#import "DrawPsoLiveIndex.h"
#import "LiveLibrary.h"
#include "ComputeShader.h"
#import "QueueOrder.h"
#import "CommonColorLoad.h"
#include "OutputPass.h"
#include "Exposure.h"
#import "GPUTextureStorage.h"
#import "PassPlanner.h"
#import "PresentRing.h"
#import <QuartzCore/CAMediaTiming.h>
#import "SurfaceMap.h"
#import "TextureUpgrade.h"
#import "DepthResolve.h"
#import <objc/runtime.h>
#define G3_SURFACE_GET(address) g3SurfaceMapGet(&_surfaceMap,(uintptr_t)(address))
#define G3_SURFACE_PUT(address,texture) g3SurfaceMapPut(&_surfaceMap,(uintptr_t)(address),(texture))
#define G3_SURFACE_REMOVE(address) g3SurfaceMapPut(&_surfaceMap,(uintptr_t)(address),nil)
#define G3_SURFACE_COUNT (_surfaceMap.n)
#include "Texture.h"
#include "GnmLabels.h"
#include "TileLayout.h"
#include "TransferPlane.h"
#include <stdatomic.h>
#if TARGET_OS_OSX
#include <sys/event.h>
#include <errno.h>
#include <unistd.h>
#endif
// Same fixed-format renderer diagnostics; only the destination is host-specific.
#if TARGET_OS_IOS
#include <os/proc.h>
#define g3ProcessHeadroom() ((long long)os_proc_available_memory())
#define g3RenderLog(...) g3_mobile_log(__VA_ARGS__)
#else
#define g3ProcessHeadroom() (-1LL)
#define g3RenderLog(...) do { fprintf(stderr,__VA_ARGS__); fputc('\n',stderr); } while (0)
#endif


@class G3FGPresent;
#if G3_PLAY_ASPECT
#import "TemporalOutput.h"
#import "FrameGeneration.h"
#import <simd/simd.h>
#endif

extern int runtime_memory_is_mapped(uintptr_t address,uint64_t size);
extern int runtime_memory_metal_snapshot(uintptr_t address,void *out,uint64_t size);
extern int runtime_memory_uniform32(uintptr_t address,size_t bytes,uint32_t *pixel,uint64_t *physical);
extern uint64_t runtime_memory_metal_generation(void);
extern int runtime_memory_metal_window(uintptr_t address,uint64_t bytes,uint64_t *physical,uint64_t *capacity);
extern int runtime_memory_write_pixels32(uintptr_t base,const uint32_t *map,size_t count,
                                          const uint8_t *packed,uint64_t *physical);
extern int runtime_memory_write_backing_runs(uintptr_t base,const uint32_t *runs,size_t count,
                                             const void *packed,size_t packedBytes,size_t *completed,
                                             uint64_t *physical);
extern void runtime_memory_read_backing(uintptr_t address,void *data,uint64_t size);
extern int runtime_memory_write_backing(uintptr_t address,const void *data,uint64_t size);
#import <QuartzCore/CAMetalLayer.h>

// Only the serial GNM worker sets this bit. Avoid an ObjC flush call on
// every PM4 packet when the optional pair has no open encoder.
_Thread_local bool g3PS4ComputeEncoderOpen;

static id<MTLLibrary> library(id<MTLDevice> device, NSData *data, NSError **error) {
    if (!data.length) return nil;
    dispatch_data_t bytes = dispatch_data_create(data.bytes, data.length, nil, ^{ (void)data; });
    return [device newLibraryWithData:bytes error:error];
}

static void logComputeRequest(const G3Draw *,unsigned);
static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> code, NSString *name) {
    MTL4LibraryFunctionDescriptor *descriptor = [MTL4LibraryFunctionDescriptor new];
    descriptor.library = code;
    descriptor.name = name;
    return descriptor;
}

// The guest color export and T# descriptor both swap R and B on the
// B8G8R8A8 path. Metal texture views apply the read-side component map.
static id<MTLTexture> g3BGR(id<MTLTexture> texture, MTLPixelFormat format) {
    return [texture newTextureViewWithPixelFormat:format textureType:texture.textureType
                     levels:NSMakeRange(0,1) slices:NSMakeRange(0,1)
                     swizzle:MTLTextureSwizzleChannelsMake(MTLTextureSwizzleBlue,MTLTextureSwizzleGreen,
                                                            MTLTextureSwizzleRed,MTLTextureSwizzleAlpha)];
}

// GOW3 compatibility policy from gpu/shadps4/video_core/amdgpu/gow3_msaa.h.
// Never change the guest descriptors, pitches or sizes. Map only the known
// two-sample surfaces, and keep the choice immutable for this screen.
static inline unsigned hostSamples(unsigned guest,BOOL single) {
    return single && guest==2 ? 1 : guest;
}

static void requestDraw(MTKView *view) {
#if TARGET_OS_OSX
    view.needsDisplay = YES;
#else
    [view setNeedsDisplay];
#endif
}

#include "GeometryPass.inc"
#include "TextureOwnerState.h"

// Index the immutable offline program library by its GCN id, using the
// original nxnative 8-byte lookup path. The dictionaries own all values.
// Resource descriptors and fetch classes are still read at each PM4 draw.
typedef struct {
    BOOL reported[32], checkLiveFragment;
    uint32_t sameVertexReads;
    const uint8_t *fetch[32];
    const struct G3LayoutPlan *layout[32];
    __unsafe_unretained NSData *recipe[32];
    __unsafe_unretained NSString *name[32], *clip[32];
} G3ShaderRecord;

#if TARGET_OS_IOS
@interface G3Screen ()
@property(atomic,strong) G3MetalPipelines *pipelineCacheForFlush;
@end
#endif

#if G3_TRACK_GUEST_EOP
#include "EopSnapshots.inc"
#include "EopLookahead.h"
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
@class G3MetalDisplay30;
@interface G3Screen (MetalDisplay30Adapter)
- (void)host30Tick:(G3MetalDisplay30 *)driver drawable:(id<CAMetalDrawable>)drawable target:(CFTimeInterval)target interval:(CFTimeInterval)interval;
- (void)host30Watch:(G3MetalDisplay30 *)driver;
- (BOOL)submitViewDrawable:(id<CAMetalDrawable>)drawable explicitSource:(id<MTLTexture>)source
                    retire:(void (^)(void))retire;
@end

// Main owns the state machine. Only a bounded fallback acquisition runs off
// main; its lease prevents either display link or MTKView from racing the pool.
static const char g3DrawableLeaseKey;
static BOOL g3LayerLeased(CAMetalLayer *layer) {
    return objc_getAssociatedObject(layer,&g3DrawableLeaseKey)!=nil;
}
@interface G3MetalDisplay30 : NSObject<CAMetalDisplayLinkDelegate>
@property(nonatomic,weak) G3Screen *screen;
@property(nonatomic,weak) MTKView *view;
@property(nonatomic,weak) CAMetalLayer *layer;
@property(nonatomic,strong) CAMetalDisplayLink *metal;
@property(nonatomic,strong) CADisplayLink *fallback;
@property(nonatomic) uint64_t generation,lastUsable;
@property(nonatomic) BOOL watchdog;
@property(nonatomic,strong) id<CAMetalDrawable> fallbackDrawable;
@property(nonatomic) CFTimeInterval fallbackReadyUntil, fallbackRetryAt;
@property(nonatomic) G3Link30Targets targets;
@property(nonatomic) G3Link30Cadence cadence;
- (void)invalidate;
- (BOOL)startMetal;
- (void)startFallback;
- (void)acquireFallbackDrawable;
@end

@implementation G3MetalDisplay30
- (void)invalidate {
    [_metal invalidate]; _metal=nil;
    [_fallback invalidate]; _fallback=nil;
    _fallbackDrawable=nil;
}
- (BOOL)startMetal {
    @try {
        _metal=[[CAMetalDisplayLink alloc] initWithMetalLayer:_layer];
        if (!_metal) return NO;
        _metal.delegate=self;
        _metal.preferredFrameLatency=1;
        _metal.preferredFrameRateRange=CAFrameRateRangeMake(30,30,30);
        [_metal addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
        return YES;
    } @catch (__unused NSException *error) {
        [self invalidate];
        return NO;
    }
}
- (void)startFallback {
    // Never acquire a UIKit drawable while a Metal display link owns the
    // layer: simply pausing the CAMetalDisplayLink does not surrender it.
    [self invalidate];
    _fallback=[CADisplayLink displayLinkWithTarget:self selector:@selector(fallbackTick:)];
    _fallback.preferredFrameRateRange=CAFrameRateRangeMake(60,60,60);
    [_fallback addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
}
- (void)metalDisplayLink:(CAMetalDisplayLink *)link needsUpdate:(CAMetalDisplayLinkUpdate *)update {
    if (link==_metal) [_screen host30Tick:self drawable:update.drawable target:update.targetPresentationTimestamp interval:0];
}
- (void)fallbackTick:(CADisplayLink *)link {
    // The same timestamp phase is used in fallback; there is no wall timer
    // or MTKView setNeedsDisplay hop scheduling a competing present clock.
    if (link!=_fallback) return;
    id<CAMetalDrawable> drawable=CACurrentMediaTime()<=_fallbackReadyUntil ? _fallbackDrawable : nil;
    if (!drawable) _fallbackDrawable=nil;
    [_screen host30Tick:self drawable:drawable target:link.targetTimestamp interval:link.targetTimestamp-link.timestamp];
}
- (void)acquireFallbackDrawable {
    CAMetalLayer *layer=_layer;
    MTKView *view=_view;
    if (!_fallback || _fallbackDrawable || !layer || !view || g3LayerLeased(layer) ||
        CACurrentMediaTime()<_fallbackRetryAt) return;
    NSObject *lease=[NSObject new];
    objc_setAssociatedObject(layer,&g3DrawableLeaseKey,lease,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    __weak G3MetalDisplay30 *weakDriver=self;
    __weak MTKView *weakView=view;
    const CGSize requested=view.drawableSize;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE,0),^{
        @autoreleasepool {
            __block id<CAMetalDrawable> candidate=[layer nextDrawable];
            dispatch_async(dispatch_get_main_queue(),^{
                G3MetalDisplay30 *driver=weakDriver;
                MTKView *current=weakView;
                const G3MobileState state=g3_mobile_state();
                if (driver.fallback && driver.layer==current.layer && state.active &&
                    state.generation==driver.generation && CGSizeEqualToSize(requested,current.drawableSize)) {
                    if (candidate && candidate.texture.width==(NSUInteger)requested.width &&
                        candidate.texture.height==(NSUInteger)requested.height) {
                        driver.fallbackDrawable=candidate;
                        driver.fallbackReadyUntil=CACurrentMediaTime()+.100;
                    } else driver.fallbackRetryAt=CACurrentMediaTime()+.125;
                }
                // Release a stale result before another producer may acquire.
                candidate=nil;
                if (objc_getAssociatedObject(layer,&g3DrawableLeaseKey)==lease)
                    objc_setAssociatedObject(layer,&g3DrawableLeaseKey,nil,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
                if (!driver.fallback) requestDraw(weakView);
            });
        }
    });
}
@end
#endif

#ifdef GOW3_IOS_PLAY
static void g3IndexLibrary(void *context,const uint8_t *hash,uint64_t offset,uint32_t size,unsigned stage,
                           uint64_t program) {
    (void)program;
    [(__bridge G3PsoLibraries *)context addHash:hash offset:offset size:size stage:stage];
}
#endif

// Serial PM4 worker only. Keep one layout per side, never the guest pixels
// or a translation of the guest address. A changed rectangle is a miss.
enum { G3TransferCacheLimit=5u*1024*1024 };
typedef struct {
    unsigned key[9];
    NSData *__strong offsets;
} G3TransferMap;

static NSData *g3TransferOffsets(G3TransferMap *cache,unsigned mode,unsigned w,unsigned h,
                                 unsigned pitch,unsigned bits,unsigned x,unsigned y,
                                 unsigned width,unsigned height) {
    const unsigned key[]={mode,w,h,pitch,bits,x,y,width,height};
    if (cache->offsets && !memcmp(cache->key,key,sizeof(key))) return cache->offsets;
    cache->offsets=nil;
    // Descriptor dimensions and range have already been validated by transfer:.
    const size_t size=(size_t)width*height*sizeof(unsigned);
    NSMutableData *data=[[NSMutableData alloc] initWithLength:size];
    if (!data || !g3_tile_offsets(mode,w,h,pitch,bits,x,y,width,height,data.mutableBytes)) return nil;
    if (size<=G3TransferCacheLimit) {
        memcpy(cache->key,key,sizeof(key));
        cache->offsets=data;
    }
    return data;
}

#if G3_PLAY_ASPECT
// One direct presentation: its allocator, command buffer and residency set are
// free again after GPU feedback. 120 presentations a second reuse a few.
@interface G3PresentSlot : NSObject {
@public
    id<MTL4CommandAllocator> allocator;
    id<MTL4CommandBuffer> commands;
    id<MTLResidencySet> resident;
    id<MTLTexture> source;
}
@end
@implementation G3PresentSlot
@end
static os_unfair_lock g3PresentLock=OS_UNFAIR_LOCK_INIT;
static NSMutableArray<G3PresentSlot *> *g3PresentIdle;
enum { G3PresentIdleMax=8 };
static G3PresentSlot *g3TakePresentSlot(id<MTLDevice> device,id<MTLTexture> source) {
    G3PresentSlot *slot=nil;
    os_unfair_lock_lock(&g3PresentLock);
    // Least recently used first, unless one already holds this picture.
    for (G3PresentSlot *s in g3PresentIdle) if (s->source==source) { slot=s; break; }
    if (!slot && g3PresentIdle.count==G3PresentIdleMax) slot=g3PresentIdle.firstObject;
    if (slot) [g3PresentIdle removeObjectIdenticalTo:slot];
    os_unfair_lock_unlock(&g3PresentLock);
    if (!slot) {
        slot=[G3PresentSlot new];
        slot->allocator=[device newCommandAllocator];
        slot->commands=[device newCommandBuffer];
        slot->resident=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
        if (!slot->allocator || !slot->commands || !slot->resident) return nil;
    } else [slot->allocator reset];
    if (slot->source!=source) {
        [slot->resident removeAllAllocations];
        [slot->resident addAllocation:source];
        [slot->resident commit];
        slot->source=source;
    }
    return slot;
}
static void g3ReturnPresentSlot(G3PresentSlot *slot) {
    os_unfair_lock_lock(&g3PresentLock);
    if (!g3PresentIdle) g3PresentIdle=[NSMutableArray array];
    if (g3PresentIdle.count<G3PresentIdleMax) [g3PresentIdle addObject:slot];
    os_unfair_lock_unlock(&g3PresentLock);
}
#endif

@implementation G3Screen {
#if TARGET_OS_OSX
    int _refreshQueue;
#endif
    BOOL _macWriterExperiment, _forceWriterDrain, _confirmedManualWriterDrain;
#if G3_TRACK_GUEST_EOP
    G3EopSnapshots *_eopSnapshots;
    BOOL _mobileDrainAudit, _eopVerbose;
#if defined(G3_HOST_EOP_PROBE)
    uint64_t _auditSlotDrain, _auditSlotSubmit;
#endif
#if defined(G3_HOST_EOP_PROBE)
    BOOL _auditSnapshotPixels, _auditScanoutLive;
#endif
    G3EopSnapshot *_readingEop; // only serial VideoOut consumes this slot
#endif
    G3Pass *_pass;
    id<MTLComputePipelineState> _predicatePipeline;
    id<MTLBuffer> _predicateCounts;
    unsigned _predicateSlot;
    uint64_t _gpuPredicates, _cpuPredicates, _indirectDraws;
    BOOL _strictWaits, _singleSample, _traceFetch, _boundsSupported, _useUniformSnapshots;
    BOOL _ps4CopyChain, _ps4IndexMemo, _ps4IndexStats, _ps4DetileGPU, _ps4DetileStats;
    uint64_t _ps4CopyChains, _ps4CopyChainBytes;
    BOOL _ps4ComputePair;
    id<MTL4ComputeCommandEncoder> _ps4ComputeEncoder;
    id<MTL4CommandBuffer> _ps4ComputeCommands;
    NSMutableArray *_ps4ComputeRefs;
    G3ComputePairSpan _ps4ComputeSpan;
    uint64_t _ps4ComputeFirst, _ps4ComputePairs, _ps4ComputeRejected;
#ifdef G3_IOS_FIRST_BATTLE
    BOOL _testOpeningD2;
#endif
    unsigned _copyOutputs, _copyTimed, _copyIndependent;
    double _copyAhead, _copyRun, _copyLate;
    G3TwoSampleSet _twoSampleSurfaces;
    id<MTLTexture> _pendingDepth;
    uintptr_t _pendingDepthAddress;
    G3Clear _clear;
    G3MetalReplay *_replay;
    G3MetalPipelines *_pipelineCache;
    G3Uniforms _uniform;
    unsigned _profileJobs;
    uint64_t _transferPixels, _transferSetupNS, _transferWriteNS;
    unsigned _pinnedTransfers;
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    BOOL _testUniformSnapshots;
    unsigned _testReadbackOutputs, _testReadbackCount[3];
    uint64_t _testReadbackNs[3];
#endif
    nvn_hmap _depthStates;
#if TARGET_OS_OSX
    dispatch_queue_t _gameFeedback;
#endif
    id<MTL4CommandQueue> _queue;
    id<MTLTexture> _texture;
    id<MTLRenderPipelineState> _pipeline;
    id<MTLLibrary> _guest, _supplement;
    NSDictionary *_auxLayouts;
    NSSet<NSString *> *_supplementNames;
    NSDictionary<NSString *,NSString *> *_variants;
    id<MTLComputePipelineState> _gamma, _ambient, _volume, _transfer, _unbound, _ps4DetilePipe;
    NSDictionary<NSString *,NSData *> *_recipes, *_catalog, *_fetches;
    NSData *_checkedPairs;
    id<MTL4Compiler> _compiler;
#if G3_PLAY_ASPECT
    id<MTL4FXSpatialScaler> _spatialScaler;
    id<MTLLibrary> _temporalLibrary;
    id<MTL4FXTemporalScaler> _temporalScaler;
    G3TemporalOutput *_temporal;
    _Atomic(uint64_t) _outputPixels;
    // PM4 thread only. Latch the viewport offset once for the entire scene.
    uint64_t _sceneFrame;
    BOOL _temporalActive,_temporalReversed;
    float _jitterX,_jitterY;
    id<MTLTexture> _temporalZ;
    id<MTLLibrary> _flowLibrary;
    G3FrameGeneration *_fg;
    __weak MTKView *_fgView;
    BOOL _fgRetiring;
    G3FGCadence _fgCadence;
    uint64_t _fgPicture;
    _Atomic uint64_t _generatedPresented;
#endif
    G3LiveCache *_liveShaders;
    _Atomic(unsigned) _translatedVS, _translatedPS;
    G3LiveLibrarySlot _liveLibraries[G3LiveCacheLimit];
    G3ComputeCache *_computeShaders;
    G3LiveLibrarySlot _computeLibraries[G3LiveCacheLimit];
    NSMutableDictionary<NSNumber *,id<MTLTexture>> *_computeSyncedVolumes;
    G3PsoResident _drawPipelines, _postPipelines;
    MTLLogicalToPhysicalColorAttachmentMap *_fillMap;
    G3DrawPsoLiveIndex *_drawLiveKeys;
    nvn_hmap _programs;
    struct G3LayoutPlan *_layoutPlans;
    G3MaterialGroups *_materialGroups;
#if G3_PLAY_ASPECT
    G3TextureCapture *_textureCapture;
    BOOL _traceRejectedColor;
#endif
    NSMutableData *_materialScratch, *_transferScratch;
    G3TransferMap _transferMaps[2];
    G3TransferPlane _transferPlane;
    unsigned _planeTransfers, _planeMatches;
    id<MTLBuffer> _transferBuffers[2];
    nvn_hmap _materialKeys, _samplerStates;
    G3SurfaceMap _surfaceMap;
#if G3_PLAY_ASPECT
    _Atomic(G3SceneRequest) _requestedScene;
    _Atomic(uint64_t) _publishedScene;
    _Atomic(uint64_t) _slotScene[16];
    id<MTLTexture> _scanoutTargets[16];
    G3PlayExtent _guestSize, _scene, _picture;
    G3AdaptiveScene _adaptiveScene;
    id<MTLLibrary> _resizeLibrary;
    NSMutableDictionary<NSNumber *,id<MTLRenderPipelineState>> *_resizePipelines;
    id<MTLDepthStencilState> _resizeDepth;
#endif
    G3TextureUsageMode _textureUsageMode;
    BOOL _textureApple5, _textureUsageTrace;
    uint64_t _textureAllocated, _textureMinimal, _textureReused, _textureUpgrades,
             _textureUpgradeBytes, _textureUpgradeAliases, _textureUpgradeRejected;
    NSUInteger _texturePeakAllocated;
    NSMapTable<NSNumber *,id<MTLTexture>> *_resolvedSources;
    NSMutableDictionary<NSNumber *,NSNumber *> *_resolvedEpochs;
    NSMutableDictionary<NSNumber *,id<MTLTexture>> *_resolved;
    id<MTLTexture> _video;
    G3PresentRing *_displayRing;
#if G3_PLAY_ASPECT
    G3Picture _direct[3]; // scene-sized copies, one per ring slot
    enum { G3MotionRing=6 };
    float _motionConstants[36], _motionNear, _motionFar;
    uint64_t _motionFrame;
    unsigned _motionNext;
    BOOL _motionLogged;
    id<MTLTexture> _motionVelocity, _motionDepth, _motionHalf, _motionOut[G3MotionRing], _depthOut[G3MotionRing];
    id<MTLBuffer> _motionBuffer[G3MotionRing];
    id<MTLComputePipelineState> _gameMotionDepth, _gameMotionColor, _motionPin;
    NSArray<id<MTLComputePipelineState>> *_middle; // our own halfway picture
#endif
    id<MTLTexture> _images[2];
    id<MTLSamplerState> _sampler, _pointSampler;
    id<MTLComputePipelineState> _resolve, _resolveDepthOnly;
    id<MTLComputePipelineState> _exposureTail;
    id<MTLDepthStencilState> _writeDepth, _writeDepthOnly;
    id<MTLTexture> _depthPlane, _maskPlane;
    G3DepthResolve _depthResolve;
    uint64_t _depthPasses, _depthHits, _depthBytesAvoided, _tightScissors;
    NSMutableDictionary<NSNumber *, NSNumber *> *_stencilAddresses;
    NSData *_imageBytes[2];
    uint32_t _imagePitch[2];
    BOOL _verifiedClear[16], _verifiedImage, _renderReadbackProbe;
    unsigned _renderImageProbeAttempts;
    id<MTLTexture> _targets[16];
    _Atomic(unsigned) _texturedSlots, _renderedSlots, _initializedVideoColor;
#if G3_AIR_WIDE_FIRST_RECT || G3_AIR_WIDE_1680_FIRST_DRAW || G3_AIR_NATIVE_43_FIRST_DRAW
    BOOL _airWideStrictLoad, _airWideSawStockPass;
#endif
    BOOL _commonColorLoad,_particlePass,_particleDepth,_shadowPass,_meshColor;
    MTLStorageMode _gpuTextureStorage;
#ifdef GOW3_IOS_PLAY
    _Atomic(uint64_t) _renderedFrames, _videoOutSize;
#endif
#if TARGET_OS_IOS
#if defined(GOW3_IOS_PLAY)
    G3DisplayFPS _hudDisplayFPS;
    G3HUDHistoryWindow _hudOriginals;
    G3HUDGPUCounters _hudPrevious;
    uint64_t _hudFlows, _hudFlowNS;
    unsigned _hudHz;
    _Atomic(bool) _hudPerformance;
    _Atomic(bool) _hudPresentEnabled;
    os_unfair_lock _hudDisplayLock;
    // Allocate only when G3_METAL_STATS is enabled.
    _Atomic(G3ScreenPacing *) _pacing;
    dispatch_source_t _pacingTimer;
#endif
    uint64_t _drawableRetryGeneration, _drawableWarningGeneration;
    unsigned _drawableRetries;
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    G3MetalDisplay30 *_host30;
    G3Link30Phase _host30Phase;
    unsigned _host30InFlight;
#endif
#endif
    // Presentation callbacks may arrive on different threads.
    uint64_t _shownTotal, _notShownTotal, _shownWindow, _presentCallbacks;
    CFTimeInterval _firstShown, _lastShown;
}

- (void)reportLiveShaders:(G3MetalPipelines *)cache {
    if (!cache) return;
    const G3LiveLibraryCounts built=cache.liveLibraryCounts;
    g3RenderLog("shader-live-session translatedVS=%u translatedPS=%u libraryWarm=%u libraryDemand=%u knownSource=%u",
                atomic_load(&_translatedVS),atomic_load(&_translatedPS),built.warm,built.demand,built.knownSource);
    const G3PsoCompileCounts pso=cache.compileCounts;
    g3RenderLog("pso-compile-session prep=%u warm=%u demand=%u unkeyed=%u predicted=%u demandLive=%u",
                pso.prep,pso.warm,pso.demand,pso.unkeyed,pso.predicted,pso.demandLive);
}
#if TARGET_OS_IOS
- (void)flushPipelineArchive {
    G3MetalPipelines *cache=self.pipelineCacheForFlush;
    [self reportLiveShaders:cache];
    [cache flushArchive];
}
#elif TARGET_OS_OSX
- (void)waitForTestPipelineArchive {
    [_pipelineCache waitUntilIdle];
    [self reportLiveShaders:_pipelineCache];
}
#endif

- (void)dealloc {
#if G3_PLAY_ASPECT
    G3FrameGeneration *session=_fg;
    if (session) {
        if (NSThread.isMainThread) [session stop];
        else dispatch_async(dispatch_get_main_queue(),^{ [session stop]; });
    }
#endif
#if TARGET_OS_OSX
    if (_refreshQueue>=0) close(_refreshQueue);
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    G3MetalDisplay30 *driver=_host30;
    if (driver) {
        if (NSThread.isMainThread) [driver invalidate];
        else dispatch_async(dispatch_get_main_queue(),^{ [driver invalidate]; });
    }
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    if (_pacingTimer) dispatch_source_cancel(_pacingTimer);
    free(atomic_load_explicit(&_pacing,memory_order_relaxed));
#endif
    [_pipelineCache cancelSpeculation];
#ifdef GOW3_IOS_PLAY
    g3LiveDestroy(_liveShaders);
    g3ComputeDestroy(_computeShaders);
#endif
    g3SurfaceMapDestroy(&_surfaceMap);
    g3TwoSampleReset(&_twoSampleSurfaces);
    if (_materialGroups) {
        for (unsigned i=0;i<G3GroupCount;i++) _materialGroups->slots[i]=(G3MaterialGroup){0};
        free(_materialGroups);
    }
    nvn_hm_clear(&_materialKeys,g3DropPipeline);
    free(_materialKeys.keys);
    free(_materialKeys.vals);
    nvn_hm_clear(&_samplerStates,g3DropPipeline);
    free(_samplerStates.keys);
    free(_samplerStates.vals);
    g3PsoResidentDestroy(&_postPipelines,g3DropPipeline);
    nvn_hm_clear(&_programs,free);
    free(_programs.keys);
    free(_programs.vals);
    free(_layoutPlans);
    nvn_hm_clear(&_depthStates,g3DropPipeline);
    free(_depthStates.keys);
    free(_depthStates.vals);
    g3PsoResidentDestroy(&_drawPipelines,g3DropPipeline);
}

#if defined(GOW3_IOS_PLAY) && !TARGET_OS_OSX
- (void)resetHUDMetricsLocked {
    _hudOriginals.count=0;
    _hudPrevious=(G3HUDGPUCounters){0};
}
- (void)setFPSHUDVisible:(BOOL)visible performance:(BOOL)performance refreshHz:(unsigned)hz {
    BOOL track=visible;
    os_unfair_lock_lock(&_hudDisplayLock);
    if (_hudDisplayFPS.enabled!=track || _hudHz!=hz) g3DisplayFPSReset(&_hudDisplayFPS,track);
    if (_hudPerformance!=performance || _hudHz!=hz) [self resetHUDMetricsLocked];
    _hudHz=hz;
    if (_hudPerformance!=performance) [_replay setHUDTiming:performance];
    _hudPerformance=performance;
    atomic_store_explicit(&_hudPresentEnabled,track,memory_order_relaxed);
    os_unfair_lock_unlock(&_hudDisplayLock);
}
- (G3DisplayTicket)issueHUDPresentTicket {
    os_unfair_lock_lock(&_hudDisplayLock);
    G3DisplayTicket ticket=g3DisplayFPSIssue(&_hudDisplayFPS);
    os_unfair_lock_unlock(&_hudDisplayLock);
    return ticket;
}
- (void)recordHUDFlow:(id<MTL4CommitFeedback>)feedback {
    if (!atomic_load_explicit(&_hudPerformance,memory_order_relaxed)) return;
    double start=feedback.GPUStartTime,end=feedback.GPUEndTime;
    if (!(start>0 && end>start && isfinite(end))) return;
    os_unfair_lock_lock(&_hudDisplayLock);
    if (_hudPerformance) {
        ++_hudFlows;
        _hudFlowNS+=(uint64_t)((end-start)*1e9);
    }
    os_unfair_lock_unlock(&_hudDisplayLock);
}
- (void)recordHUDPresent:(double)time ticket:(G3DisplayTicket)ticket drawableSize:(uint64_t)size generated:(BOOL)generated {
    if(time<=0 || !isfinite(time)) return;
    os_unfair_lock_lock(&_hudDisplayLock);
    if (g3DisplayFPSRecordDrawable(&_hudDisplayFPS,ticket,time,size,generated) && _hudPerformance && !generated)
        g3HUDOriginal(&_hudOriginals,time,gow3_ios_hud_target());
    os_unfair_lock_unlock(&_hudDisplayLock);
}
static BOOL g3PacingWindow(G3ScreenPacing *p,uint64_t scene) {
    const uint64_t previous=p->samples.scene;
    if (!g3PaceScene(&p->samples,scene)) return NO;
    if (scene!=previous) p->latestCopy=0;
    if (scene!=previous || !p->windowStart) p->windowStart=g3NxNow();
    return YES;
}
- (void)pacingEvent:(G3PaceEvent)event scene:(uint64_t)scene {
    G3ScreenPacing *p=atomic_load_explicit(&_pacing,memory_order_acquire);
    os_unfair_lock_lock(&p->guard);
    if (g3PacingWindow(p,scene)) g3PaceObserveEvent(&p->samples,event,scene);
    os_unfair_lock_unlock(&p->guard);
}
- (void)pacingResetSlots:(unsigned)first count:(unsigned)count {
    G3ScreenPacing *p=atomic_load_explicit(&_pacing,memory_order_acquire);
    for (unsigned i=first;i<first+count;++i)
        atomic_store_explicit(&p->slotWriter[i],0,memory_order_release);
}
- (BOOL)pacingCopy:(uint64_t)picture scene:(uint64_t)scene source:(uint64_t)source
            summary:(G3PaceWindowStats *)summary span:(double *)span {
    G3ScreenPacing *p=atomic_load_explicit(&_pacing,memory_order_acquire);
    os_unfair_lock_lock(&p->guard);
    BOOL report=NO;
    if (g3PacingWindow(p,scene)) {
        p->latestCopy=picture;
        report=g3PaceCopy(&p->samples,scene,picture,source,summary);
        if (report) {
            *span=(g3NxNow()-p->windowStart)/1e6;
            p->windowStart=0;
        }
    }
    os_unfair_lock_unlock(&p->guard);
    return report;
}
static void g3PacingReport(uint64_t scene,uint64_t picture,G3PaceWindowStats w,double span,const char *reason,
                           uint64_t lastRender,unsigned samples) {
    const double rate=w.confirmed>1 && w.last>w.first ? (w.confirmed-1)/(w.last-w.first) : -1;
    g3_mobile_log("present-pacing scene=%llu picture=%llu window_ms=%.1f window=%s copied=%llu attributed_copies=%llu new_copied_sources=%llu "
                  "cap_deferrals=%llu opportunities=%llu nil_drawable=%llu submitted=%llu callbacks=%llu presented=%llu "
                  "rate=%.1f invalid_time=%llu duplicate_time=%llu new_picture=%llu repeat_picture=%llu unknown_picture=%llu "
                  "new_source=%llu repeat_source=%llu unknown_source=%llu generated_shown=%llu",
                  scene,picture,span,reason,w.copies,w.attributedCopies,w.generated,w.cap,w.offered,w.unavailable,w.submits,w.callbacks,
                  w.confirmed,rate,w.zeroTime,w.duplicateTime,w.newPicture,w.repeatPicture,w.unknownPicture,
                  w.newSource,w.repeatSource,w.unknownSource,w.interpolated);
    const G3PaceIntervals d=g3PaceActualIntervals(&w);
    g3_mobile_log("present-actual-intervals scene=%llu picture=%llu timestamps=%u overflow=%d valid=%d p95_ms=%.2f max_ms=%.2f "
                  "intervals=%u p99_ms=%.2f low1_fps=%.2f low1_count=%u last_render=%ux%u host_samples=%u",
                  scene,picture,w.actualCount,w.actualOverflow,d.count!=0,d.p95Ms,d.maxMs,
                  d.count,d.p99Ms,d.lowFPS,d.lowCount,
                  (unsigned)(lastRender>>32),(unsigned)lastRender,samples);

}
- (void)pacingPresented:(double)shown picture:(uint64_t)picture scene:(uint64_t)scene {
    G3ScreenPacing *p=atomic_load_explicit(&_pacing,memory_order_acquire);
    os_unfair_lock_lock(&p->guard);
    if (g3PacingWindow(p,scene)) g3PacePresented(&p->samples,scene,picture,shown);
    os_unfair_lock_unlock(&p->guard);
}
- (void)pacingMenuWindow {
    const G3MobileState state=g3_mobile_state();
    if (!state.active) return;
    G3ScreenPacing *p=atomic_load_explicit(&_pacing,memory_order_acquire);
    const uint64_t now=g3NxNow();
    G3PaceWindowStats summary;
    uint64_t picture=0, elapsed=0;
    os_unfair_lock_lock(&p->guard);
    // Timer only drains observations from the active generation. A menu can
    // present the same ring picture repeatedly; no new copy is required.
    if (g3PaceTimedTake(&p->samples,state.generation,p->windowStart,now,&summary)) {
        picture=p->latestCopy;
        elapsed=now-p->windowStart;
        p->windowStart=0;
    }
    os_unfair_lock_unlock(&p->guard);
    if (elapsed) g3PacingReport(state.generation,picture,summary,elapsed/1e6,"time",
                                atomic_load(&_videoOutSize),_singleSample ? 1 : 2);
}
- (void)startPacingObservation {
    G3ScreenPacing *p=calloc(1,sizeof(*p));
    if (!p) { g3_mobile_log("present-pacing disabled reason=allocation"); return; }
    p->guard=(os_unfair_lock)OS_UNFAIR_LOCK_INIT;
    atomic_init(&p->writeSerial,0);
    for (unsigned i=0;i<16;++i) atomic_init(&p->slotWriter[i],0);
    atomic_store_explicit(&_pacing,p,memory_order_release);
    _pacingTimer=dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER,0,0,
                                        dispatch_get_global_queue(QOS_CLASS_UTILITY,0));
    if (!_pacingTimer) return;
    __weak G3Screen *weakSelf=self;
    dispatch_source_set_event_handler(_pacingTimer,^{ [weakSelf pacingMenuWindow]; });
    dispatch_source_set_timer(_pacingTimer,dispatch_time(DISPATCH_TIME_NOW,NSEC_PER_SEC),NSEC_PER_SEC,NSEC_PER_SEC/10);
    dispatch_activate(_pacingTimer);
}
- (G3HUDFrame)HUDFrame {
    double now=CACurrentMediaTime();
    os_unfair_lock_lock(&_hudDisplayLock);
    BOOL showDisplay=_hudDisplayFPS.enabled;
    double original=-1,slow=-1;
    double display=g3DisplayFPSRate(&_hudDisplayFPS,now,&original);
    uint64_t draws=atomic_load_explicit(&_renderedFrames,memory_order_acquire);
    G3HUDGPU gpu={-1,-1,-1};
    if (_hudPerformance) {
        slow=g3HUDSlowPercent(&_hudOriginals,now,_hudHz);
        G3HUDGPUCounters counters={.time=now,.draws=draws,.flows=_hudFlows,.flowNS=_hudFlowNS};
        counters.replayNS=[_replay sceneGPUTimeWithInvalidCount:&counters.invalid];
        gpu=g3HUDGPURead(&_hudPrevious,counters);
    }
    uint64_t drawable=_hudDisplayFPS.drawableSize;
    os_unfair_lock_unlock(&_hudDisplayLock);
    return (G3HUDFrame){.count=draws,.originalFPS=original,.slowPercent=slow,.gpu=gpu,
                        .size=atomic_load_explicit(&_videoOutSize,memory_order_relaxed),
#if G3_PLAY_ASPECT
                        .frameGen=self.frameGeneration,
#endif
                        .displayPrimary=showDisplay,.displayFPS=display,.drawableSize=drawable};
}
#endif

- (int)resizeOutput:(uint32_t)width height:(uint32_t)height {
    if (!width && !height) {
#if G3_TRACK_GUEST_EOP
        if (_eopSnapshots) for (unsigned i=0;i<16;++i) g3BindObservedSlot(i);
#endif
#ifdef GOW3_IOS_PLAY
#if TARGET_OS_OSX
        extern void g3_host_video_closed(void);
        g3_host_video_closed();
#else
        atomic_store_explicit(&_videoOutSize,0,memory_order_relaxed);
#endif
#endif
        _video = nil;
        atomic_store(&_initializedVideoColor,0);
        [_displayRing resize:nil device:_device];
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
        if (atomic_load_explicit(&_pacing,memory_order_acquire) && _displayRing) [self pacingResetSlots:0 count:16];
#endif
        for (unsigned i=0; i<16; i++) {
            _targets[i] = nil;
#if G3_PLAY_ASPECT
            _scanoutTargets[i]=nil;
#endif
        }
        return YES;
    }
    if (!_queue || !_pipeline) return NO;
#if G3_PLAY_ASPECT
    _guestSize=(G3PlayExtent){width,height};
    const G3SceneRequest request=atomic_load(&_requestedScene);
    // The boot loader published the registered size. A viewport request
    // received during startup still needs to reach the first frame boundary.
    _picture=_guestSize;
    _scene=initialScene(request);
    if (!_scene.width) _scene=_guestSize;
    atomic_store(&_publishedScene,g3PackScene(_scene));
#endif
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                  width:width height:height mipmapped:NO];
    desc.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    desc.storageMode = _gpuTextureStorage;
    if (_displayRing) {
        NSError *error=nil;
        if ([_displayRing resize:desc device:_device error:&error]) return G3_VIDEO_RESIZED;
        return error.code==G3RingAllocator ? G3_VIDEO_RING_ALLOCATOR_FAILED : G3_VIDEO_RING_TEXTURE_FAILED;
    }
    _video = [_device newTextureWithDescriptor:desc];
    _video.label = @"GOW3 VideoOut";
    return _video != nil;
}

static int resizeOutput(void *context, uint32_t width, uint32_t height) {
    return [(__bridge G3Screen *)context resizeOutput:width height:height];
}

- (id<MTLTexture>)scanout:(unsigned)slot {
#if G3_PLAY_ASPECT
    return _scanoutTargets[slot];
#else
    return _targets[slot];
#endif
}

static int registerTargets(void *context, unsigned first, unsigned count, const G3BufferAttribute *a) {
    G3Screen *screen = (__bridge G3Screen *)context;
    MTLPixelFormat format;
    switch (a->format) {
        case 0x80000000: format = MTLPixelFormatBGRA8Unorm_sRGB; break;
        case 0x80002200: format = MTLPixelFormatRGBA8Unorm_sRGB; break;
        case 0x88060000: format = MTLPixelFormatRGB10A2Unorm; break;
        case 0xc1060000: format = MTLPixelFormatRGBA16Float; break;
        default: return 0;
    }
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                                                  width:a->width height:a->height mipmapped:NO];
    desc.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    desc.storageMode = screen->_gpuTextureStorage;
    desc.usage |= MTLTextureUsagePixelFormatView;
    id<MTLTexture> pending[16] = {};
#if G3_PLAY_ASPECT
    id<MTLTexture> scanout[16]={};
    MTLTextureDescriptor *physical=[desc copy];
    if (!screen->_scene.width || !screen->_scene.height) return 0;
    physical.width=screen->_scene.width;
    physical.height=screen->_scene.height;
#endif
    for (unsigned i=0; i<count; i++) {
        pending[i] = [screen.device newTextureWithDescriptor:desc];
        if (!pending[i]) return 0;
#if G3_PLAY_ASPECT
        scanout[i]=pending[i];
        if (screen->_displayRing && ![G3ScanoutWrites track:scanout[i]]) return 0;
        if (physical.width!=a->width || physical.height!=a->height) {
            pending[i]=[screen.device newTextureWithDescriptor:physical];
            if (!pending[i]) return 0;
            g3TagScene(pending[i],(G3PlayExtent){a->width,a->height});
        }
#endif
        pending[i].label = [NSString stringWithFormat:@"GOW3 frame buffer %u",first+i];
    }
#if G3_TRACK_GUEST_EOP
    if (g3EopTraceEnabled) for (unsigned i=0;i<count;i++) g3BindObservedSlot(first+i);
#endif
    unsigned replaced=((1u<<count)-1u)<<first;
    atomic_fetch_and(&screen->_renderedSlots,~replaced);
    atomic_fetch_and(&screen->_texturedSlots,~replaced);
    atomic_fetch_and(&screen->_initializedVideoColor,~replaced);
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    if (screen->_pacing && screen->_displayRing) [screen pacingResetSlots:first count:count];
#endif
    for (unsigned i=0; i<count; i++) {
#if G3_PLAY_ASPECT
        screen->_scanoutTargets[first+i]=scanout[i];
#endif
        screen->_targets[first+i]=pending[i];
    }
    return 1;
}

// The bootstrap rectangle is generated entirely from vertex_id. Its fragment
// constant has an SSBO size binding and a uniform alias after SPIRV-Cross.
// Reject pipelines that need additional inputs before assigning GPU addresses.
static BOOL matches(NSArray<id<MTLBinding>> *bindings, BOOL fragment, unsigned textures, BOOL vertexConstants, BOOL fullscreen, BOOL directDepth) {
    unsigned mask = 0, texture = 0, sampler = 0;
    for (id<MTLBinding> binding in bindings) {
        if (!binding.isUsed) continue;
        if (fragment && binding.index < textures) {
            if (binding.type == MTLBindingTypeTexture && binding.access == MTLBindingAccessReadOnly) { texture |= 1u << binding.index; continue; }
            if (binding.type == MTLBindingTypeSampler) { sampler |= 1u << binding.index; continue; }
        }
        if (binding.type != MTLBindingTypeBuffer || binding.index > 25 ||
            binding.access != MTLBindingAccessReadOnly) return NO;
        NSUInteger capacity = binding.index == 0 ? sizeof(G3GuestAux) : binding.index == 2 ? 512 : 256;
        if (((id<MTLBufferBinding>)binding).bufferDataSize > capacity) return NO;
        mask |= 1u << binding.index;
    }
    if (directDepth && fragment) {
        if (textures==2) return mask==5 && texture==3 && sampler==3;
        return textures==1 && mask==4 && texture==1 && !sampler;
    }
    if (fullscreen && fragment && (mask == 0 || mask == 1)) return texture == 1 && sampler == 1;
    if (vertexConstants) return (mask & ~10u) == ((1u << 25) | 5u);
    if (!fragment) return textures ? (mask == 0 || mask == 8) : (mask == 1);
    return (mask & ~(1u << 1)) == ((1u << 25) | 5u) && texture == ((1u << textures)-1) && (sampler == texture || !sampler);
}

- (id<MTLRenderPipelineState>)pipeline:(const G3Draw *)draw format:(MTLPixelFormat)format directDepth:(BOOL)direct
    mapped:(BOOL)mapped error:(NSError **)error {
    unsigned textured = draw->vertex_count ? 1 : draw->post_inputs ?: (draw->input_stencil ? 2 : (draw->input_z || draw->texture || draw->second));
    unsigned samples=hostSamples(draw->color_samples,_singleSample);
    G3PostKey post={draw->vs,draw->ps,(uint32_t)format,textured,samples,!!draw->second,
                    draw->vertex_count,draw->post_blend,!!draw->vertex_bytes,!!draw->texture,direct,mapped};
    id<MTLRenderPipelineState> cached=(__bridge id)g3PsoResidentGet(&_postPipelines,&post);
    if (cached) return cached;
    NSString *vs = [NSString stringWithFormat:@"g3_%016llx_0",draw->vs];
    NSString *ps = [NSString stringWithFormat:@"g3_%016llx_0",draw->ps];
    NSString *key = [NSString stringWithFormat:@"%@/%@/%lu/%u/%u/%u/%u/%u/%u/%u",vs,ps,(unsigned long)format,textured,
                     samples,!!draw->second,draw->vertex_count,draw->post_blend,
                     !!draw->vertex_bytes,!!draw->texture];
    MTL4RenderPipelineDescriptor *desc = [MTL4RenderPipelineDescriptor new];
    if (!g3SceneCompatible(g3AuxLayout(_auxLayouts,[_supplementNames containsObject:vs],@"vertex",vs)) ||
        !g3SceneCompatible(g3AuxLayout(_auxLayouts,[_supplementNames containsObject:ps],@"fragment",ps))) {
        NSLog(@"Incompatible post AUX layout %@",key);
        return nil;
    }
    desc.vertexFunctionDescriptor = function([_supplementNames containsObject:vs] ? _supplement : _guest,vs);
#if G3_PLAY_ASPECT
    if (direct) {
        NSString *name=draw->input_stencil ? @"g3_motion_from_depth" : @"g3_linear_from_depth";
        desc.fragmentFunctionDescriptor=function(_temporalLibrary,name);
    } else
#endif
        desc.fragmentFunctionDescriptor = function([_supplementNames containsObject:ps] ? _supplement : _guest,ps);
    if (mapped) desc.colorAttachmentMappingState=MTL4LogicalToPhysicalColorAttachmentMappingStateInherited;
    desc.colorAttachments[0].pixelFormat = format;
    desc.rasterSampleCount = samples;
    desc.inputPrimitiveTopology = MTLPrimitiveTopologyClassTriangle;
    if (textured || draw->vertex_bytes) {
        MTLVertexDescriptor *vertices = [MTLVertexDescriptor new];
        vertices.attributes[0].format = MTLVertexFormatFloat2;
        vertices.attributes[0].bufferIndex = 3;
        vertices.layouts[3].stride = 2*sizeof(float);
        if (draw->second || draw->vertex_count) {
            if (draw->second) desc.colorAttachments[1].pixelFormat = format;
            vertices.attributes[0].format = MTLVertexFormatFloat3;
            vertices.attributes[1].format = MTLVertexFormatFloat2;
            vertices.attributes[1].offset = 3*sizeof(float);
            vertices.attributes[1].bufferIndex = 3;
            vertices.layouts[3].stride = 5*sizeof(float);
        }
        desc.vertexDescriptor = vertices;
    }
    if (draw->texture || draw->post_blend) {
        desc.colorAttachments[0].blendingState = MTL4BlendStateEnabled;
        desc.colorAttachments[0].sourceRGBBlendFactor = MTLBlendFactorSourceAlpha;
        desc.colorAttachments[0].destinationRGBBlendFactor = MTLBlendFactorOneMinusSourceAlpha;
        desc.colorAttachments[0].sourceAlphaBlendFactor = MTLBlendFactorSourceAlpha;
        desc.colorAttachments[0].destinationAlphaBlendFactor = MTLBlendFactorOneMinusSourceAlpha;
        if (draw->post_blend) {
            desc.colorAttachments[0].sourceAlphaBlendFactor = MTLBlendFactorOne;
            desc.colorAttachments[0].destinationAlphaBlendFactor = MTLBlendFactorZero;
            desc.colorAttachments[0].alphaBlendOperation = MTLBlendOperationMin;
        }
    }
    MTL4PipelineOptions *options = [MTL4PipelineOptions new];
    options.shaderReflection = MTL4ShaderReflectionBindingInfo;
    desc.options = options;
#if G3_NX_AGGREGATES
    uint64_t lookupStart=g3NxNow();
#endif
    // Embedded host functions are outside the guest shader package and
    // its persistent PSO manifest. Cache these only on this screen.
    id<MTLRenderPipelineState> pipeline = direct ? [_pipelineCache compileDirectRenderDescriptor:desc error:error]
                                                  : [_pipelineCache pipelineForKey:key descriptor:desc error:error];
#if G3_NX_AGGREGATES
    g3NxAdd(NxSubmitPsoNs,g3NxNow()-lookupStart);
#endif
    if (!pipeline) return nil;
    // The dual-output program reads a texel with no sampler. A shared
    // argument table may still contain the previous pass's sampler ID.
    if (draw->second) for (id<MTLBinding> binding in pipeline.reflection.fragmentBindings)
        if (binding.isUsed && binding.type==MTLBindingTypeSampler) return nil;
    if (!matches(pipeline.reflection.vertexBindings,NO,textured,draw->second || draw->vertex_bytes,NO,NO) ||
        !matches(pipeline.reflection.fragmentBindings,YES,textured,NO,draw->vertex_count!=0,direct)) {
        NSLog(@"Incompatible Metal 4 bindings for %@",key);
        return nil;
    }
    void *owner=(__bridge_retained void *)pipeline;
    if (!g3PsoResidentPut(&_postPipelines,&post,owner,g3DropPipeline,NULL,NULL)) g3DropPipeline(owner);
    return pipeline;
}

- (BOOL)submit:(id<MTL4CommandBuffer>)commands retaining:(NSArray *)inFlight error:(NSError **)error {
    return [self submit:commands retaining:inFlight queue:_queue error:error];
}

- (BOOL)submit:(id<MTL4CommandBuffer>)commands retaining:(NSArray *)inFlight
         queue:(id<MTL4CommandQueue>)queue error:(NSError **)error {
    const id<MTL4CommandBuffer> batch[] = {commands};
    dispatch_semaphore_t ready = dispatch_semaphore_create(0);
    __block NSError *failed = nil;
    const BOOL profile=_traceFetch;
    __block double start=0,end=0;
    MTL4CommitOptions *options = [MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        (void)inFlight;
        failed = feedback.error;
        if (profile) { start=feedback.GPUStartTime; end=feedback.GPUEndTime; }
#if TARGET_OS_IOS
        if (failed) g3_mobile_log("metal-scanout-feedback-error code=%ld",(long)failed.code);
#endif
        dispatch_semaphore_signal(ready);
    }];
    double before=profile ? CACurrentMediaTime() : 0;
    if (!g3CommitMetal4(queue,batch,1,options,YES,NULL,nil,nil)) return NO;
#if TARGET_OS_IOS
    uint64_t deadline=g3_mobile_active_ns()+10*NSEC_PER_SEC;
    while (dispatch_semaphore_wait(ready,dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC))) {
        g3_mobile_wait_active();
        if (g3_mobile_active_ns()>=deadline) {
            if (!dispatch_semaphore_wait(ready,DISPATCH_TIME_NOW)) break;
            g3_mobile_log("metal-scanout-active-timeout");
            if (error) *error=[NSError errorWithDomain:@"GOW3.Metal4" code:2
                                userInfo:@{NSLocalizedDescriptionKey:@"Metal 4 VideoOut timed out while active"}];
            return NO;
        }
    }
#else
    if (dispatch_semaphore_wait(ready,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC))) return NO;
#endif
    if (failed) { *error = failed; return NO; }
    if (profile) {
        // The serial VideoOut producer waits for GPU completion before the
        // CPU reads pixels. This interval can overlap replay of another job.
        double after=CACurrentMediaTime();
        if (start>=before && end>=start && after>=end) {
            ++_copyTimed;
            _copyAhead+=start-before;
            _copyRun+=end-start;
            _copyLate+=after-end;
        }
        if (queue!=_queue) ++_copyIndependent;
        if (!(++_copyOutputs%60)) {
            if (_copyTimed) g3RenderLog("Metal 4 scanout at %u: %u samples, %.3f ms queued, %.3f ms GPU, %.3f ms wakeup, %u independent",
                 _copyOutputs,_copyTimed,_copyAhead*1000/_copyTimed,_copyRun*1000/_copyTimed,_copyLate*1000/_copyTimed,_copyIndependent);
            _copyTimed=_copyIndependent=0;
            _copyAhead=_copyRun=_copyLate=0;
        }
    }
    return YES;
}

// Completion consumes visibility slots before publishing its sequence.
- (BOOL)drain:(NSError **)error { return [self drainFor:G3Readback error:error]; }

- (BOOL)readTexture:(id<MTLTexture>)texture region:(MTLRegion)region
              bytes:(void *)destination row:(NSUInteger)row {
    NSUInteger size=g3ReadbackTexelSize(texture.pixelFormat),w=region.size.width,h=region.size.height;
    if (!destination || !size || !w || !h || texture.sampleCount!=1 || texture.textureType!=MTLTextureType2D ||
        region.size.depth!=1 || region.origin.z || region.origin.x>texture.width || region.origin.y>texture.height ||
        w>texture.width-region.origin.x || h>texture.height-region.origin.y || w>NSUIntegerMax/size ||
        row<w*size || row>NSUIntegerMax/h) return NO;
    if (texture.storageMode==MTLStorageModeShared) {
        [texture getBytes:destination bytesPerRow:row fromRegion:region mipmapLevel:0];
        return YES;
    }
    // Metal buffer copies need aligned rows; do not reinterpret depth/stencil
    // textures here. Resolve writes separate R32Float/R8 planes beforehand.
    NSUInteger tight=w*size;
    if (tight>NSUIntegerMax-255) return NO;
    NSUInteger padded=(tight+255)&~(NSUInteger)255;
    if (padded>NSUIntegerMax/h || padded*h>_device.maxBufferLength) return NO;
    NSError *error=nil;
    id<MTLBuffer> stage=[_device newBufferWithLength:padded*h options:MTLResourceStorageModeShared];
    id<MTLResidencySet> set=[_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTL4CommandBuffer> cmd=[_device newCommandBuffer];
    id<MTL4CommandAllocator> allocator=[_device newCommandAllocator];
    if (!stage.contents || !set || !cmd || !allocator) return NO;
    [set addAllocation:texture.parentTexture ?: texture]; [set addAllocation:stage]; [set commit];
    [cmd beginCommandBufferWithAllocator:allocator]; [cmd useResidencySet:set];
    id<MTL4ComputeCommandEncoder> copy=[cmd computeCommandEncoder];
    if (!copy) { [cmd endCommandBuffer]; return NO; }
    orderedCompute(copy);
    [copy copyFromTexture:texture sourceSlice:0 sourceLevel:0 sourceOrigin:region.origin sourceSize:region.size
                 toBuffer:stage destinationOffset:0 destinationBytesPerRow:padded destinationBytesPerImage:padded*h];
    [copy endEncoding]; [cmd endCommandBuffer];
    if (![self submit:cmd retaining:@[texture,stage,set,cmd,allocator] error:&error]) return NO;
    for (NSUInteger y=0;y<h;y++) memcpy((uint8_t *)destination+y*row,(const uint8_t *)stage.contents+y*padded,tight);
    return YES;
}

- (BOOL)drainFor:(G3Reason)reason error:(NSError **)error {
    return [_replay submit:YES reason:reason error:error];
}

/* Shared stock no-source encoder. This records the pass only; submission,
 * completion, pacing and publication are still owned by the caller. */
static BOOL encodeVideoOutBlank(id<MTL4CommandBuffer> commands,id<MTLTexture> output) {
    MTL4RenderPassDescriptor *pass = [MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture = output;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTL4RenderCommandEncoder> clear = [commands renderCommandEncoderWithDescriptor:pass];
    if (!clear) return NO;
    orderedRender(clear);
    [clear endEncoding];
    return YES;
}

#if G3_AIR_NATIVE_UI_TRACE
static _Atomic unsigned airUiScanoutTraceBudget;
#endif
#if G3_PLAY_ASPECT
#include "GameMotion.inc"
#include "TemporalScanout.inc"
#endif
- (G3FlipResult)scanout:(int)index deadline:(uint64_t)deadline error:(NSError **)error {
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    G3ScreenPacing *pacing=atomic_load_explicit(&_pacing,memory_order_acquire);
    const uint64_t pacingScene=pacing && _displayRing ? g3_mobile_state().generation : 0;
    BOOL trackSource=pacingScene && index>=0 && index<16;
    const uint64_t sourceBefore=trackSource ?
        atomic_load_explicit(&pacing->slotWriter[index],memory_order_acquire) : 0;
    // Read the note after acquiring the producer's stamp. Exclude a copy
    // that starts before the registered writer reaches the Metal queue.
    if (sourceBefore && ![_replay videoSlotEnqueued:(unsigned)index]) trackSource=NO;
#endif
    id<MTLTexture> target = index >= 0 ? [self scanout:index] : nil;
#if defined(G3_HOST_EOP_PROBE)
    id<MTLTexture> auditLive=(_auditScanoutLive && _readingEop &&
                            _readingEop->writer.job%60==0) ? target : nil;
#endif
#if G3_TRACK_GUEST_EOP
    if (_readingEop) {
        target=_readingEop->image;
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
        trackSource=NO; // snapshot has a different producer than the live target
#endif
    }
#endif
    id<MTLTexture> output = _video;
    G3Picture *picture=_displayRing ? [_displayRing reserveWrite] : NULL;
    if (_displayRing && !picture) return G3_FLIP_FAILED;
    if (picture) output=picture->tex;
    if (!output || (index >= 0 && (!target || output.width != target.width || output.height != target.height ||
                                  target.pixelFormat != MTLPixelFormatBGRA8Unorm_sRGB))) return G3_FLIP_FAILED;
    // The output is a byte-preserving view for the unorm UI surface.
    id<MTLTexture> source=nil;
    id<MTLResidencySet> set=nil;
    id<MTL4CommandAllocator> allocator=nil;
    id<MTL4CommandBuffer> commands=nil;
    if (picture) { allocator=picture->allocator; commands=picture->cb; }
    if (!allocator) allocator=[_device newCommandAllocator];
    if (!commands) commands=[_device newCommandBuffer];
    if (!allocator || !commands) return G3_FLIP_FAILED;
    float gamma=gow3_ios_gamma();
#if G3_PLAY_ASPECT
    G3DisplaySettings display=self.displaySettings;
    G3VideoColor settings=g3VideoColor(gamma,&display);
#else
    G3VideoColor settings=g3VideoColor(gamma,NULL);
#endif
    id<MTLBuffer> colorBuffer=nil;
    id<MTL4ArgumentTable> args=nil;
    if (picture && target && _gamma) {
        source=picture->view;
        if (!source || source.parentTexture!=target) source=g3BGR(target,MTLPixelFormatBGRA8Unorm);
        if (!g3PictureBindings(picture,source,settings,error)) return G3_FLIP_FAILED;
        set=picture->resident;
        args=picture->args;
        colorBuffer=picture->colorBuffer;
    } else {
        source=_gamma ? g3BGR(target, MTLPixelFormatBGRA8Unorm) : [target newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm];
        if (index >= 0 && !source) return G3_FLIP_FAILED;
        set=[_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
        if (!set) return G3_FLIP_FAILED;
        if (source && (_gamma || gamma!=1.0f)) {
            if (!_gamma) return G3_FLIP_FAILED;
            MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
            layout.maxTextureBindCount=2;
            layout.maxBufferBindCount=1;
            args=[_device newArgumentTableWithDescriptor:layout error:error];
            colorBuffer=[_device newBufferWithBytes:&settings length:sizeof(settings) options:MTLResourceStorageModeShared];
            if (!args || !colorBuffer) return G3_FLIP_FAILED;
            [args setTexture:source.gpuResourceID atIndex:0];
            [args setTexture:output.gpuResourceID atIndex:1];
            [args setAddress:colorBuffer.gpuAddress atIndex:0];
            [set addAllocation:colorBuffer];
        }
        [set addAllocation:output];
        if (target) [set addAllocation:target];
        [set commit];
    }
    [commands beginCommandBufferWithAllocator:allocator];
    [commands useResidencySet:set];
#if defined(G3_HOST_EOP_PROBE)
    // Observe what the unmodified live-source scanout would read at the
    // actual same-queue consumer, not at the earlier snapshot creation.
    id<MTLBuffer> auditBytes[2]={nil,nil};
    id<MTLResidencySet> auditSet=nil;
    const NSUInteger row=target.width*4;
    if (auditLive && auditLive.width==target.width && auditLive.height==target.height &&
        auditLive.pixelFormat==target.pixelFormat && row%256==0) {
        auditSet=[_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
        if (!auditSet) { [commands endCommandBuffer]; return G3_FLIP_FAILED; }
        for (unsigned i=0;i<2;++i) {
            auditBytes[i]=[_device newBufferWithLength:row*target.height options:MTLResourceStorageModeShared];
            if (!auditBytes[i]) { [commands endCommandBuffer]; return G3_FLIP_FAILED; }
            [auditSet addAllocation:auditBytes[i]];
        }
        [auditSet addAllocation:auditLive]; [auditSet addAllocation:target]; [auditSet commit];
        [commands useResidencySet:auditSet];
        id<MTL4ComputeCommandEncoder> check=[commands computeCommandEncoder];
        if (!check) { [commands endCommandBuffer]; return G3_FLIP_FAILED; }
        orderedCompute(check);
        for (unsigned i=0;i<2;++i)
            [check copyFromTexture:i ? target : auditLive sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                sourceSize:MTLSizeMake(target.width,target.height,1) toBuffer:auditBytes[i]
                destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:row*target.height];
        [check endEncoding];
    }
#endif
    if (source) {
        id<MTL4ComputeCommandEncoder> copy = [commands computeCommandEncoder];
        if (!copy) { [commands endCommandBuffer]; return G3_FLIP_FAILED; }
        orderedCompute(copy);
        if (args) {
            [copy setComputePipelineState:_gamma];
            [copy setArgumentTable:args];
            [copy dispatchThreads:MTLSizeMake(output.width,output.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
        } else [copy copyFromTexture:source toTexture:output];
        [copy endEncoding];
    } else {
        if (!encodeVideoOutBlank(commands,output)) { [commands endCommandBuffer]; return G3_FLIP_FAILED; }
    }
#if G3_PLAY_ASPECT
    G3TemporalSource *scene=picture && target ? [G3ScanoutWrites forTexture:target].temporal : nil;
    id<MTLTexture> sceneView=nil;
    if (picture && ![self encodeTemporal:scene logical:target picture:picture commands:commands
                                  settings:settings view:&sceneView error:error]) {
        [commands endCommandBuffer];
        return G3_FLIP_FAILED;
    }
#endif
    [commands endCommandBuffer];
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    trackSource=trackSource && source && sourceBefore && !(sourceBefore&1);
#endif
#if defined(G3_HOST_EOP_PROBE)
    if (auditSet) {
        if (picture) [_displayRing waitForReaders:picture on:_queue];
        if (![self submit:commands retaining:@[allocator,commands,set,output,source ?: output,(id)args ?: set,
                    (id)colorBuffer ?: output,auditSet,auditLive,target,auditBytes[0],auditBytes[1]] error:error]) return G3_FLIP_FAILED;
    } else
#endif
    {
        NSArray *pins=@[allocator,commands,set,output,source ?: output,(id)args ?: set,(id)colorBuffer ?: output];
#if G3_PLAY_ASPECT
        if (sceneView) {
            // The physical color and depth are game queue writes. Wait on
            // this slot's display readers before replacing its enhanced image.
            [_displayRing waitForReaders:picture on:_queue];
            pins=[pins arrayByAddingObjectsFromArray:@[scene,sceneView,_temporal ?: (id)scene,picture->enhanced]];
            if (![self submit:commands retaining:pins error:error]) return G3_FLIP_FAILED;
        } else
#endif
        if (picture) {
            __block NSError *failure=nil;
            BOOL copied=[_displayRing copyFrom:target into:picture gameQueue:_queue
                submitAndWait:^BOOL(id<MTL4CommandQueue> queue) {
                    return [self submit:commands retaining:pins queue:queue error:&failure];
                }];
            if (!copied) {
                if (error) *error=failure;
                return G3_FLIP_FAILED;
            }
        } else if (![self submit:commands retaining:pins error:error]) return G3_FLIP_FAILED;
    }
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    const uint64_t sourceAfter=trackSource ?
        atomic_load_explicit(&pacing->slotWriter[index],memory_order_acquire) : 0;
#endif
#if defined(G3_HOST_EOP_PROBE)
    if (auditSet) {
        BOOL equal=!memcmp(auditBytes[0].contents,auditBytes[1].contents,auditBytes[0].length);
        fprintf(stderr,"G3 scanout live compare job=%llu bytes=%lu equal=%d\n",
                (unsigned long long)_readingEop->writer.job,(unsigned long)auditBytes[0].length,equal);
    }
#endif
#if G3_AIR_NATIVE_UI_TRACE
    unsigned remain=atomic_load(&airUiScanoutTraceBudget);
    while (remain && !atomic_compare_exchange_weak(&airUiScanoutTraceBudget,&remain,remain-1)) {}
    if (remain) fprintf(stderr,"AIR_NATIVE_WORLD_SCANOUT slot=%d src=%lux%lu dst=%lux%lu "
        "native_equal_extent=%u ring=%u completed=1\n",index,(unsigned long)source.width,(unsigned long)source.height,
        (unsigned long)output.width,(unsigned long)output.height,
        (unsigned)(source && source.width==output.width && source.height==output.height),(unsigned)(_displayRing!=nil));
#endif
    // Copy and pacing overlap only when the sink supports delaying publication.
    // A delayed GPU has already used this budget.
    // No queue or display monitor is held while waiting for the target.
    uint64_t pacingStart=0;
    while (deadline) {
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
        if (now>=deadline) break;
        uint64_t ns=deadline-now;
        if (_traceFetch && !pacingStart) pacingStart=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
#if TARGET_OS_OSX
        // A late VideoOut wake also stalls the next WAIT_REG_MEM. Use the
        // serial producer's one-shot timer with minimal kernel coalescing.
        // Keep the original monotonic target, including after interruption.
        struct kevent64_s timer={
            .ident=1, .filter=EVFILT_TIMER, .flags=EV_ADD|EV_ONESHOT,
            .fflags=NOTE_NSECONDS|NOTE_CRITICAL, .data=(int64_t)ns
        }, event;
        int n=kevent64(_refreshQueue,&timer,1,&event,1,0,NULL);
        if (n<0 && errno==EINTR) continue;
        if (n!=1 || (event.flags&EV_ERROR)) {
            g3RenderLog("VideoOut timer failed: %d",n<0 ? errno : n ? (int)event.data : EIO);
            return G3_FLIP_FAILED;
        }
#else
        struct timespec rest={(time_t)(ns/1000000000u),(long)(ns%1000000000u)};
        if (!nanosleep(&rest,NULL)) break;
#endif
    }
    if (pacingStart) [_replay profilePacingFrom:pacingStart to:clock_gettime_nsec_np(CLOCK_UPTIME_RAW)];
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    uint64_t upcoming=0;
    BOOL pacingReport=NO;
    G3PaceWindowStats pacingWindow;
    double pacingSpan=0;
    if (pacingScene) {
        // This serial producer is the only caller of publishCompleted. The
        // picture is not visible until that call below.
        @synchronized(_displayRing) { upcoming=_displayRing->picture+1; }
        pacingReport=[self pacingCopy:upcoming scene:pacingScene source:g3PaceStableSource(sourceBefore,sourceAfter)
                               summary:&pacingWindow span:&pacingSpan];
    }
#endif
    // submit: has already waited for this copy's successful feedback.
    if (_displayRing) [_displayRing publishCompleted];
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    if (pacingReport) g3PacingReport(pacingScene,upcoming,pacingWindow,pacingSpan,"copies",
                                     atomic_load(&_videoOutSize),_singleSample ? 1 : 2);
#endif
    [_replay profileFrame];
    void (^callback)(BOOL) = self.frameAvailable;
    BOOL textured = index>=0 && (_texturedSlots & (1u<<index));
#ifdef GOW3_IOS_PLAY
    // The VideoOut copy has completed. MTKView redraws/presentation callbacks
    // never reach this counter; a repeat flip without a game draw costs zero.
#if G3_TRACK_GUEST_EOP
    if (_readingEop) textured=_readingEop->textured;
    BOOL rendered=_eopSnapshots ? g3CountObservedFlip(index,_readingEop ? _readingEop->writer :
        (G3ObservedWriter){0},&_renderedSlots) : g3TakeRenderedSlot(&_renderedSlots,index);
#else
    BOOL rendered=g3TakeRenderedSlot(&_renderedSlots,index);
#endif
    if (rendered) {
        // Use the dimensions of the writer, even when the logical scanout
        // has a different extent or a new size request is already queued.
        uint64_t size=g3VideoOutSize((uint32_t)target.width,(uint32_t)target.height);
#if G3_PLAY_ASPECT
        uint64_t writerSize=atomic_load_explicit(&_slotScene[index],memory_order_acquire);
        if (writerSize) size=writerSize;
#endif
        atomic_store_explicit(&_videoOutSize,size,memory_order_relaxed);
        atomic_fetch_add_explicit(&_renderedFrames,1,memory_order_release);
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        g3PhaseRendered();
#endif
    }
#if TARGET_OS_OSX
    extern void g3_host_frame(id<MTLTexture>,int);
    g3_host_frame(output,rendered);
#elif defined(G3_IOS_FIRST_BATTLE)
    if (!(++_testReadbackOutputs%60)) {
        g3_mobile_log("first-battle-videoout-readback outputs=%u clear_count=%u copy_count=%u textured_draw_count=%u clear_ns=%llu copy_ns=%llu textured_draw_ns=%llu",
            _testReadbackOutputs,_testReadbackCount[0],_testReadbackCount[1],_testReadbackCount[2],
            (unsigned long long)_testReadbackNs[0],(unsigned long long)_testReadbackNs[1],(unsigned long long)_testReadbackNs[2]);
        memset(_testReadbackCount,0,sizeof(_testReadbackCount));
        memset(_testReadbackNs,0,sizeof(_testReadbackNs));
    }
    g3FirstBattleDidFlip(rendered,(unsigned)target.width,(unsigned)target.height);
#endif
#endif
    if (callback) dispatch_async(dispatch_get_main_queue(),^{ callback(textured); });
    return textured ? G3_FLIP_TEXTURE : G3_FLIP_CLEAR;
}

static G3FlipResult flip(void *context, int index, uint64_t deadline) {
    @autoreleasepool {
        NSError *error = nil;
#if G3_TRACK_GUEST_EOP
        G3Screen *screen=(__bridge G3Screen *)context;
        G3ObservedWriter w=screen->_eopSnapshots ? g3ScanoutForSlot(index) : (G3ObservedWriter){0};
        G3EopSnapshot *read=screen->_readingEop;
#endif
        G3FlipResult result = [(__bridge G3Screen *)context scanout:index deadline:deadline error:&error];
#if G3_TRACK_GUEST_EOP
        if (screen->_eopSnapshots) {
            [screen->_eopSnapshots releaseRead:read key:read ? read->writer.snapshot : 0 ok:result!=G3_FLIP_FAILED];
            screen->_readingEop=nil;
            if (screen->_eopVerbose) fprintf(stderr,"G3 EOP snapshot job=%llu key=%llu slot=%d used=%d ok=%d\n",
                (unsigned long long)w.job,(unsigned long long)w.snapshot,index,read!=nil,result!=G3_FLIP_FAILED);
        }
#endif
        if (result == G3_FLIP_FAILED) NSLog(@"Metal 4 scanout failed: %@",error);
        return result;
    }
}

#if G3_TRACK_GUEST_EOP
int g3BorrowEopForCopy(const G3Display *sink,int slot) {
    if (!sink || sink->flip!=flip) return -1;
    G3Screen *screen=(__bridge G3Screen *)sink->context;
    if (!screen->_eopSnapshots) return -1;
    G3ObservedWriter w=g3ScanoutForSlot(slot);
    screen->_readingEop=[screen->_eopSnapshots claim:w];
    return screen->_readingEop!=nil;
}
#endif

- (BOOL)prepareImage:(const G3Draw *)draw {
    if (!_sampler) {
        MTLSamplerDescriptor *sampler = [MTLSamplerDescriptor new];
        sampler.minFilter = sampler.magFilter = MTLSamplerMinMagFilterLinear;
        sampler.sAddressMode = sampler.tAddressMode = MTLSamplerAddressModeClampToEdge;
        sampler.supportArgumentBuffers = YES;
        _sampler = [_device newSamplerStateWithDescriptor:sampler];
        if (!_sampler) return NO;
    }
    NSUInteger w = draw->tex_width, h = draw->tex_height;
    BOOL color = draw->tex_format == 35;
    unsigned slot = color ? 1 : 0;
    MTLPixelFormat format = color ? MTLPixelFormatRGBA8Unorm : MTLPixelFormatR8Unorm;
    size_t length = g3_bc_size(draw->tex_pitch,h);
    if (_images[slot].width == w && _images[slot].height == h && _imagePitch[slot] == draw->tex_pitch &&
        _imageBytes[slot].length == length && !memcmp(_imageBytes[slot].bytes,draw->texture,length)) return YES;
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                                                  width:w height:h mipmapped:NO];
    desc.storageMode = MTLStorageModeShared;
    desc.usage = MTLTextureUsageShaderRead;
    if (!color) desc.swizzle = MTLTextureSwizzleChannelsMake(MTLTextureSwizzleRed,MTLTextureSwizzleRed,
                                                   MTLTextureSwizzleRed,MTLTextureSwizzleOne);
    id<MTLTexture> texture = [_device newTextureWithDescriptor:desc];
    if (!texture) return NO;
    NSUInteger stride = color ? 4*w : w;
    NSMutableData *decoded = [NSMutableData dataWithLength:stride*h];
    if (color) g3_bc1_decode(decoded.mutableBytes,draw->texture,w,h,draw->tex_pitch);
    else g3_bc4_decode(decoded.mutableBytes,draw->texture,w,h,draw->tex_pitch);
    [texture replaceRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0 withBytes:decoded.bytes bytesPerRow:stride];
    _images[slot] = texture;
    _imageBytes[slot] = [NSData dataWithBytes:draw->texture length:length];
    _imagePitch[slot] = draw->tex_pitch;
    return YES;
}

#include "TextureOwnership.inc"
#if G3_PLAY_ASPECT
#include "SceneResize.inc"
#endif

// At most one pending full depth/stencil clear. Keep only owned state,
// never pointers into the submitting thread's register shadow.
- (BOOL)landClear:(NSError **)error {
    id<MTLTexture> target=_pendingDepth;
    if (!target) return YES;
    id<MTLResidencySet> set = _replay.residency;
    id<MTL4CommandBuffer> commands = _replay.commands;
    if (!set || !commands) return NO;
    [set addAllocation:target];
    MTL4RenderPassDescriptor *pass = [MTL4RenderPassDescriptor new];
    g3LoadDepth(pass,target,YES,_clear);
    id<MTL4RenderCommandEncoder> encoder = [commands renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return NO;
    orderedRender(encoder);
    g3ProfileStart(encoder,'R',pass);
    g3ProfileEnd(encoder,0,'R');
    [encoder endEncoding];
    [_replay encoded:@[commands,set,target]];
    [self noteColorWrite:target address:_pendingDepthAddress];
    _pendingDepth=nil;
    return YES;
}

- (id<MTLTexture>)plane:(MTLPixelFormat)format source:(id<MTLTexture>)source {
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                          width:source.width height:source.height mipmapped:NO];
    desc.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    desc.storageMode = _gpuTextureStorage;
    return [_device newTextureWithDescriptor:desc];
}

- (id<MTLTexture>)postDepthSource:(const G3Draw *)draw {
    id<MTLTexture> source = G3_SURFACE_GET(draw->input_z);
    if (!source || ![_replay valid:@(draw->input_z)] || source.sampleCount != hostSamples(2,_singleSample) ||
        (_singleSample && !g3HasTwoSamples(&_twoSampleSurfaces,draw->input_z)) || !g3Matches(source,draw->tex_width,draw->tex_height) || source.pixelFormat != MTLPixelFormatDepth32Float_Stencil8 ||
        (draw->input_stencil && ![_stencilAddresses[@(draw->input_z)] isEqual:@(draw->input_stencil)])) return nil;
    return source;
}

- (BOOL)prepareDepthState {
    if (!_pointSampler) {
        MTLSamplerDescriptor *point = [MTLSamplerDescriptor new];
        point.minFilter = point.magFilter = MTLSamplerMinMagFilterNearest;
        point.supportArgumentBuffers = YES;
        _pointSampler = [_device newSamplerStateWithDescriptor:point];
    }
    if (!_writeDepth) {
        MTLDepthStencilDescriptor *depth = [MTLDepthStencilDescriptor new];
        depth.depthCompareFunction = MTLCompareFunctionAlways;
        depth.depthWriteEnabled = YES;
        _writeDepthOnly = [_device newDepthStencilStateWithDescriptor:depth];
        MTLStencilDescriptor *replace = [MTLStencilDescriptor new];
        replace.depthStencilPassOperation = MTLStencilOperationReplace;
        depth.frontFaceStencil = depth.backFaceStencil = replace;
        _writeDepth = [_device newDepthStencilStateWithDescriptor:depth];
    }
    return _pointSampler && _writeDepthOnly && _writeDepth;
}

- (BOOL)resolveDepth:(const G3Draw *)draw error:(NSError **)error {
    id<MTLTexture> source=[self postDepthSource:draw];
    if (!source || ![self prepareDepthState]) return NO;
    const BOOL probe = _renderReadbackProbe && self.depthChecks<2;
#if G3_PLAY_ASPECT
    const BOOL needsMask = draw->input_stencil || probe;
#else
    const BOOL needsMask = YES;
#endif
#if defined(G3_HOST_EOP_PROBE)
    // Even cached resolves need a matching replacement consumer on the
    // depth tape. Reject an unexpected material read before encoding.
    if (g3FixedActive() && g3FixedCompareDepth() && !g3DirectDepth(draw,_singleSample,probe)) return NO;
#endif
    // The source validation above still runs for every fetch. The consuming
    // render pass binds the planes and orders its reads after compute.
    if (!probe && g3DepthResolved(&_depthResolve,source,needsMask)) {
        if (_traceFetch) {
            ++_depthHits;
            // Logical R32Float and optional R8Unorm writes, not DRAM traffic.
            _depthBytesAvoided+=source.width*source.height*(needsMask ? 5 : 4);
        }
        return YES;
    }
    _depthResolve.source=nil;
    id<MTLTexture> stencil = nil;
    if (!_depthPlane || _depthPlane.width != source.width || _depthPlane.height != source.height) {
        _depthPlane = [self plane:MTLPixelFormatR32Float source:source];
        if (!_depthPlane) return NO;
        _maskPlane = nil;
        g3TagScene(_depthPlane,g3LogicalSize(source));
    }
    if (needsMask) {
        stencil = [source newTextureViewWithPixelFormat:MTLPixelFormatX32_Stencil8];
        if (!stencil) return NO;
        if (!_maskPlane) {
            _maskPlane = [self plane:MTLPixelFormatR8Unorm source:source];
            if (!_maskPlane) return NO;
            g3TagScene(_maskPlane,g3LogicalSize(source));
        }
    }
    MTL4ArgumentTableDescriptor *layout = [MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount = needsMask ? 4 : 2;
    id<MTL4ArgumentTable> table = [_device newArgumentTableWithDescriptor:layout error:error];
    id<MTLResidencySet> set = _replay.residency;
    id<MTL4CommandBuffer> commands = _replay.commands;
    if (!table || !set || !commands) return NO;
    [table setTexture:source.gpuResourceID atIndex:0];
    [table setTexture:_depthPlane.gpuResourceID atIndex:needsMask ? 2 : 1];
    if (needsMask) {
        [table setTexture:stencil.gpuResourceID atIndex:1];
        [table setTexture:_maskPlane.gpuResourceID atIndex:3];
        [set addAllocation:_maskPlane];
    }
    [set addAllocation:source];
    [set addAllocation:_depthPlane];
    id<MTL4ComputeCommandEncoder> encoder = [commands computeCommandEncoder];
    if (!encoder) return NO;
    orderedCompute(encoder);
    g3ProfileStart(encoder,'C',nil);
    G3_GRAPH(g3GraphImage("sample",0,source);
             g3GraphImage("write",needsMask ? 2 : 1,_depthPlane);
             if (needsMask) {
                 g3GraphImage("sample",1,stencil);
                 g3GraphImage("write",3,_maskPlane);
             });
    g3ProfileProgram(encoder,needsMask ? "depth-stencil" : "depth-only",0,draw->tex_width,draw->tex_height,_singleSample ? 1 : 2);
    [encoder setComputePipelineState:needsMask ? _resolve : _resolveDepthOnly];
    [encoder setArgumentTable:table];
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive() && g3FixedCompareDepth()) g3FixedDepthCompute(commands);
    if (g3FixedActive()) g3FixedCompute(commands,needsMask ? @[_depthPlane,_maskPlane] : @[_depthPlane],NULL,0);
#endif
    [encoder dispatchThreads:MTLSizeMake(source.width,source.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    g3ProfileEnd(encoder,0,'C');
    [encoder endEncoding];
    NSArray *inFlight = needsMask ? @[source,stencil,_depthPlane,_maskPlane,table,set,commands,_resolve]
                                  : @[source,_depthPlane,table,set,commands,_resolveDepthOnly];
    [_replay encoded:inFlight];
    if (_traceFetch) ++_depthPasses;
    if (!probe) _depthResolve=(G3DepthResolve){source,needsMask};
    // At most two diagnostic reads; never gate true guest CPU consumers.
    // These first two passes both sample the preceding Z=1, S=255 clear.
    if (probe) {
        if (![self drain:error]) return NO;
        float z=0;
        uint8_t stencilValue=0;
        MTLRegion pixel=MTLRegionMake2D(source.width/2,source.height/2,1,1);
        if (![self readTexture:_depthPlane region:pixel bytes:&z row:4] ||
            ![self readTexture:_maskPlane region:pixel bytes:&stencilValue row:1]) return NO;
        g3RenderLog("Metal 4 MSAA readback depth=%g stencil=%u",z,stencilValue);
        if (z!=1 || stencilValue!=255) return NO;
        self.depthChecks++;
        if (![_replay begin:error]) return NO;
    }
    return YES;
}

// Guest VideoOut memory is backed by an active BGRA Metal texture. Copy its
// bytes through a GPU buffer so the integer view neither swizzles channels
// nor applies sRGB conversion. The source can be newer than guest RAM.
- (BOOL)copyDisplay:(id<MTLTexture>)source region:(MTLRegion)region
              into:(id<MTLTexture>)image objects:(NSMutableArray *)objects {
    if (source.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB || image.pixelFormat!=MTLPixelFormatRGBA8Uint ||
        region.origin.x+region.size.width>source.width || region.origin.y+region.size.height>source.height) return NO;
    NSUInteger row=(region.size.width*4+255)&~255ul;
    id<MTLBuffer> bytes=[_device newBufferWithLength:row*region.size.height options:MTLResourceStorageModePrivate];
    if (!bytes) return NO;
    [objects addObjectsFromArray:@[source,bytes]];
    [_replay.residency addAllocation:source];
    [_replay.residency addAllocation:bytes];
    id<MTL4ComputeCommandEncoder> copy=[_replay.commands computeCommandEncoder];
    if (!copy) return NO;
    orderedCompute(copy);
    g3ProfileStart(copy,'B',nil);
    G3_GRAPH(g3GraphImage("copy",0,source));
    g3CopyDisplayFirst(copy,source,region,bytes,row);
    if (_ps4CopyChain) {
        g3PS4CopyChainBarrier(copy);
        ++_ps4CopyChains;
        _ps4CopyChainBytes+=region.size.width*region.size.height*4;
    } else {
        g3ProfileEnd(copy,0,'B');
        [copy endEncoding];
        [_replay encoded:@[source,bytes]];
        copy=[_replay.commands computeCommandEncoder];
        if (!copy) return NO;
        orderedCompute(copy);
        g3ProfileStart(copy,'B',nil);
    }
    G3_GRAPH(g3GraphImage("write",0,image));
    g3CopyDisplaySecond(copy,bytes,row,region,image);
    g3ProfileEnd(copy,0,'B');
    [copy endEncoding];
    [_replay encoded:_ps4CopyChain ? @[source,bytes,image] : @[bytes,image]];
    return YES;
}

// The serial worker waits for each bound transfer before returning. Use
// separate shared allocations so the shader can read and write concurrently.
static id<MTLTexture> g3TransferView(id<MTLDevice> device,MTLTextureDescriptor *desc,
                                     id<MTLBuffer> __strong *storage,NSUInteger row) {
    NSUInteger bytes=row*desc.height;
    if ((*storage).length<bytes) {
        NSUInteger capacity=65536;
        while (capacity<bytes) capacity*=2;
        *storage=[device newBufferWithLength:capacity options:MTLResourceStorageModeShared];
        if (!(*storage).contents) return nil;
    }
    return [*storage newTextureWithDescriptor:desc offset:0 bytesPerRow:row];
}

// The CS reads exactly the requested subrectangle and writes one integer
// texel per invocation. Keep the original coordinates, dimensions and CS.
// Transfer only that rectangle, preserving guest writes to all other bytes.
- (BOOL)transfer:(const G3Draw *)draw error:(NSError **)error {
    uint64_t start=_traceFetch ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
    const uint32_t *src=draw->flat+4, *dst=draw->flat+16;
    const uint32_t *params=draw->flat+24;
    // A null image descriptor selects the guest's texture-free variant.
    BOOL unbound=!(src[3]>>28) && !(dst[3]>>28);
    id<MTLComputePipelineState> pipeline=unbound ? _unbound : _transfer;
    if (!pipeline) {
        NSString *name=[NSString stringWithFormat:@"g3_%016llx_%d",draw->cs,unbound];
        MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];
        BOOL extra=[_supplementNames containsObject:name];
        if (!g3SceneCompatible(g3AuxLayout(_auxLayouts,extra,@"compute",name))) return NO;
        desc.computeFunctionDescriptor=function(extra ? _supplement : _guest,name);
        if (_traceFetch) logComputeRequest(draw,unbound);
#if G3_NX_AGGREGATES
        uint64_t lookupStart=g3NxNow();
#endif
        pipeline=[_pipelineCache computeForKey:name descriptor:desc error:error];
#if G3_NX_AGGREGATES
        g3NxAdd(NxSubmitPsoNs,g3NxNow()-lookupStart);
#endif
        if (!pipeline) return NO;
        if (unbound) _unbound=pipeline;
        else _transfer=pipeline;
    }
    typedef struct {
        G3GuestAux aux;
        uint32_t sizes[64], params[64];
    } TransferData;
    // Replay owns each argument slice until its submission retires.
    G3Range data=[_replay allocate:sizeof(TransferData)];
    TransferData *transfer=data.contents;
    if (!transfer) return NO;
    memset(transfer,0,sizeof(*transfer));
    transfer->sizes[1]=32;
    memcpy(transfer->params,params,transfer->sizes[1]);
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=26;
    layout.maxTextureBindCount=2;
    id<MTL4ArgumentTable> table=[_device newArgumentTableWithDescriptor:layout error:error];
    id<MTLResidencySet> set=_replay.residency;
    id<MTL4CommandBuffer> commands=_replay.commands;
    if (!table || !set || !commands) return NO;
    [table setAddress:data.gpuAddress atIndex:0];
    [table setAddress:data.gpuAddress+offsetof(TransferData,params) atIndex:1];
    [table setAddress:data.gpuAddress+offsetof(TransferData,sizes) atIndex:25];
    NSMutableArray *objects=[NSMutableArray arrayWithObjects:table,set,commands,pipeline,nil];
    id<MTLTexture> output=nil;
    const uint8_t *result=NULL;
    __attribute__((objc_precise_lifetime)) NSMutableData *pixels=_transferScratch;
    __block NSData *offsets=nil;
    BOOL (^prepareDestination)(void)=nil;
    unsigned stride=0, texel=0, row=0;
    unsigned width=MIN(params[4],draw->flat[32]*8u), height=MIN(params[5],draw->flat[33]*8u);
    BOOL plane=!unbound && (size_t)width*height>=256*1024 &&
        ((src[3]>>20)&31)==10 && ((dst[3]>>20)&31)==14 &&
        ((src[1]>>20)&1023)==0x10a && ((dst[1]>>20)&1023)==0x10a &&
        src[2]==dst[2] && ((src[4]^dst[4])&(16383u<<13))==0;
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) plane=NO;
#endif
    unsigned planeBytes=0;
    MTLRegion region=MTLRegionMake2D(params[0],params[1],width,height);
    for (unsigned i=0;!unbound && i<2;i++) {
        const uint32_t *t=i ? dst : src;
        uintptr_t address=((uintptr_t)t[0] | ((uintptr_t)(t[1]&63)<<32))<<8;
        unsigned w=(t[2]&16383)+1,h=((t[2]>>14)&16383)+1,pitch=((t[4]>>13)&16383)+1;
        MTLPixelFormat format;
        unsigned bytesPerPixel;
        switch ((t[1]>>20)&63) {
            case 1: format=MTLPixelFormatR8Uint; bytesPerPixel=1; break;
            case 2: format=MTLPixelFormatR16Uint; bytesPerPixel=2; break;
            case 3: format=MTLPixelFormatRG8Uint; bytesPerPixel=2; break;
            case 4: format=MTLPixelFormatR32Uint; bytesPerPixel=4; break;
            case 5: format=MTLPixelFormatRG16Uint; bytesPerPixel=4; break;
            case 10: format=MTLPixelFormatRGBA8Uint; bytesPerPixel=4; break;
            case 11: format=MTLPixelFormatRG32Uint; bytesPerPixel=8; break;
            case 12: format=MTLPixelFormatRGBA16Uint; bytesPerPixel=8; break;
            case 14: format=MTLPixelFormatRGBA32Uint; bytesPerPixel=16; break;
            default: return NO;
        }
        unsigned offset=i ? 0 : 2;
        if (params[offset]>w || params[offset+1]>h || params[4]>w-params[offset] || params[5]>h-params[offset+1])
            return NO;
        unsigned mode=(t[3]>>20)&31, x=params[offset], y=params[offset+1];
        unsigned slot=gow3_ios_slot(address);
        BOOL displaySource=!i && mode==10 && slot<16;
        unsigned bytes;
        texel=bytesPerPixel;
        row=width*texel;
        if (w>pitch) return NO;
        pitch=g3_padded_extent(pitch,t[3]);
        if (mode==8) {
            if ((uint64_t)pitch*h*texel>64u*1024*1024) return NO;
            stride=pitch*texel;
            bytes=stride*h;
            offsets=nil;
        } else {
            unsigned storageHeight=g3_padded_extent(h,t[3]);
            if (!g3_tile_layout(mode,w,storageHeight,pitch,texel*8,&stride,&bytes) || bytes>64u*1024*1024) return NO;
            // A live scanout is copied by Metal and never indexed on the CPU.
            // Only a backing source needs its map before dispatch. The target
            // map depends solely on the validated layout, never on GPU bytes.
            if (!displaySource && row && height) {
                G3TransferMap *cache=&_transferMaps[i];
                if (i) {
                    prepareDestination=^BOOL{
                        offsets=g3TransferOffsets(cache,mode,w,storageHeight,pitch,bytesPerPixel*8,x,y,width,height);
                        return offsets!=nil;
                    };
                } else {
                    offsets=g3TransferOffsets(cache,mode,w,storageHeight,pitch,texel*8,x,y,width,height);
                    if (!offsets) return NO;
                }
            }
        }
        if (!runtime_memory_is_mapped(address,bytes)) return NO;
        if (mode!=8 && getenv("G3_GNM_TRACE")) fprintf(stderr,
            "GNM image %u tile=%u %ux%u rect=%u,%u %ux%u live=%d slot=%u\n",
            i,mode,w,h,x,y,width,height,!!G3_SURFACE_GET(address),slot);
        if (plane && !i) {
            uint32_t pixel;
            plane=slot==16 && bytes<=G3TransferCacheLimit &&
                runtime_memory_uniform32(address,bytes,&pixel,NULL) &&
                g3TransferPlanePrepare(&_transferPlane,_device,w,h,pixel);
        }
        if (plane && i && slot!=16) plane=NO;
        if (plane) {
            id<MTLTexture> view=i ? _transferPlane.output : _transferPlane.input;
            [set addAllocation:view.buffer];
            [objects addObject:view.buffer];
            [objects addObject:view];
            [table setTexture:view.gpuResourceID atIndex:i];
            G3_GRAPH(g3GraphImage("transfer",i,view));
            if (i) { output=view; planeBytes=bytes; }
            continue;
        }
        MTLTextureDescriptor *tDesc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                                            width:w height:h mipmapped:NO];
        tDesc.storageMode=MTLStorageModeShared;
        tDesc.usage=i ? MTLTextureUsageShaderWrite : MTLTextureUsageShaderRead;
        // Full, tightly packed integer copies need no texture conversion.
        // Keep subrectangles and tiled surfaces on the region path below.
        const size_t packed=(size_t)row*height;
        if (mode==8 && width==w && height==h && row==stride &&
            format==MTLPixelFormatRGBA32Uint && packed<=16u*1024*1024) {
            NSUInteger align=[_device minimumLinearTextureAlignmentForPixelFormat:format];
#if defined(G3_HOST_EOP_PROBE)
            if (g3FixedActive()) align=0; // The transfer buffer would be overwritten before replay.
#endif
            if (align && row%align==0) {
                id<MTLTexture> view=g3TransferView(_device,tDesc,&_transferBuffers[i],row);
                if (!view) return NO;
                id<MTLBuffer> buffer=_transferBuffers[i];
                if (i) result=buffer.contents;
                else runtime_memory_read_backing(address,buffer.contents,packed);
                [set addAllocation:buffer];
                [objects addObject:buffer];
                [objects addObject:view];
                G3_GRAPH(g3GraphImage("transfer",i,view));
                [table setTexture:view.gpuResourceID atIndex:i];
                continue;
            }
        }
        id<MTLTexture> image=[_device newTextureWithDescriptor:tDesc];
        if (!image) return NO;
        // replaceRegion consumes the source synchronously. The serial PM4
        // worker can use the same packed storage for the later getBytes.
        if (pixels.length<packed) {
            pixels=[[NSMutableData alloc] initWithLength:packed];
            if (!pixels) return NO;
            if (packed<=G3TransferCacheLimit) _transferScratch=pixels;
        }
        if (displaySource && row && height) {
            if (![_replay flushScanout:error]) return NO;
            if (![self copyDisplay:[self scanout:slot] region:MTLRegionMake2D(x,y,width,height)
                           into:image objects:objects]) return NO;
        } else if (!i && row && height) {
            uint8_t *data=pixels.mutableBytes;
            if (offsets) {
                const unsigned *map=offsets.bytes;
                G3Range backing=[_replay guestRange:address bytes:bytes];
                if (backing.contents && texel==4) {
                    // Allow fixed-width loads instead of a libc call per pixel.
                    for (size_t j=0;j<(size_t)width*height;j++)
                        memcpy(data+4*j,(const uint8_t *)backing.contents+map[j],4);
                } else for (size_t j=0;j<(size_t)width*height;j++) {
                    if (backing.contents) memcpy(data+j*texel,(const uint8_t *)backing.contents+map[j],texel);
                    else runtime_memory_read_backing(address+map[j],data+j*texel,texel);
                }
            } else if (row==stride || height==1) {
                runtime_memory_read_backing(address+y*stride+x*texel,data,packed);
            } else {
                for (unsigned j=0;j<height;j++)
                    runtime_memory_read_backing(address+(y+j)*stride+x*texel,data+j*row,row);
            }
            [image replaceRegion:MTLRegionMake2D(x,y,width,height) mipmapLevel:0 withBytes:data bytesPerRow:row];
        }
        [set addAllocation:image];
        [objects addObject:image];
        G3_GRAPH(g3GraphImage("transfer",i,image));
        [table setTexture:image.gpuResourceID atIndex:i];
        if (i) output=image;
    }
    id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];
    if (!encoder) return NO;
    orderedCompute(encoder);
    g3ProfileStart(encoder,'C',nil);
    [encoder setComputePipelineState:pipeline];
    [encoder setArgumentTable:table];
    g3ProfileProgram(encoder,"transfer-groups",draw->cs,draw->flat[32],draw->flat[33],1);
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) g3FixedCompute(commands,unbound ? @[] : @[output],NULL,0);
#endif
    [encoder dispatchThreadgroups:MTLSizeMake(draw->flat[32],draw->flat[33],1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    g3ProfileEnd(encoder,0,'C');
    [encoder endEncoding];
    [_replay encoded:objects];
    if (unbound || !row || !height) return YES;
    if (_traceFetch) _transferSetupNS+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
    if (prepareDestination) {
        if (![_replay submitTransferPreparing:prepareDestination error:error]) return NO;
    } else if (![self drainFor:G3DispatchReadback error:error]) return NO;
    if (_traceFetch) start=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    const unsigned *map=offsets.bytes;
    uint64_t base;
    uint32_t pixel;
    // The guest shader still ran. Only an exact match of its returned
    // rectangle and the current writable backing needs no pixel conversion.
    BOOL unchanged=plane && map && g3TransferPlaneMatches(&_transferPlane,region) &&
        runtime_memory_uniform32(draw->address,planeBytes,&pixel,&base) && pixel==_transferPlane.pixel;
    if (_traceFetch && plane) { ++_planeTransfers; _planeMatches+=unchanged; }
    if (!result && !unchanged) {
        if (pixels.length<(size_t)row*height) {
            pixels=[[NSMutableData alloc] initWithLength:(size_t)row*height];
            if (!pixels) return NO;
        }
        [output getBytes:pixels.mutableBytes bytesPerRow:row fromRegion:region mipmapLevel:0];
        result=pixels.bytes;
    }
    const size_t pixelCount=(size_t)width*height;
    if (unchanged || (map && texel==4 && runtime_memory_write_pixels32(draw->address,map,pixelCount,result,&base))) {
        [_replay wrotePixels32:map count:pixelCount physicalBase:base];
        if (_traceFetch) ++_pinnedTransfers;
    } else {
    /* G3_TRANSFER_WRITEBACK_BEGIN */
        // One logical run per linear row, or per consecutive set of tiled
        // texels. Never write padding. Publish only the successfully stored
        // prefix if a later row loses its mapping.
        const size_t unit=map ? texel : row;
        const size_t units=map ? (size_t)width*height : height;
        for (size_t j=0;j<units;) {
            uint32_t runs[256*2];
            size_t count=0,start=j;
            while (j<units && count<256) {
                size_t first=j++;
                if (map) while (j<units && map[j]==map[j-1]+texel) j++;
                runs[count*2]=map ? map[first] : (params[1]+first)*stride+params[0]*texel;
                runs[count*2+1]=(uint32_t)((j-first)*unit);
                count++;
            }
            size_t completed=0;
            uint64_t physical[256];
            int ok=runtime_memory_write_backing_runs(draw->address,runs,count,result+start*unit,
                                                       (j-start)*unit,&completed,physical);
            if (completed>count) return NO;
            if (completed) [_replay wroteRuns:runs count:completed physical:physical];
            if (!ok || completed!=count) return NO;
        }
    /* G3_TRANSFER_WRITEBACK_END */
    }
    if (_traceFetch) {
        _transferPixels+=pixelCount;
        _transferWriteNS+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
    }
    if (texel==4 && dst[3]>>28==9 && ((dst[3]>>20)&31)==14 && gow3_ios_slot(draw->address)==16)
        [self retireTransferredColor:draw->address];
#ifdef G3_IOS_FIRST_BATTLE
    g3FirstBattleCalibrationTransfer();
#endif
    return YES;
}

- (void)finishPS4Compute {
    if (!_ps4ComputeEncoder) return;
    g3ProfileEnd(_ps4ComputeEncoder,0,'C');
    [_ps4ComputeEncoder endEncoding];
    [_replay encoded:_ps4ComputeRefs];
    _ps4ComputeEncoder=nil;
    g3PS4ComputeEncoderOpen=false;
    _ps4ComputeCommands=nil;
    _ps4ComputeRefs=nil;
}
- (BOOL)ambient:(const G3Draw *)draw error:(NSError **)error {
    BOOL volume=draw->compute_path==G3CSVolume;
    if (volume) [_computeSyncedVolumes removeObjectForKey:@(draw->address)];
    id<MTLComputePipelineState> pipeline=volume ? _volume : _ambient;
    if (!pipeline) {
        NSString *name=[NSString stringWithFormat:@"g3_%016llx_0",draw->cs];
        MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];
        BOOL extra=[_supplementNames containsObject:name];
        if (!g3SceneCompatible(g3AuxLayout(_auxLayouts,extra,@"compute",name))) return NO;
        desc.computeFunctionDescriptor=function(extra ? _supplement : _guest,name);
        if (_traceFetch) logComputeRequest(draw,0);
#if G3_NX_AGGREGATES
        uint64_t lookupStart=g3NxNow();
#endif
        pipeline=[_pipelineCache computeForKey:name descriptor:desc error:error];
#if G3_NX_AGGREGATES
        g3NxAdd(NxSubmitPsoNs,g3NxNow()-lookupStart);
#endif
        if (!pipeline) return NO;
        if (volume) _volume=pipeline;
        else _ambient=pipeline;
    }
    id<MTLTexture> cube=G3_SURFACE_GET(draw->address);
    id<MTLTexture> faces=nil;
    if (volume) {
        if (!cube || cube.textureType!=MTLTextureType3D) {
            MTLTextureDescriptor *t=[MTLTextureDescriptor new];
            t.textureType=MTLTextureType3D;
            t.pixelFormat=MTLPixelFormatRGBA16Float;
            t.width=64; t.height=32; t.depth=16;
            t.storageMode=MTLStorageModePrivate;
            t.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite|MTLTextureUsagePixelFormatView;
            cube=[_device newTextureWithDescriptor:t];
            if (!cube) return NO;
            G3_SURFACE_PUT(draw->address,cube);
            if (_singleSample) g3SetTwoSamples(&_twoSampleSurfaces,draw->address,false);
        }
        faces=cube;
    } else {
        if (!cube || cube.textureType!=MTLTextureTypeCube) {
            MTLTextureDescriptor *t=[MTLTextureDescriptor textureCubeDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                        size:8 mipmapped:NO];
            t.storageMode=MTLStorageModePrivate;
            t.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite|MTLTextureUsagePixelFormatView;
            cube=[_device newTextureWithDescriptor:t];
            if (!cube) return NO;
            G3_SURFACE_PUT(draw->address,cube);
            if (_singleSample) g3SetTwoSamples(&_twoSampleSurfaces,draw->address,false);
        }
        faces=[cube newTextureViewWithPixelFormat:cube.pixelFormat textureType:MTLTextureType2DArray
                                                         levels:NSMakeRange(0,1) slices:NSMakeRange(0,6)];
    }
    size_t bytes=volume ? (size_t)draw->flat[8]*16 : 0;
    typedef struct {
        G3GuestAux aux;
        uint32_t flat[128], sizes[64];
    } AmbientData;
    _Static_assert(sizeof(draw->flat)<=sizeof(((AmbientData *)0)->flat),"compute constants");
    if (bytes>UINT32_MAX) return NO;
    id<MTLBuffer> data=[_device newBufferWithLength:sizeof(AmbientData)+bytes options:MTLResourceStorageModeShared];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=volume ? 26 : 2;
    layout.maxTextureBindCount=1;
    id<MTL4ArgumentTable> table=[_device newArgumentTableWithDescriptor:layout error:error];
    id<MTLResidencySet> set=_replay.residency;
    id<MTL4CommandBuffer> commands=_replay.commands;
    if (!faces || !data || !table || !set || !commands) return NO;
    AmbientData *ambient=data.contents;
    memcpy(ambient->flat,draw->flat,sizeof(draw->flat));
    [table setAddress:data.gpuAddress atIndex:0];
    if (volume) {
        uintptr_t lights=(uintptr_t)draw->flat[6]|((uintptr_t)(draw->flat[7]&255)<<32);
        if (!runtime_memory_is_mapped(lights,bytes)) return NO;
        runtime_memory_read_backing(lights,ambient+1,bytes);
        ambient->sizes[1]=(uint32_t)bytes;
        ambient->sizes[2]=sizeof(draw->flat);
        [table setAddress:data.gpuAddress+sizeof(AmbientData) atIndex:1];
        [table setAddress:data.gpuAddress+offsetof(AmbientData,flat) atIndex:2];
        [table setAddress:data.gpuAddress+offsetof(AmbientData,sizes) atIndex:25];
    } else [table setAddress:data.gpuAddress+offsetof(AmbientData,flat) atIndex:1];
    [table setTexture:faces.gpuResourceID atIndex:0];
    [set addAllocation:data];
    [set addAllocation:cube];
    G3ComputePairSpan span={0};
    if (_ps4ComputePair && gow3_ios_slot(draw->address)>=16) {
        uint32_t length=g3PS4ComputeBytes(draw->cs,draw->flat+(volume?70:34));
        uint64_t lo=0,cap=0;
        uint64_t epoch=runtime_memory_metal_generation();
        const int fd=length ? runtime_memory_metal_window(draw->address,length,&lo,&cap) : -1;
        if (fd>=0 && lo<=cap && length<=cap-lo && !(epoch&1) && runtime_memory_metal_generation()==epoch) {
            uint64_t rid;
            MTLResourceID identity=cube.gpuResourceID;
            memcpy(&rid,&identity,sizeof(rid));
            span=(G3ComputePairSpan){lo,lo+length,epoch,rid,fd};
        }
    }
    BOOL pair=_ps4ComputeEncoder && commands==_ps4ComputeCommands &&
              g3PS4ComputeSeparate(_ps4ComputeSpan,span) && runtime_memory_metal_generation()==span.epoch;
    if (_ps4ComputeEncoder && !pair) { ++_ps4ComputeRejected; [self finishPS4Compute]; }
    id<MTL4ComputeCommandEncoder> encoder=pair ? _ps4ComputeEncoder : [commands computeCommandEncoder];
    if (!encoder) return NO;
    if (pair) {
        [encoder barrierAfterEncoderStages:MTLStageDispatch beforeEncoderStages:MTLStageDispatch
                          visibilityOptions:kGuestVisibility];
    } else {
        orderedCompute(encoder);
        g3ProfileStart(encoder,'C',nil);
    }
    [encoder setComputePipelineState:pipeline];
    [encoder setArgumentTable:table];
    G3_GRAPH(g3GraphImage("write",0,faces));
    g3ProfileProgram(encoder,"ambient-groups",draw->cs,volume ? 8 : 1,volume ? 4 : 1,volume ? 1 : 6);
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) g3FixedCompute(commands,@[faces],NULL,0);
#endif
    [encoder dispatchThreadgroups:(volume ? MTLSizeMake(8,4,1) : MTLSizeMake(1,1,6)) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    NSArray *references=@[commands,set,table,data,faces,cube,pipeline];
    if (pair) {
        ++_ps4ComputePairs;
        [_ps4ComputeRefs addObjectsFromArray:references];
        [self finishPS4Compute]; // at most two dispatches, no changed commit boundary
    } else if (span.end) {
        ++_ps4ComputeFirst;
        _ps4ComputeEncoder=encoder;
        g3PS4ComputeEncoderOpen=true;
        _ps4ComputeCommands=commands;
        _ps4ComputeRefs=[references mutableCopy];
        _ps4ComputeSpan=span;
    } else {
        g3ProfileEnd(encoder,0,'C');
        [encoder endEncoding];
        [_replay encoded:references];
    }
#ifdef G3_IOS_FIRST_BATTLE
    if (volume) [_replay markBattleCalibrationDraw:NO];
#endif
    return YES;
}


#if G3_INTERNAL_RASTER_METRICS
static void g3RasterMetrics(const char *phase,id<MTLTexture> color,id<MTLTexture> depth,
                            unsigned slot,unsigned w,unsigned h,const float *vp,unsigned sx,unsigned sy) {
    static struct { const char *phase; unsigned w,h,dw,dh,ms,slot; } seen[96];
    unsigned cw=(unsigned)color.width,ch=(unsigned)color.height,dw=(unsigned)depth.width,dh=(unsigned)depth.height;
    unsigned ms=(unsigned)(color ? color.sampleCount : depth.sampleCount);
    for(unsigned i=0;i<96;i++) {
        if(seen[i].phase==phase && seen[i].w==cw && seen[i].h==ch && seen[i].dw==dw &&
           seen[i].dh==dh && seen[i].ms==ms && seen[i].slot==slot) return;
        if(!seen[i].phase) {
            seen[i]=(__typeof__(seen[0])){phase,cw,ch,dw,dh,ms,slot};
            printf("raster-proof %s slot=%u guest=%ux%u color=%ux%u depth=%ux%u msaa=%u vp=%.0fx%.0f scissor=%u,%u\n",
                   phase,slot,w,h,cw,ch,dw,dh,ms,vp?2*fabs(vp[0]):(double)cw,
                   vp?2*fabs(vp[2]):(double)ch,sx,sy);
            return;
        }
    }
}
#endif
#if G3_AIR_NATIVE_UI_TRACE
// Two actual completed frame intervals; neither permit nor alter a draw.
// Scissor and viewport values come from the original packet/stock encoder.
static _Atomic unsigned airUiTraceBudget,airUiTraceFrame;
#if G3_AIR_NATIVE_HORPLUS_SPOTS
static _Atomic bool airHorWindow;
#endif
#if G3_AIR_NATIVE_WORLD_ROLES
enum { AirTraceRequest,AirTraceDepth,AirTraceColor,AirTraceFullscreen,AirTraceRoleCount };
static _Atomic unsigned airTraceRoles[AirTraceRoleCount],airTraceSerial;
static bool airTraceTake(unsigned role) {
    if (!atomic_load(&airUiTraceBudget)) return false;
    unsigned left=atomic_load(&airTraceRoles[role]);
    while (left && !atomic_compare_exchange_weak(&airTraceRoles[role],&left,left-1)) {}
    return left!=0;
}
#endif
#if G3_AIR_NATIVE_UI_BINDINGS
static _Thread_local unsigned airUiBindingKind,airUiBindingFrame,airUiBindingCount[3];
#if G3_AIR_GLYPH_ROI
static _Thread_local unsigned airGlyphMatrixArm;
static _Thread_local bool airGlyphXYValid;
static _Thread_local unsigned airGlyphVisibleTag;
static _Thread_local bool airGlyphUVValid;
static _Thread_local float airGlyphUV[4];
static _Thread_local __unsafe_unretained id<MTLTexture> airGlyphBoundAtlas;
static _Thread_local float airGlyphXY[6][2],airGlyphVP[4],airGlyphClip[4];
#include "AirGlyphProject.h"
#endif
static unsigned g3AirUiGlyphPair(const G3Draw *d) {
    if (d->index_count!=6) return 0;
    if(d->vs==0xeb5091714ee8cbbfULL && d->ps==0xeb50917148e7d775ULL) return 1;
    if(d->vs==0xb82b5d27290e5587ULL && d->ps==0xb82b5d27788ca516ULL) return 2;
    if(d->vs==0x37a92f12f47d0810ULL && d->ps==0x37a92f12625e805dULL) return 3;
    return 0;
}
static unsigned g3AirUiBindingBegin(const G3Draw *d) {
    const unsigned anchor=atomic_load(&airUiTraceFrame);
    if (!anchor || !atomic_load(&airUiTraceBudget) || d->index_count!=6) return 0;
    const unsigned candidate=g3AirUiGlyphPair(d);
    if (!candidate) return 0;
    if (anchor!=airUiBindingFrame) {
        airUiBindingFrame=anchor;
        memset(airUiBindingCount,0,sizeof(airUiBindingCount));
    }
    return ++airUiBindingCount[candidate-1]<=3 ? candidate : 0;
}
#endif
void g3AirNativeUiTraceFrame(unsigned frame,bool request) {
    if (request) {
        atomic_store(&airUiTraceBudget,768); atomic_store(&airUiScanoutTraceBudget,3);
#if G3_AIR_NATIVE_HORPLUS_SPOTS
        atomic_store(&airHorWindow,true);
#endif
#if G3_AIR_NATIVE_WORLD_ROLES
        const unsigned limits[]={32,16,256,128};
        for(unsigned i=0;i<AirTraceRoleCount;++i) atomic_store(&airTraceRoles[i],limits[i]);
        atomic_store(&airTraceSerial,0);
#endif
    }
    const unsigned prior=atomic_load(&airUiTraceFrame);
    if (request) atomic_store(&airUiTraceFrame,frame);
    else if (prior && frame-prior>2) {
        atomic_store(&airUiTraceBudget,0);
#if G3_AIR_NATIVE_HORPLUS_SPOTS
        atomic_store(&airHorWindow,false);
#endif
    }
}
#if G3_AIR_NATIVE_HORPLUS_SPOTS
static atomic_flag airHorPlusSpotsOnce=ATOMIC_FLAG_INIT;
// Diagnostic join only. Compare the actual Metal root and the registered
// backing stamp, not matching dimensions. Never emit guest or Metal addresses.
typedef struct { unsigned root, span; uint64_t map, writer; bool mapped; } AirHorLineage;
static AirHorLineage airHorLineage(G3MetalReplay *replay,id<MTLTexture> texture,uintptr_t guest) {
    static id<MTLTexture> roots[16];
    static G3TextureTargetStamp spans[16];
    static unsigned count,spanCount,anchor;
    const unsigned frame=atomic_load(&airUiTraceFrame);
    if (!frame || !atomic_load(&airHorWindow) || !guest ||
        texture.width!=1680 || texture.height!=720 || texture.sampleCount!=1 ||
        gow3_ios_slot(guest)<16) return (AirHorLineage){0};
    if (frame!=anchor) {
        for(unsigned i=0;i<count;++i) roots[i]=nil;
        count=spanCount=0; anchor=frame;
    }
    id<MTLTexture> root=g3TextureRoot(texture);
    unsigned idRoot=0,idSpan=0;
    for(unsigned i=0;i<count;++i) if(roots[i]==root) { idRoot=i+1; break; }
    if (!idRoot && count<16) { roots[count++]=root; idRoot=count; }
    G3TextureTargetStamp stamp;
    if (!idRoot || ![replay peekTextureTarget:&stamp address:guest])
        return (AirHorLineage){.root=idRoot};
    for(unsigned i=0;i<spanCount;++i)
        if(spans[i].lo==stamp.lo && spans[i].hi==stamp.hi && spans[i].map==stamp.map) { idSpan=i+1; break; }
    if (!idSpan && spanCount<16) { spans[spanCount++]=stamp; idSpan=spanCount; }
    return (AirHorLineage){idRoot,idSpan,stamp.map,stamp.lastWrite,idSpan!=0};
}
static void airHorLineageDraw(G3MetalReplay *replay,const G3Draw *draw,const char *stage,
                              id<MTLTexture> dest,id<MTLTexture> input,unsigned load) {
    const AirHorLineage a=airHorLineage(replay,dest,draw->address);
    const AirHorLineage b=airHorLineage(replay,input,draw->color_source);
    if (!(a.root || b.root)) return;
    const uint32_t *c=draw->context;
    fprintf(stderr,"AIR_NATIVE_HOR_LINEAGE anchor=%u stage=%s vs=%llx ps=%llx "
            "dest=%u/%u/%llu/%llu/%u input=%u/%u/%llu/%llu/%u src=%lux%lu load=%u "
            "scissor=%#x,%#x\n",atomic_load(&airUiTraceFrame),stage,
            (unsigned long long)draw->vs,(unsigned long long)draw->ps,
            a.root,a.span,(unsigned long long)a.map,(unsigned long long)a.writer,a.mapped,
            b.root,b.span,(unsigned long long)b.map,(unsigned long long)b.writer,b.mapped,
            (unsigned long)input.width,(unsigned long)input.height,load,c ? c[0xc] : 0,c ? c[0xd] : 0);
}

enum { AirHorSpotColumns=10,AirHorSpotRows=3,AirHorSpotPhase=3,AirHorSpotRowBytes=256 };
static const unsigned airHorSpotX[AirHorSpotColumns]={0,197,198,199,200,1479,1480,1481,1482,1679};
static const unsigned airHorSpotY[AirHorSpotRows]={160,360,560};
static bool airHorSpotCopy(id<MTL4CommandBuffer> commands,id<MTLTexture> texture,
                           id<MTLBuffer> destination,unsigned phase) {
    if (!texture || texture.width!=1680 || texture.height!=720 || texture.sampleCount!=1 ||
        (texture.pixelFormat!=MTLPixelFormatBGRA8Unorm && texture.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB)) return false;
    id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];
    if (!encoder) return false;
    orderedCompute(encoder);
    for(unsigned y=0;y<AirHorSpotRows;++y) for(unsigned x=0;x<AirHorSpotColumns;++x) {
        const NSUInteger byte=(phase*AirHorSpotRows*AirHorSpotColumns+y*AirHorSpotColumns+x)*AirHorSpotRowBytes;
        [encoder copyFromTexture:texture sourceSlice:0 sourceLevel:0
            sourceOrigin:MTLOriginMake(airHorSpotX[x],airHorSpotY[y],0) sourceSize:MTLSizeMake(1,1,1)
            toBuffer:destination destinationOffset:byte destinationBytesPerRow:AirHorSpotRowBytes
            destinationBytesPerImage:AirHorSpotRowBytes];
    }
    [encoder endEncoding];
    return true;
}
// A separate, smaller budget for producers. The CPU receipt can join
// those copies to the final source by exact compact root/span/map tuple.
enum { AirUpLimit=20,AirUpColumns=4,AirUpRows=2,AirUpBytes=AirUpColumns*AirUpRows*AirHorSpotRowBytes };
static const unsigned airUpX[AirUpColumns]={197,200,1479,1482};
static const unsigned airUpY[AirUpRows]={360,560};
static bool airHorUpCopy(id<MTL4CommandBuffer> commands,id<MTLTexture> texture,
                         id<MTLBuffer> destination,unsigned phase) {
    if (!texture || !commands || texture.width!=1680 || texture.height!=720 || texture.sampleCount!=1 ||
        (texture.pixelFormat!=MTLPixelFormatBGRA8Unorm && texture.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB)) return false;
    id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];
    if(!encoder) return false;
    orderedCompute(encoder);
    for(unsigned y=0;y<AirUpRows;++y) for(unsigned x=0;x<AirUpColumns;++x) {
        [encoder copyFromTexture:texture sourceSlice:0 sourceLevel:0
            sourceOrigin:MTLOriginMake(airUpX[x],airUpY[y],0) sourceSize:MTLSizeMake(1,1,1)
            toBuffer:destination destinationOffset:phase*AirUpBytes+(y*AirUpColumns+x)*AirHorSpotRowBytes
            destinationBytesPerRow:AirHorSpotRowBytes destinationBytesPerImage:AirHorSpotRowBytes];
    }
    [encoder endEncoding];
    return true;
}
static id<MTLBuffer> airHorUpStart(G3MetalReplay *r,id<MTLDevice> device,
    id<MTLTexture> texture,uintptr_t address,id<MTLTexture> input,unsigned *idOut,BOOL *joinedInput,BOOL geometry) {
    static unsigned anchor,seen,geometryCount,fullscreenCount;
    const unsigned frame=atomic_load(&airUiTraceFrame);
    if (!frame || !atomic_load(&airHorWindow) || !address || gow3_ios_slot(address)<16 ||
        texture.width!=1680 || texture.height!=720 || texture.sampleCount!=1) return nil;
    const AirHorLineage stamp=airHorLineage(r,texture,address);
    if (!stamp.mapped) return nil;
    if (anchor!=frame) { anchor=frame;seen=geometryCount=fullscreenCount=0; }
    if (seen>=AirUpLimit || (geometry ? geometryCount>=12 : fullscreenCount>=8)) return nil;
    if (geometry) ++geometryCount; else ++fullscreenCount;
    const unsigned serial=++seen;
    id<MTLBuffer> buffer=[device newBufferWithLength:3*AirUpBytes options:MTLResourceStorageModeShared];
    if (!buffer) return nil;
    [r.residency addAllocation:buffer];
    [r.residency addAllocation:g3TextureRoot(texture)];
    [r encoded:@[buffer,texture]];
    if (!airHorUpCopy(r.commands,texture,buffer,0)) return nil;
    *joinedInput=airHorUpCopy(r.commands,input,buffer,2);
    *idOut=serial;
    return buffer;
}
static void airHorUpEnd(G3MetalReplay *r,id<MTLBuffer> buffer,id<MTLTexture> texture,
    uintptr_t address,unsigned serial,BOOL hasInput,const char *stage,uint64_t vertex,uint64_t fragment,unsigned load) {
    if (!buffer || !airHorUpCopy(r.commands,texture,buffer,1)) return;
    const AirHorLineage stamp=airHorLineage(r,texture,address);
    const unsigned frame=atomic_load(&airUiTraceFrame);
    if (!stamp.mapped) return;
    [r onHorReadback:^{
        const uint8_t *p=buffer.contents;
        for(unsigned phase=0;phase<(hasInput ? 3 : 2);++phase) for(unsigned y=0;y<AirUpRows;++y) {
            char line[430];
            int n=snprintf(line,sizeof(line),
                "AIR_NATIVE_HOR_UP anchor=%u writer=%u stage=%s vs=%llx ps=%llx "
                "target=%u/%u/%llu/%llu load=%u phase=%u y=%u x197_200_1479_1482=",
                frame,serial,stage,(unsigned long long)vertex,(unsigned long long)fragment,
                stamp.root,stamp.span,(unsigned long long)stamp.map,(unsigned long long)stamp.writer,load,phase,airUpY[y]);
            if (n<0 || (size_t)n>=sizeof(line)-24) continue;
            for(unsigned x=0;x<AirUpColumns;++x) {
                const uint8_t *q=p+phase*AirUpBytes+(y*AirUpColumns+x)*AirHorSpotRowBytes;
                n+=snprintf(line+n,sizeof(line)-(size_t)n,"%s%u",x?",":"",
                            (unsigned)(29*q[0]+150*q[1]+77*q[2]+128)>>8);
            }
            fprintf(stderr,"%s\n",line);
        }
    }];
}
static void airHorSpotReport(id<MTLBuffer> samples,unsigned slot) {
    const uint8_t *p=samples.contents;
    for(unsigned phase=0;phase<AirHorSpotPhase;++phase) for(unsigned y=0;y<AirHorSpotRows;++y) {
        fprintf(stderr,"AIR_NATIVE_HOR_STRIP_PIXELS slot=%u phase=%u y=%u x_0_197_198_199_200_1479_1480_1481_1482_1679=",slot,phase,airHorSpotY[y]);
        for(unsigned x=0;x<AirHorSpotColumns;++x) {
            const uint8_t *q=p+(phase*AirHorSpotRows*AirHorSpotColumns+y*AirHorSpotColumns+x)*AirHorSpotRowBytes;
            fprintf(stderr,"%s%u",x?",":"",(unsigned)(29*q[0]+150*q[1]+77*q[2]+128)>>8);
        }
        fputc('\n',stderr);
    }
}
#endif
#if G3_AIR_GLYPH_ROI
// Baseline actual LOAD occupies x149..209/y252..267. Profile-neutral
// superset includes both staying at x149 and recentering by the extra 200.
enum { AirGlyphX=128,AirGlyphY=242,AirGlyphW=352,AirGlyphH=40,
       AirGlyphPitch=1536,AirGlyphBytes=AirGlyphPitch*AirGlyphH };
static unsigned airGlyphProbeTake(const G3Draw *d,id<MTLTexture> t) {
    static unsigned frame,count[3];
    const unsigned anchor=atomic_load(&airUiTraceFrame);
    if(!anchor || !atomic_load(&airUiTraceBudget) || (t.width!=1280 && t.width!=1680) ||
       t.height!=720 || t.sampleCount!=1 || t.pixelFormat!=MTLPixelFormatBGRA8Unorm) return 0;
    const unsigned pair=g3AirUiGlyphPair(d);
    if(!pair) return 0;
    if(frame!=anchor){frame=anchor;memset(count,0,sizeof(count));}
    const unsigned n=++count[pair-1];
    // Keep a bounded set of *individual* stock draws, not a generic trace.
    return n<=(pair==1 ? 20 : 8) ? pair*100+n : 0;
}
// Real primary attachment region is shifted, not stretched, between the
// two observed projections. Atlas gathers use the exact admitted UV range
// with one texel of support in each direction for the stock linear sampling.
enum { G3GlyphColorW=64,G3GlyphColorH=32,G3GlyphPitch=256,
       G3GlyphColorBytes=G3GlyphPitch*G3GlyphColorH,G3GlyphAtlasH=64,
       G3GlyphAtlasBytes=G3GlyphPitch*G3GlyphAtlasH,G3GlyphWitnessBytes=2*G3GlyphColorBytes+3*G3GlyphAtlasBytes };
static bool airGlyphWitnessCopy(G3MetalReplay *r,id<MTLTexture> texture,id<MTLBuffer> out,
                                MTLRegion region,NSUInteger offset) {
    id<MTL4ComputeCommandEncoder> enc=[r.commands computeCommandEncoder];
    if(!enc) return false;
    orderedCompute(enc);
    [enc copyFromTexture:texture sourceSlice:0 sourceLevel:0 sourceOrigin:region.origin sourceSize:region.size
        toBuffer:out destinationOffset:offset destinationBytesPerRow:G3GlyphPitch
        destinationBytesPerImage:region.size.height*G3GlyphPitch];
    [enc endEncoding];
    return true;
}
static MTLRegion airGlyphColorRegion(NSUInteger width) {
    return MTLRegionMake2D(width==1680 ? 348 : 148,244,G3GlyphColorW,G3GlyphColorH);
}
static bool airGlyphAtlasRegion(const float uv[4],MTLRegion *r) {
    if (!(uv[0]>=0 && uv[1]>=0 && uv[2]<=1 && uv[3]<=1 && uv[0]<uv[2] && uv[1]<uv[3])) return false;
    const unsigned x0=MAX(0,(int)floorf(uv[0]*256)-1), y0=MAX(0,(int)floorf(uv[1]*256)-1);
    const unsigned x1=MIN(256,(int)ceilf(uv[2]*256)+1), y1=MIN(256,(int)ceilf(uv[3]*256)+1);
    if (x1<=x0 || y1<=y0 || y1-y0>G3GlyphAtlasH) return false;
    *r=MTLRegionMake2D(x0,y0,x1-x0,y1-y0);return true;
}
static void airGlyphReadColorAndAtlas(G3MetalReplay *r,G3Pass *batch) {
    id<MTLBuffer> buffer=batch.airGlyphColorWitness;
    if (!buffer || batch.airGlyphAtlases.count!=3 || batch->airGlyphVisibilityCount!=3 ||
        batch->airGlyphVisibilityTag[0]!=1 || batch->airGlyphVisibilityTag[1]!=2 ||
        batch->airGlyphVisibilityTag[2]!=3) return;
    const unsigned width=batch->airGlyphVisibilityWidth,anchor=batch->airGlyphVisibilityAnchor;
    const MTLRegion color=airGlyphColorRegion(width);
    if (!airGlyphWitnessCopy(r,batch.targetView,buffer,color,G3GlyphColorBytes)) return;
    MTLRegion ranges[3];
    for(unsigned i=0;i<3;++i) {
        if(!airGlyphAtlasRegion(batch->airGlyphAtlasUV[i],ranges+i) ||
           !airGlyphWitnessCopy(r,batch.airGlyphAtlases[i],buffer,ranges[i],2*G3GlyphColorBytes+i*G3GlyphAtlasBytes)) return;
    }
    const MTLRegion a=ranges[0],b=ranges[1],c=ranges[2];
    [r onHorReadback:^{
        const uint8_t *p=buffer.contents,*q=p+G3GlyphColorBytes;
        unsigned redBefore=0,redAfter=0,alphaChanged=0,rgbChanged=0;
        for(unsigned i=0;i<G3GlyphColorW*G3GlyphColorH;++i) {
            const uint8_t *x=p+4*i,*y=q+4*i;
            redBefore+=x[2]>=96 && x[2]>2*x[1] && x[2]>2*x[0];
            redAfter+=y[2]>=96 && y[2]>2*y[1] && y[2]>2*y[0];
            alphaChanged+=x[3]!=y[3];rgbChanged+=memcmp(x,y,3)!=0;
        }
        fprintf(stderr,"AIR_NATIVE_GLYPH_COLOR anchor=%u width=%u completed=1 natural_pass=1 "
                "red_before=%u red_after=%u rgb_changed=%u alpha_changed=%u\n",
                anchor,width,redBefore,redAfter,rgbChanged,alphaChanged);
        const MTLRegion entries[]={a,b,c};
        for(unsigned i=0;i<3;++i) {
            unsigned active=0,lo=255,hi=0;uint64_t digest=14695981039346656037ULL;
            const uint8_t *data=q+G3GlyphColorBytes+i*G3GlyphAtlasBytes;
            for(unsigned y=0;y<entries[i].size.height;++y) for(unsigned x=0;x<entries[i].size.width;++x) {
                const unsigned v=data[y*G3GlyphPitch+x];
                active+=v!=0;lo=MIN(lo,v);hi=MAX(hi,v);digest=(digest^v)*1099511628211ULL;
            }
            fprintf(stderr,"AIR_NATIVE_GLYPH_ATLAS anchor=%u width=%u occurrence=%u completed=1 "
                    "format=R8 region=%lu,%lu,%lu,%lu mask_min=%u mask_max=%u nonzero=%u fnv64=%016llx\n",
                    anchor,width,i+1,(unsigned long)entries[i].origin.x,(unsigned long)entries[i].origin.y,
                    (unsigned long)entries[i].size.width,(unsigned long)entries[i].size.height,lo,hi,active,
                    (unsigned long long)digest);
        }
    }];
}
static bool airGlyphVisibilityTake(id<MTLTexture> color,id<MTLTexture> depth,unsigned slot) {
    static unsigned frame,used;
    const unsigned anchor=atomic_load(&airUiTraceFrame);
    if (!anchor || !atomic_load(&airUiTraceBudget) || slot!=16 || !depth ||
        depth.pixelFormat!=MTLPixelFormatDepth32Float_Stencil8 ||
        depth.sampleCount!=1 || depth.width!=color.width || depth.height!=color.height ||
        (color.width!=1280 && color.width!=1680) || color.height!=720 || color.sampleCount!=1 ||
        color.pixelFormat!=MTLPixelFormatBGRA8Unorm) return false;
    if(frame!=anchor){frame=anchor;used=0;}
    return used<12 ? ++used!=0 : false;
}
static unsigned airGlyphNaturalTake(id<MTLTexture> color,id<MTLTexture> depth,unsigned slot,
                                   uint32_t control,NSUInteger load,NSUInteger store) {
    static unsigned frame,used;
    const unsigned anchor=atomic_load(&airUiTraceFrame);
    if (!anchor || !atomic_load(&airUiTraceBudget) || slot!=16 || control!=0x700732 ||
        !depth || depth.sampleCount!=1 || depth.width!=color.width || depth.height!=color.height ||
        (color.width!=1280 && color.width!=1680) || color.height!=720 || color.sampleCount!=1 ||
        color.pixelFormat!=MTLPixelFormatBGRA8Unorm || load!=MTLLoadActionLoad || store!=MTLStoreActionStore)
        return 0;
    if(frame!=anchor){frame=anchor;used=0;}
    return used<8 ? 1000+(++used) : 0;
}
static bool airGlyphCopy(G3MetalReplay *r,id<MTLTexture> t,id<MTLBuffer> b,unsigned phase) {
    id<MTL4ComputeCommandEncoder> enc=[r.commands computeCommandEncoder];
    if(!enc) return false;
    orderedCompute(enc);
    [enc copyFromTexture:t sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(AirGlyphX,AirGlyphY,0)
        sourceSize:MTLSizeMake(AirGlyphW,AirGlyphH,1) toBuffer:b destinationOffset:phase*AirGlyphBytes
        destinationBytesPerRow:AirGlyphPitch destinationBytesPerImage:AirGlyphBytes];
    [enc endEncoding];
    return true;
}
static void airGlyphFinish(G3MetalReplay *r,id<MTLTexture> target,id<MTLBuffer> buffer,unsigned tag) {
    const BOOL queued=airGlyphCopy(r,target,buffer,1);
    fprintf(stderr,"AIR_NATIVE_GLYPH_COPY tag=%u stage=after result=%u\n",tag,queued);
    if(!queued) return;
    const unsigned anchor=atomic_load(&airUiTraceFrame),width=(unsigned)target.width;
    [r onHorReadback:^{
        const uint8_t *p=buffer.contents,*q=p+AirGlyphBytes;
        unsigned minx=AirGlyphW,miny=AirGlyphH,maxx=0,maxy=0,n=0,red=0;
        uint8_t rowRed[AirGlyphH][AirGlyphW]={0};
        for(unsigned y=0;y<AirGlyphH;++y) for(unsigned x=0;x<AirGlyphW;++x) {
            const size_t j=y*AirGlyphPitch+x*4;
            int delta=0;for(unsigned c=0;c<3;++c) delta+=abs(q[j+c]-p[j+c]);
            if(delta<30) continue;
            minx=MIN(minx,x);maxx=MAX(maxx,x);miny=MIN(miny,y);maxy=MAX(maxy,y);++n;
            if(q[j+2]>=96 && q[j+2]>2*q[j+1] && q[j+2]>2*q[j] && q[j+2]>=p[j+2]+24)
                rowRed[y][x]=1,++red;
        }
        fprintf(stderr,"AIR_NATIVE_GLYPH_ROI anchor=%u width=%u tag=%u changed=%u red=%u box=%u,%u,%u,%u\n",
            anchor,width,tag,n,red,n?AirGlyphX+minx:0,n?AirGlyphY+miny:0,n?AirGlyphX+maxx:0,n?AirGlyphY+maxy:0);
        // Sparse red-ink mask only; not a screenshot or raw texel stream.
        if(red && maxx-minx<128) for(unsigned y=miny;y<=maxy;++y) {
            char bits[129];
            for(unsigned x=minx;x<=maxx;++x) bits[x-minx]=rowRed[y][x] ? '#' : '.';
            bits[maxx-minx+1]='\0';
            if(strchr(bits,'#')) fprintf(stderr,"AIR_NATIVE_GLYPH_MASK anchor=%u tag=%u x=%u y=%u %s\n",
                anchor,tag,AirGlyphX+minx,AirGlyphY+y,bits);
        }
    }];
}
#endif
static bool g3AirUiTraceDraw(const G3Draw *d,const char *path,unsigned slot,
                            id<MTLTexture> dest,id<MTLTexture> input,const float *vp,unsigned flags) {
#if G3_AIR_NATIVE_WORLD_ROLES
    const unsigned role=!strcmp(path,"fullscreen_encoded") ? AirTraceFullscreen :
                        !strcmp(path,"stock_draw_requested") ? AirTraceRequest :
                        dest ? AirTraceColor : AirTraceDepth;
    if (!airTraceTake(role)) return false;
    const unsigned sequence=atomic_fetch_add(&airTraceSerial,1)+1;
#else
    unsigned left=atomic_load(&airUiTraceBudget);
    while (left && !atomic_compare_exchange_weak(&airUiTraceBudget,&left,left-1)) {}
    if (!left) return false;
    const unsigned sequence=768-left+1;
#endif
    const uint32_t *c=d->context;
    fprintf(stderr,"AIR_NATIVE_UI_DRAW anchor=%u kind=%s seq=%u slot=%u draw=%ux%u dst=%lux%lu "
        "src=%lux%lu declared_src=%ux%u fmt=%#x vs=%llx ps=%llx vc=%u ic=%u mask=%#x "
        "scissor=%#x,%#x vp=%.3f,%.3f,%.3f,%.3f flags=%#x\n",
        atomic_load(&airUiTraceFrame),path,sequence,slot,d->width,d->height,
        (unsigned long)dest.width,(unsigned long)dest.height,(unsigned long)input.width,(unsigned long)input.height,d->tex_width,d->tex_height,
        d->format,(unsigned long long)d->vs,(unsigned long long)d->ps,d->vertex_count,d->index_count,
        c ? c[0x8e]&c[0x8f] : 0,c ? c[0xc] : 0,c ? c[0xd] : 0,
        vp ? vp[0] : 0,vp ? vp[1] : 0,vp ? vp[2] : 0,vp ? vp[3] : 0,flags);
    return true;
}
#endif
#include "RayProbe.inc"
#include "Geometry.inc"
#ifdef GOW3_IOS_PLAY
#include "Compute.inc"
#endif

- (BOOL)rejectPost:(const G3Draw *)draw stage:(G3DualStage)stage {
    if (draw->second) {
        G3DepthOwnerState owner=G3DepthOwnerUnchecked;
        id<MTLTexture> source=G3_SURFACE_GET(draw->color_source);
        [_replay valid:@(draw->color_source) depthOwner:&owner];
        const char *name=g3_render_dual_failure(stage,draw->width,draw->height,draw->tex_pitch,
                                                (unsigned)source.sampleCount,owner);
        g3RenderLog("metal-dual-failed stage=%s draw=%ux%u pitch=%u source=%lux%lu/%lux owner=%s surfaces=%u single=%d",
                    name,draw->width,draw->height,draw->tex_pitch,(unsigned long)source.width,(unsigned long)source.height,
                    (unsigned long)source.sampleCount,g3_depth_owner_reason(owner),(unsigned)G3_SURFACE_COUNT,_singleSample);
    }
    return NO;
}

// A procedural fill has no sampled inputs. Keep a pending full Z/S clear
// for the next depth encoder only if this fill reuses a separate offscreen
// surface without a resize, a new owner, a capacity cut or a readback.
- (BOOL)canDelayClearAcrossFill:(const G3Draw *)draw {
    if (_pass || _replay.shouldSubmit || draw->cs || draw->depth_sync || draw->color_samples!=1 ||
        (draw->format!=0x28e28 && draw->format!=0x28828) || g3PostCoverage(draw)!=G3FillColor)
        return NO;
    id<MTLTexture> color=G3_SURFACE_GET(draw->address);
    MTLPixelFormat format=draw->format==0x28e28 ? MTLPixelFormatBGRA8Unorm_sRGB : MTLPixelFormatBGRA8Unorm;
    if (!color || color.pixelFormat!=format || color.sampleCount!=1 || !g3Matches(color,draw->width,draw->height) ||
        (_singleSample && g3HasTwoSamples(&_twoSampleSurfaces,draw->address)) ||
        G3_SURFACE_GET(_pendingDepthAddress)!=_pendingDepth || g3TextureRoot(color)==g3TextureRoot(_pendingDepth))
        return NO;
    uintptr_t stencil=[_stencilAddresses[@(_pendingDepthAddress)] unsignedLongLongValue];
    return [_replay independentFill:draw->address depth:_pendingDepthAddress stencil:stencil];
}

- (BOOL)publishExposure:(id<MTLTexture>)target address:(uintptr_t)address error:(NSError **)error {
    // Land the result before the following ordered EOP becomes visible.
    if (!_strictWaits && [_replay mirrorExposure:target address:address]) return YES;
    if (![self drainFor:G3Exposure error:error]) return NO;
    uint32_t pixel;
    return [self readTexture:target region:MTLRegionMake2D(0,0,1,1) bytes:&pixel row:4] &&
           runtime_memory_write_backing(address,&pixel,4);
}

#if G3_PLAY_ASPECT
- (BOOL)reduceExposure:(const G3Draw *)draw error:(NSError **)error {
    const G3Draw *first=draw->postPrefix;
    if (!_exposureTail || !g3ExposurePair(first,draw)) return NO;
    id<MTLTexture> src=G3_SURFACE_GET(first->color_source);
    id<MTLTexture> blocks=[self surface:first];
    id<MTLTexture> result=[self surface:draw];
    if (!src || !blocks || !result || src.parentTexture || src.textureType!=MTLTextureType2D ||
        src.pixelFormat!=MTLPixelFormatRG16Float || src.width!=40 || src.height!=45 || src.sampleCount!=1 ||
        !g3Matches(src,40,45) || ![self validColorSource:src address:first->color_source] ||
        blocks.width!=8 || blocks.height!=9 || result.width!=1 || result.height!=1 ||
        !(blocks.usage & result.usage & MTLTextureUsageShaderWrite)) return NO;
    id<MTL4CommandBuffer> commands=_replay.commands;
    id<MTLResidencySet> resources=_replay.residency;
    id<MTL4ArgumentTable> args=_replay.fragment;
    if (!commands || !resources || !args) return NO;
    [resources addAllocation:src];
    [resources addAllocation:blocks];
    [resources addAllocation:result];
    [args setTexture:src.gpuResourceID atIndex:0];
    [args setTexture:blocks.gpuResourceID atIndex:1];
    [args setTexture:result.gpuResourceID atIndex:2];
    id<MTL4ComputeCommandEncoder> e=[commands computeCommandEncoder];
    if (!e) return NO;
    orderedCompute(e);
    g3ProfileStart(e,'C',nil);
    G3_GRAPH(g3GraphImage("sample",0,src);
             g3GraphImage("write",1,blocks);
             g3GraphImage("write",2,result));
    g3ProfileProgram(e,"exposure-tail",draw->ps,8,9,1);
    [e setComputePipelineState:_exposureTail];
    [e setArgumentTable:args];
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) g3FixedCompute(commands,@[blocks,result],NULL,0);
#endif
    [e dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(8,9,1)];
    g3ProfileEnd(e,0,'C');
    [e endEncoding];
    [_replay encoded:@[src,blocks,result,args,_exposureTail]];
    [self noteColorWrite:blocks address:first->address];
    [self noteColorWrite:result address:draw->address];
    return [self publishExposure:result address:draw->address error:error];
}
#endif

// Both surfaces must already be independent, current owners. Never merge
// across a replacement, alias, outstanding writeback or sample-count change.
- (id<MTLTexture>)firstFillTarget:(const G3Draw *)first next:(const G3Draw *)next {
    if (!_commonColorLoad || _strictWaits || _renderReadbackProbe || _forceWriterDrain ||
        _pendingDepth || _replay.shouldSubmit) return nil;
#if G3_PLAY_ASPECT
    if (_textureCapture) return nil;
#endif
#if defined(G3_HOST_EOP_PROBE)
    const char *mode=getenv("G3_FIXED_CONTROL");
    if (mode && !strcmp(mode,"loads")) return nil;
#endif
    id<MTLTexture> a=G3_SURFACE_GET(first->address), b=G3_SURFACE_GET(next->address);
    if (!a || !b || a==b || a.parentTexture || b.parentTexture ||
        a.pixelFormat!=MTLPixelFormatBGRA8Unorm || b.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB ||
        a.sampleCount!=1 || b.sampleCount!=1 || a.width!=b.width || a.height!=b.height ||
        !g3Matches(a,first->width,first->height) || !g3Matches(b,next->width,next->height) ||
        (_singleSample && (g3HasTwoSamples(&_twoSampleSurfaces,first->address) ||
                           g3HasTwoSamples(&_twoSampleSurfaces,next->address)))) return nil;
    G3TextureTargetStamp x,y;
    if (![_replay validTextureTarget:first->address owner:g3TextureContent(a) status:NULL] ||
        ![_replay validTextureTarget:next->address owner:g3TextureContent(b) status:NULL] ||
        ![_replay textureTargetStamp:&x address:first->address] ||
        ![_replay textureTargetStamp:&y address:next->address] ||
        x.map!=y.map || (x.lo<y.hi && y.lo<x.hi)) return nil;
    return a;
}

// The depth shader reads a full-size texture. Require a current, separate
// physical owner for it as well as for both output planes and stencil.
- (BOOL)particleDepthOwners:(const G3Draw *)first next:(const G3Draw *)next {
    uintptr_t z=_pass->depthAddress,s=[_stencilAddresses[@(z)] unsignedLongLongValue];
    uintptr_t source=_pass->particleSource;
    G3TextureTargetStamp x,y,input;
    id<MTLTexture> texture=G3_SURFACE_GET(source);
    return texture && texture.width==1280 && texture.height==720 &&
        texture.pixelFormat==MTLPixelFormatDepth32Float_Stencil8 &&
        [_replay validDepthAt:source owner:NULL] && [_replay validDepthAt:z owner:NULL] &&
        [_replay independentFill:first->address depth:z stencil:s] &&
        [_replay independentFill:next->address depth:z stencil:s] &&
        [_replay independentFill:source depth:z stencil:s] &&
        [_replay textureTargetStamp:&input address:source] &&
        [_replay textureTargetStamp:&x address:first->address] &&
        [_replay textureTargetStamp:&y address:next->address] &&
        x.map==input.map && y.map==input.map &&
        (input.hi<=x.lo || input.lo>=x.hi) && (input.hi<=y.lo || input.lo>=y.hi);
}

- (BOOL)drawGuest:(const G3Draw *)draw slot:(unsigned)slot error:(NSError **)error {
    const G3Draw *fill=draw->postPrefix;
    G3Pass *joined=nil;
    if (_pass && _pass->openDepth) {
        id<MTLTexture> first=nil,view=nil;
        if (slot==16 && fill && g3FillPair(fill,draw) && g3ParticleFill(draw)) {
            first=[self firstFillTarget:fill next:draw];
            if (first.width==640 && first.height==360 && [self particleDepthOwners:fill next:draw]) {
                id<MTLTexture> root=G3_SURFACE_GET(draw->address);
                view=[root newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm];
                if (!view || view.parentTexture!=root) return NO;
                joined=_pass;
                joined.secondView=view;
            }
        }
        if (!g3LandParticleDepth(_pass,joined ? first : nil,view)) return NO;
        if (joined) {
            joined.base=first;
            joined->depthPrefix=YES;
            g3DepthWritten(&_depthResolve,joined.depth,NO);
            [self noteColorWrite:joined.depth address:joined->depthAddress];
        }
    }
#if G3_PLAY_ASPECT
    BOOL exposure=fill && fill->format==0x61714;
#if defined(G3_HOST_EOP_PROBE)
    BOOL compareExposure=exposure && g3FixedCompareExposure();
#endif
    if (exposure) {
        if (slot!=16) return NO;
        BOOL separate=_textureCapture!=nil;
#if defined(G3_HOST_EOP_PROBE)
        separate|=compareExposure;
#endif
        if (separate) {
            if (![self drawGuest:fill slot:slot error:error]) return NO;
            exposure=NO;
        }
        fill=NULL;
    }
#endif
#if defined(G3_HOST_EOP_PROBE)
    BOOL compareOutput=NO;
#endif
    const BOOL fills=fill && fill->format==0x28828;
    // Remember only the guest key. finishGeometry may invalidate the owner.
    uintptr_t particleZ=joined ? joined->depthAddress : 0;
    if (!joined && fills && _particlePass && g3ParticleFill(draw) &&
        _pass && _pass.draws==1 && !_pass.base && !_pass.secondary && !_pass.visibility &&
        !_pass->discardDepth && !_pass.stencil) particleZ=_pass->depthAddress;
    if (fills) {
        if (slot!=16 || !g3FillPair(fill,draw)) return NO;
    } else if (fill) {
        if (slot>=16 || !g3OutputPair(fill,draw)) return NO;
        BOOL separate=!_commonColorLoad || _renderReadbackProbe || _forceWriterDrain || _strictWaits;
#if G3_PLAY_ASPECT
        // Preserve early history capture. For ordinary scaling only the
        // final color needs to be resized into the logical scanout.
        separate|=_temporalActive || _textureCapture!=nil;
#endif
#if defined(G3_HOST_EOP_PROBE)
        compareOutput=!separate && g3FixedCompareOutput();
        separate|=compareOutput;
#endif
        if (separate) {
            if (![self drawGuest:fill slot:slot error:error]) return NO;
            fill=NULL;
        }
    }
    const BOOL continueCompute=_ps4ComputeEncoder && !_pass && !_pendingDepth && !_replay.shouldSubmit &&
        (draw->compute_path==G3CSAmbient || draw->compute_path==G3CSVolume);
    if (_ps4ComputeEncoder && !continueCompute) [self finishPS4Compute];
    if (!draw->context && !continueCompute && !joined) {
        G3Reason reason=draw->cs ? G3Compute : draw->depth_sync ? G3Barrier :
                        draw->depth_samples ? G3Target : draw->texture ? G3Upload : G3PostProcess;
        if (_pass && draw->depth_samples && _pass.depth && _pass.depth==G3_SURFACE_GET(draw->address) &&
            g3Matches(_pass.depth,draw->width,draw->height) &&
            _pass.depth.sampleCount==hostSamples(draw->depth_samples,_singleSample) && [_replay valid:@(draw->address)])
            _pass->discardDepth=YES;
        BOOL deferClear=_pendingDepth && !fills && slot==16 && [self canDelayClearAcrossFill:draw];
        if (!deferClear && ![self finishGeometry:reason error:error]) return [self rejectPost:draw stage:G3DualFinish];
    }
    id<MTLTexture> fillTarget=joined.base;
    if (fills && !joined) {
        fillTarget=[self firstFillTarget:fill next:draw];
        if (!fillTarget) {
            if (![self drawGuest:fill slot:slot error:error]) return NO;
            fill=NULL;
        }
    }
    if (!_pass && !_pendingDepth && _replay.shouldSubmit &&
        ![_replay submit:NO reason:G3Capacity error:error]) {
        g3_render_indexed_failure(draw,G3IxReplaySubmit,G3IxScreen,__LINE__,NULL);
        return [self rejectPost:draw stage:G3DualSubmit];
    }
    if (![_replay begin:error]) {
        g3_render_indexed_failure(draw,G3IxReplayBegin,G3IxScreen,__LINE__,NULL);
        return [self rejectPost:draw stage:G3DualBegin];
    }
#if G3_PLAY_ASPECT
    if (exposure) return [self reduceExposure:draw error:error];
#endif
    if (fillTarget) {
        if (_textureUsageMode!=G3TextureAdaptive) [self invalidateColorResolveAt:fill->address];
        if ([self surface:fill]!=fillTarget) return NO;
    }
    if (_textureUsageMode!=G3TextureAdaptive || draw->cs)
        [self invalidateColorResolveAt:draw->address];
    if (draw->depth_sync) {
        id<MTLTexture> z=G3_SURFACE_GET(draw->address);
        return z.pixelFormat==MTLPixelFormatDepth32Float_Stencil8 && [_replay valid:@(draw->address)] && g3Contains(z,draw->width,draw->height);
    }
    if (draw->compute_path==G3CSCopy) return [self transfer:draw error:error];
    if (draw->compute_path==G3CSPrebaked) {
#ifdef GOW3_IOS_PLAY
        return [self embeddedCompute:draw error:error];
#else
        return NO;
#endif
    }
    if (draw->cs)
        return (draw->compute_path==G3CSAmbient || draw->compute_path==G3CSVolume) &&
               [self ambient:draw error:error];
    if (draw->context) {
#if G3_PLAY_ASPECT
        if (g3PlayMoviePair(draw->vs,draw->ps)) [_replay markMovie];
#endif
        return [self geometry:draw slot:slot error:error];
    }
    // Preserve the mask when its guest memory is reused as the next color
    // target. It must remain readable until the new render pass completes.
    id<MTLTexture> mask = nil;
    if (draw->post_inputs == 2) {
        mask = G3_SURFACE_GET(draw->address);
        if (!mask || mask.pixelFormat != MTLPixelFormatBGRA8Unorm ||
            !g3Matches(mask,draw->width,draw->height) || mask.sampleCount != 1) return NO;
        mask=[self colorView:mask address:draw->address format:MTLPixelFormatBGRA8Unorm swizzle:YES];
        if (!mask) return NO;
    }
    if (slot==16 && draw->post_blend && !G3_SURFACE_GET(draw->address)) return NO;
    id<MTLTexture> prior=_commonColorLoad && slot==16 ? G3_SURFACE_GET(draw->address) : nil;
    const BOOL priorValid=prior && [_replay valid:@(draw->address)];
    id<MTLTexture> target=slot<16 ? _targets[slot] : mask
        ? [self surface:draw policy:G3SurfaceReplace] : [self surface:draw];
    if (!target || (!draw->depth_samples && target.sampleCount != hostSamples(draw->color_samples,_singleSample))) return [self rejectPost:draw stage:G3DualPrimary];
    if (draw->depth_samples) {
        if (slot!=16) return NO;
        g3DepthWritten(&_depthResolve,target,NO);
        _pendingDepth=target;
        _pendingDepthAddress=draw->address;
        _clear=g3ClearValues(draw->depth,draw->stencil);
        return YES;
    }
    if (target.pixelFormat != MTLPixelFormatBGRA8Unorm_sRGB && target.pixelFormat != MTLPixelFormatBGRA8Unorm &&
        target.pixelFormat!=MTLPixelFormatRG16Float && !(draw->input_z && target.pixelFormat==MTLPixelFormatR32Float)) return [self rejectPost:draw stage:G3DualFormat];
    // Leave the translated 16384x16384 viewport in normalized coordinates.
    // The Metal viewport below maps the full viewport into this VideoOut slot.
    G3PostData data = {.aux.viewport={8192,8192,8192,8192}};
    if (draw->fragment_bytes>sizeof(draw->fragment_params) ||
        draw->vertex_bytes>sizeof(draw->vertex_params)) return [self rejectPost:draw stage:G3DualParams];
    // Dual-output resolve reads one source texel at the raster position.
    // Both attachments and the resolved input have identical physical sizes.
    if (draw->second) {
        if (!g3GuestScene(&data.aux,target.width,target.height)) return [self rejectPost:draw stage:G3DualScene];
    } else if (!g3GuestDimensions(&data.aux,target.width,target.height,draw->width,draw->height)) return NO;
    memcpy(data.color,draw->color,sizeof(draw->color));
    data.sizes[1] = sizeof(draw->color);
    if (draw->input_z) {
        memcpy(data.color,draw->depth_params,sizeof(draw->depth_params));
        data.sizes[1] = draw->input_stencil ? sizeof(draw->depth_params) : 16;
    }
    if (draw->second) {
        memcpy(data.color,draw->fragment_params,sizeof(draw->fragment_params));
        data.sizes[1] = sizeof(draw->fragment_params);
    }
    if (draw->vertex_count) {
        memcpy(data.color,draw->fragment_params,draw->fragment_bytes);
        data.sizes[1] = draw->fragment_bytes;
    }
    if (draw->post_inputs) {
        memcpy(data.color,draw->fragment_params,sizeof(draw->fragment_params));
        data.sizes[1] = draw->post_inputs * 16;
    }
    memcpy(data.vertices,draw->vertices,sizeof(draw->vertices));
    BOOL separateVertex=draw->second || draw->vertex_bytes;
    id<MTLTexture> image = nil, z = nil, second = nil, stencilInput = nil;
    BOOL direct=NO;
#if defined(G3_HOST_EOP_PROBE)
    id<MTLTexture> compareSource=nil, compareStencil=nil;
#endif
    id<MTL4ArgumentTable> vertexTable = nil;
    id<MTLSamplerState> sampler = nil;
    unsigned textures=0,samplers=0;
    if (draw->second) {
        if (_textureUsageMode!=G3TextureAdaptive)
            [self invalidateColorResolveAt:draw->second];
        G3Draw attachment = *draw;
        attachment.address = draw->second;
        second = [self surface:&attachment policy:G3SurfaceDiscardStale]; // DontCare on this second attachment
        if (!second) return [self rejectPost:draw stage:G3DualSecond];
        if (second==target) return [self rejectPost:draw stage:G3DualAlias];
        id<MTLTexture> ms=G3_SURFACE_GET(draw->color_source);
        if (ms) {
            BOOL collapsed=_singleSample && ms.sampleCount==1 && g3HasTwoSamples(&_twoSampleSurfaces,draw->color_source);
            if (collapsed)
                image=[self colorView:ms address:draw->color_source format:target.pixelFormat swizzle:YES];
            else if (ms.sampleCount>1)
                image=g3BGR([self resolveColor:ms address:draw->color_source format:target.pixelFormat], target.pixelFormat);
            if (!image) {
                G3DepthOwnerState owner;
                if ([_replay valid:@(draw->color_source) depthOwner:&owner])
                    return [self rejectPost:draw stage:collapsed ? G3DualView : ms.sampleCount>1 ? G3DualResolve : G3DualSamples];
                if (owner!=G3DepthOwnerRemapped) return [self rejectPost:draw stage:G3DualOwner];
            }
        }
        if (!image) {
            G3DualStage failure;
            image=[self newGuestDualColor:draw target:target failure:&failure];
            if (!image) return [self rejectPost:draw stage:failure];
        }
        if (image.width!=target.width || image.height!=target.height ||
            second.width!=target.width || second.height!=target.height)
            return [self rejectPost:draw stage:G3DualExtent];
    } else if (draw->vertex_count) {
        unsigned input=gow3_ios_slot(draw->color_source);
        id<MTLTexture> previous = input<16 ? _targets[input] : G3_SURFACE_GET(draw->color_source);
        if (!previous || previous==target || !g3Matches(previous,draw->tex_width,draw->tex_height) || previous.sampleCount != 1) {
            NSLog(@"Missing input %lx (%u x %u), found %@",draw->color_source,draw->tex_width,draw->tex_height,previous);
            return NO;
        }
        if (draw->tex_format==0x1c5) {
            image = [self exposureView:previous address:draw->color_source width:draw->tex_width height:draw->tex_height];
        } else {
            if (previous.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB && previous.pixelFormat!=MTLPixelFormatBGRA8Unorm) return NO;
            image = [self colorView:previous address:draw->color_source format:MTLPixelFormatBGRA8Unorm swizzle:YES];
        }
        sampler = draw->point_sample ? _pointSampler : _sampler;
        if (!image || !sampler) return NO;
        textures=samplers=1;
    }
    if (separateVertex) {
        textures=1;
    } else if (draw->vertex_count) {
        // The strip uses the shared vertex buffer without a transform.
    } else if (draw->post_inputs) {
        unsigned input=gow3_ios_slot(draw->color_source);
        id<MTLTexture> previous = input<16 ? _targets[input] : G3_SURFACE_GET(draw->color_source);
        if (!previous || previous.pixelFormat != MTLPixelFormatBGRA8Unorm_sRGB ||
            !g3Matches(previous,draw->tex_width,draw->tex_height) ||
            previous.sampleCount != 1 || !_sampler || (mask && !_pointSampler)) return NO;
        // Source descriptors request unorm. The guest shader performs its own transfer function.
        image = [self colorView:previous address:draw->color_source format:MTLPixelFormatBGRA8Unorm swizzle:YES];
        if (!image) return NO;
        sampler = _sampler;
        textures=samplers=draw->post_inputs;
    } else if (draw->texture) {
        if (![self prepareImage:draw]) return NO;
        image = _images[draw->tex_format==35];
        sampler = _sampler;
        textures=samplers=1;
    } else if (draw->input_z) {
#if G3_PLAY_ASPECT
        if (g3DirectDepth(draw,_singleSample,_renderReadbackProbe && self.depthChecks<2)) {
            image=[self postDepthSource:draw];
            if (!image || ![self prepareDepthState]) return NO;
            if (draw->input_stencil) {
                stencilInput=[image newTextureViewWithPixelFormat:MTLPixelFormatX32_Stencil8];
                if (!stencilInput) return NO;
            }
            direct=YES;
#if defined(G3_HOST_EOP_PROBE)
            if (g3FixedCompareDepth()) {
                if (g3FixedActive()) {
                    compareSource=image;
                    compareStencil=stencilInput;
                }
                direct=NO;
            }
#endif
        }
#endif
        if (!direct) {
            if (![self resolveDepth:draw error:error]) return NO;
            image=_depthPlane;
            if (draw->input_stencil) stencilInput=_maskPlane;
        }
        if (!g3PostDepthCoordinates(&data.aux,draw->input_stencil!=0,image.width,image.height)) return NO;
        sampler = _pointSampler;
        textures=samplers=draw->input_stencil ? 2 : 1;
        G3Draw attachment = {.address=draw->output_z, .width=draw->width, .height=draw->height,
                             .depth_samples=1, .stencil_address=draw->stencil_address};
        z = [self surface:&attachment];
        if (!z || (direct && g3TextureRoot(z)==g3TextureRoot(image))) return NO;
    }
    id<MTLTexture> particleDepth=joined.depth,particleView=joined.secondView;
    if (joined) {
        if (target!=particleView.parentTexture) return NO;
    } else if (fillTarget && particleZ && target.width==640 && target.height==360) {
        id<MTLTexture> depth=G3_SURFACE_GET(particleZ);
        uintptr_t stencil=[_stencilAddresses[@(particleZ)] unsignedLongLongValue];
        if (depth.pixelFormat==MTLPixelFormatDepth32Float_Stencil8 && depth.sampleCount==1 &&
            depth.width==target.width && depth.height==target.height && g3Matches(depth,640,360) &&
            [_replay validDepthAt:particleZ owner:NULL] &&
            [_replay independentFill:fill->address depth:particleZ stencil:stencil] &&
            [_replay independentFill:draw->address depth:particleZ stencil:stencil]) {
            particleDepth=depth;
            particleView=[target newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm];
            if (!particleView) return NO;
        }
    }
    id<MTLRenderPipelineState> pipeline=[self pipeline:draw format:(particleView ?: target).pixelFormat directDepth:direct
                                                  mapped:fillTarget!=nil error:error];
    if (!pipeline) return [self rejectPost:draw stage:G3DualPipeline];
    // Resolve can drain and reopen replay. Allocate both immutable blocks
    // only after it has selected the final submission and its residency set.
    id<MTLResidencySet> resources = _replay.residency;
    id<MTL4CommandBuffer> commands = _replay.commands;
    if (!resources || !commands) return [self rejectPost:draw stage:G3DualCommands];
    if (textures>12 || samplers>12) return NO;
    id<MTL4ArgumentTable> table=_replay.fragment;
#if G3_PLAY_ASPECT
    // The dual resolve triangle and final strip supply UVs in source
    // pixels. Convert once in the private upload, never in guest memory.
    if (draw->second || draw->vertex_count==4) {
        G3PlayExtent logical=draw->second ? (G3PlayExtent){draw->width,draw->height}
                                          : (G3PlayExtent){draw->tex_width,draw->tex_height};
        if (!logical.width || !logical.height) return [self rejectPost:draw stage:G3DualScene];
        g3ScalePixelUV(data.vertices,draw->second ? 3 : 4,logical,(G3PlayExtent){image.width,image.height});
    }
#endif
#if defined(G3_HOST_EOP_PROBE)
    if (compareSource) {
        id<MTLRenderPipelineState> alt=[self pipeline:draw format:target.pixelFormat directDepth:YES mapped:NO error:error];
        if (!alt || g3TextureRoot(z)==g3TextureRoot(compareSource)) return NO;
        [resources addAllocation:compareSource];
        g3FixedDepthPost(commands,alt,compareSource,compareStencil,image,stencilInput);
    }
#endif
    id<MTLRenderPipelineState> fillPipeline=nil;
    id<MTL4ArgumentTable> fillTable=nil;
    if (fill) {
        // The second strip uses one table for both stages. Use the other
        // table for the procedural strip, preserving its own constant data.
        if (separateVertex || target.sampleCount!=1) return NO;
        if (fillTarget) {
            if (image || target!=prior || target==fillTarget ||
                target.width!=fillTarget.width || target.height!=fillTarget.height) return NO;
            if (!_fillMap) {
                // The recorder stores a non-owning pointer. Keep this map
                // immutable and alive for the lifetime of the screen.
                _fillMap=[MTLLogicalToPhysicalColorAttachmentMap new];
                if (!_fillMap) return NO;
                [_fillMap setPhysicalIndex:1 forLogicalIndex:0];
                [_fillMap setPhysicalIndex:0 forLogicalIndex:1];
            }
        } else if (!image || target==g3TextureRoot(image)) return NO;
        fillPipeline=[self pipeline:fill format:(fillTarget ?: target).pixelFormat directDepth:NO mapped:NO error:error];
        fillTable=_replay.vertex;
        G3PostData prefix={.aux=data.aux};
        memcpy(prefix.color,fill->color,sizeof(fill->color));
        prefix.sizes[1]=sizeof(fill->color);
        if (!fillPipeline || !fillTable || fillTable==table || !g3PostUpload(_replay,fillTable,&prefix,NO)) return NO;
    }
    if (!g3PostUpload(_replay,table,&data,image!=nil)) return [self rejectPost:draw stage:G3DualFragment];
    if (separateVertex) {
        memcpy(data.color,draw->vertex_params,sizeof(draw->vertex_params));
#if G3_PLAY_ASPECT
        if (draw->second && (image.width!=draw->width || image.height!=draw->height)) {
            float inverse[2]={1.0f/image.width,1.0f/image.height};
            memcpy(data.color,inverse,sizeof(inverse));
        }
#endif
        data.sizes[1] = draw->vertex_bytes ?: 16;
        vertexTable=_replay.vertex;
        if (!g3PostUpload(_replay,vertexTable,&data,YES)) return [self rejectPost:draw stage:G3DualVertex];
    }
    if (image) {
        // The depth-mask shader reads its indirect T# and sampler before
        // the direct color pair. Keep texture and sampler order identical.
        [table setTexture:image.gpuResourceID atIndex:mask ? 1 : 0];
        if (sampler) [table setSamplerState:sampler.gpuResourceID atIndex:mask ? 1 : 0];
        if (mask) {
            [table setTexture:mask.gpuResourceID atIndex:0];
            [table setSamplerState:_pointSampler.gpuResourceID atIndex:0];
            [resources addAllocation:mask.parentTexture ?: mask];
        }

        if (second) [resources addAllocation:second];
        if (draw->input_stencil) {
            [table setTexture:stencilInput.gpuResourceID atIndex:1];
            [table setSamplerState:sampler.gpuResourceID atIndex:1];
            [resources addAllocation:stencilInput.parentTexture ?: stencilInput];
        }
        if (z) [resources addAllocation:z];
        [resources addAllocation:image.parentTexture ?: image];
    }
    if (!joined) [resources addAllocation:target.parentTexture ?: target];
    MTL4RenderPassDescriptor *pass = joined ? nil : [MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture = target;
    if (pass && _commonColorLoad) {
        const BOOL initialized=slot<16 ? (atomic_load(&_initializedVideoColor)&(1u<<slot))!=0 :
            priorValid && (prior==target || prior==target.parentTexture);
        g3CommonColorLoad(pass.colorAttachments[0],initialized);
    } else if (pass) g3LegacyColorLoad(pass.colorAttachments[0],draw->texture || draw->post_blend || draw->vertex_count==2);
    if (second) {
        pass.colorAttachments[1].texture = second;
        pass.colorAttachments[1].loadAction = MTLLoadActionDontCare;
        pass.colorAttachments[1].storeAction = MTLStoreActionStore;
    }
    if (z) {
        g3DepthWritten(&_depthResolve,z,NO);
        pass.depthAttachment.texture = pass.stencilAttachment.texture = z;
        pass.depthAttachment.loadAction = MTLLoadActionDontCare;
        pass.stencilAttachment.loadAction = draw->input_stencil ? MTLLoadActionDontCare : MTLLoadActionLoad;
        pass.depthAttachment.storeAction = pass.stencilAttachment.storeAction = MTLStoreActionStore;
    }
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    BOOL motionPrefix=NO;
#if G3_PLAY_ASPECT
    if (self.frameGeneration && _gameMotionDepth) {
        const G3PostCoverage kind=g3PostCoverage(draw);
        if (kind==G3MotionColor && image && z) [self noteGameMotion:draw velocity:target surface:z depth:image];
        else if (kind==G3DepthColor) {
            // linear = -w/((2z-1)-z'), so near and far follow from both terms.
            float k[4];
            memcpy(k,draw->depth_params,sizeof(k));
            _motionNear=k[3]/(k[2]+1);
            _motionFar=k[3]/(k[2]-1);
        }
    }
#endif
    if (_commonColorLoad && pass.colorAttachments[0].loadAction==MTLLoadActionLoad &&
#if G3_AIR_WIDE_FIRST_RECT || G3_AIR_WIDE_1680_FIRST_DRAW || G3_AIR_NATIVE_43_FIRST_DRAW
        !_airWideStrictLoad &&
#endif
        target.sampleCount==1 && (!z || (z.width==target.width && z.height==target.height))) {
        G3PostCoverage coverage=g3PostCoverage(draw);
        if (coverage!=G3PreserveColor) {
#if defined(G3_HOST_EOP_PROBE)
            if (!g3FixedPostLoad(commands,target,coverage))
#endif
            {
                pass.colorAttachments[0].loadAction=MTLLoadActionDontCare;
                motionPrefix=coverage==G3MotionColor && slot==16 && z && z.sampleCount==1 &&
                    z.pixelFormat==MTLPixelFormatDepth32Float_Stencil8 &&
                    target.pixelFormat==MTLPixelFormatBGRA8Unorm && target==prior &&
                    !target.parentTexture && !z.parentTexture && !_replay.shouldSubmit;
            }
        }
    }
#if G3_AIR_WIDE_FIRST_RECT || G3_AIR_WIDE_1680_FIRST_DRAW || G3_AIR_NATIVE_43_FIRST_DRAW
    if (_airWideStrictLoad && (slot!=0 || target!=_targets[0] || second || z ||
                              pass.colorAttachments[0].loadAction!=MTLLoadActionLoad)) return NO;
    if (_airWideStrictLoad) _airWideSawStockPass=YES;
#endif
#if G3_AIR_NATIVE_HORPLUS_SPOTS
    id<MTLBuffer> spotSamples=nil;
    unsigned upSerial=0;
    BOOL upInput=NO;
    id<MTLBuffer> upSamples=slot==16 ? airHorUpStart(_replay,_device,target,draw->address,image,&upSerial,&upInput,NO) : nil;
    if (atomic_load(&airHorWindow) && slot<3 && target==_targets[slot] && image!=target &&
        target.width==1680 && target.height==720 && image.width==1680 && image.height==720 &&
        draw->width==1680 && draw->height==720 && draw->vertex_count==4 &&
        draw->vs==0x6d2dc8a4d84593a1ULL && draw->ps==0x6d2dc8a47f6d9c23ULL &&
        !atomic_flag_test_and_set(&airHorPlusSpotsOnce)) {
        const NSUInteger size=AirHorSpotPhase*AirHorSpotRows*AirHorSpotColumns*AirHorSpotRowBytes;
        spotSamples=[_device newBufferWithLength:size options:MTLResourceStorageModeShared];
        if (spotSamples) {
            [resources addAllocation:spotSamples];
            if (!airHorSpotCopy(commands,image,spotSamples,0) ||
                !airHorSpotCopy(commands,target,spotSamples,1)) spotSamples=nil;
        }
    }
#endif
    if (fillTarget && !joined) {
        [resources addAllocation:fillTarget];
#if defined(G3_HOST_EOP_PROBE)
        if (particleDepth && g3FixedCompareParticles())
            g3FixedParticles(target,[self pipeline:draw format:target.pixelFormat directDepth:NO mapped:YES error:error]);
        if (g3FixedCompareFills())
            g3FixedSplitFill([self pipeline:draw format:target.pixelFormat directDepth:NO mapped:NO error:error]);
#endif
        pass.supportColorAttachmentMapping=YES;
        pass.colorAttachments[0].texture=fillTarget;
        pass.colorAttachments[0].loadAction=MTLLoadActionDontCare;
        pass.colorAttachments[1].texture=particleView ?: target;
        pass.colorAttachments[1].loadAction=MTLLoadActionDontCare;
        pass.colorAttachments[1].storeAction=MTLStoreActionStore;
    }
    if (particleDepth && !joined) {
        [resources addAllocation:particleDepth];
        g3LoadDepth(pass,particleDepth,NO,(G3Clear){0});
        pass.depthAttachment.storeAction=MTLStoreActionUnknown;
    }
    if ((motionPrefix || particleDepth) && !joined) {
        if (motionPrefix) pass.depthAttachment.storeAction=pass.stencilAttachment.storeAction=MTLStoreActionUnknown;
        if (_useUniformSnapshots && !g3UniformBegin(&_uniform,_replay.uploadEpoch)) return NO;
    }
#if defined(G3_HOST_EOP_PROBE)
    if (compareOutput && g3FixedActive()) g3FixedOutput(commands,target);
#endif
    id<MTL4RenderCommandEncoder> encoder = joined.encoder ?: [commands renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return [self rejectPost:draw stage:G3DualEncoder];
    if (joined) {
        if (joined.commands!=commands || joined.set!=resources) return NO;
        // The two strips must see the state of a fresh encoder.
        [encoder setDepthStencilState:nil];
        [encoder setCullMode:MTLCullModeNone];
        [encoder setScissorRect:(MTLScissorRect){0,0,target.width,target.height}];
        [encoder setDepthBias:0 slopeScale:0 clamp:0];
    } else {
        g3OrderDraw(encoder,motionPrefix || particleDepth);
        g3ProfileStart(encoder,'R',pass);
    }
    if (fill) {
        if (!joined) g3ProfileProgram(encoder,particleDepth ? "first-ps" : "fullscreen",fill->ps,fill->width,fill->height,1);
        [encoder setRenderPipelineState:fillPipeline];
        [encoder setArgumentTable:fillTable atStages:MTLRenderStageVertex];
        [encoder setArgumentTable:fillTable atStages:MTLRenderStageFragment];
        [encoder setViewport:(MTLViewport){0,0,target.width,target.height,0,1}];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangleStrip vertexStart:0 vertexCount:4];
        if (fillTarget) [encoder setColorAttachmentMap:_fillMap];
    }
    G3_GRAPH(g3GraphImage("sample",mask ? 1 : 0,image);
             g3GraphImage("sample",0,mask);
             if (draw->input_stencil) g3GraphImage("sample",1,stencilInput));
    if (!particleDepth) g3ProfileProgram(encoder,motionPrefix ? "first-ps" : "fullscreen",draw->ps,draw->width,draw->height,1);
    [encoder setRenderPipelineState:pipeline];
    [encoder setArgumentTable:vertexTable ?: table atStages:MTLRenderStageVertex];
    [encoder setArgumentTable:table atStages:MTLRenderStageFragment];
#if G3_INTERNAL_RASTER_METRICS
    g3RasterMetrics("fullscreen",target,z,slot,draw->width,draw->height,NULL,0,0);
#endif
    MTLViewport postViewport={0,0,target.width,target.height,0,1};
#if G3_PLAY_ASPECT
    // Opening cards use a direct 16:9 textured triangle, before the game
    // has a camera. Fit just that layer over its full-screen black clear.
    if (slot<16 && draw->texture && !draw->vertex_count) {
        postViewport.width=target.width*1280.0/_picture.width;
        postViewport.height=target.height*720.0/_picture.height;
        postViewport.originX=(target.width-postViewport.width)*.5;
        postViewport.originY=(target.height-postViewport.height)*.5;
    }
#endif
    [encoder setViewport:postViewport];
#if G3_AIR_NATIVE_UI_TRACE
    const float actualViewport[]={postViewport.originX,postViewport.originY,postViewport.width,postViewport.height};
    const bool traceRect=g3AirUiTraceDraw(draw,"fullscreen_encoded",slot,target,image,actualViewport,
                                         (draw->second!=0)|((unsigned)draw->post_blend<<1));
    if ((traceRect
#if G3_AIR_NATIVE_HORPLUS_SPOTS
         || spotSamples
#endif
        ) && (draw->vertex_count==3 || draw->vertex_count==4)) {
        fprintf(stderr,"AIR_NATIVE_WORLD_RECT anchor=%u dst=%lux%lu src=%lux%lu pos_xyz_uv=",
                atomic_load(&airUiTraceFrame),(unsigned long)target.width,(unsigned long)target.height,
                (unsigned long)image.width,(unsigned long)image.height);
        for(unsigned i=0;i<draw->vertex_count;++i)
            fprintf(stderr,"%s%.5g,%.5g,%.5g,%.5g,%.5g",i?"|":"",draw->vertices[5*i],draw->vertices[5*i+1],draw->vertices[5*i+2],draw->vertices[5*i+3],draw->vertices[5*i+4]);
        fputc('\n',stderr);
    }

#endif
    // A GCN rect list supplies three corners. For this procedural VS,
    // vertex_id 3 generates the missing top-right corner.
    if (z) {
        [encoder setDepthStencilState:draw->input_stencil ? _writeDepth : _writeDepthOnly];
        [encoder setStencilReferenceValue:draw->stencil];
    }
    if ((image || separateVertex) && draw->vertex_count!=4) [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:draw->vertex_count ?: 3];
    else [encoder drawPrimitives:MTLPrimitiveTypeTriangleStrip vertexStart:0 vertexCount:4];
    NSArray *inFlight = @[commands,table,resources,target,pipeline,(id)sampler ?: pipeline,image ?: target,z ?: target,
                          mask ?: stencilInput ?: target,second ?: target,vertexTable ?: table];
    if (fill) inFlight=[inFlight arrayByAddingObjectsFromArray:fillTarget
        ? @[fillPipeline,fillTable,fillTarget,_fillMap] : @[fillPipeline,fillTable]];
    if (motionPrefix || particleDepth) {
        // Keep the fullscreen draws, then hand the live encoder to the
        // same barrier and attachment checks as ordinary geometry.
        G3Pass *batch=joined ?: [G3Pass new];
        batch.commands=commands;
        batch.encoder=encoder;
        if (joined) {
            [batch.objects addObjectsFromArray:inFlight];
            batch.draws=0;
        } else batch.objects=[inFlight mutableCopy];
        batch.set=resources;
        batch.base=batch.targetView=fillTarget ?: target;
        batch.format=batch.base.pixelFormat;
        batch.depth=particleDepth ?: z;
        batch.stencil=motionPrefix;
        batch->motionPrefix=motionPrefix;
        batch->videoSlot=slot;
        batch->colorAddress=particleDepth ? fill->address : draw->address;
        batch->depthAddress=particleDepth ? particleZ : draw->output_z;
        batch->logicalColor=g3LogicalSize(batch.base);
        batch->logicalDepth=g3LogicalSize(batch.depth);
        _pass=batch;
        // Publish exactly the prefix writes before resolving any later inputs.
        if (particleDepth) {
            [batch.objects addObjectsFromArray:@[particleDepth,particleView]];
            batch->particlePrefix=YES;
            batch.secondary=target;
            batch.secondView=particleView;
            batch.format2=particleView.pixelFormat;
            batch->secondAddress=draw->address;
            [self noteColorWrite:fillTarget address:fill->address];
            G3_GRAPH(fprintf(g3GraphFile,"draw %016llx %016llx 4 1 0 0\n",
                             (unsigned long long)fill->vs,(unsigned long long)fill->ps));
        }
        [self noteColorWrite:target address:draw->address];
        if (motionPrefix) [self noteColorWrite:z address:draw->output_z];
        G3_GRAPH(fprintf(g3GraphFile,"draw %016llx %016llx %u 1 0 0\n",
                         (unsigned long long)draw->vs,(unsigned long long)draw->ps,particleDepth ? 4 : 3));
        return YES;
    }
    g3ProfileEnd(encoder,fill ? 2 : 1,'R');
    [encoder endEncoding];
#if G3_AIR_NATIVE_HORPLUS_SPOTS
    if (spotSamples && airHorSpotCopy(commands,target,spotSamples,2))
        [_replay encoded:@[spotSamples,image,target]];
    else spotSamples=nil;
#endif
    [_replay encoded:inFlight];
    if (fillTarget) [self noteColorWrite:fillTarget address:fill->address];
    if (slot==16) [self noteColorWrite:target address:draw->address];
    else if (_commonColorLoad) atomic_fetch_or(&_initializedVideoColor,1u<<slot);
    [self noteColorWrite:second address:draw->second];
    [self noteColorWrite:z address:draw->output_z];
#if G3_AIR_NATIVE_HORPLUS_SPOTS
    airHorUpEnd(_replay,upSamples,target,draw->address,upSerial,upInput,"fullscreen",draw->vs,draw->ps,
                (unsigned)pass.colorAttachments[0].loadAction);
    if (traceRect || spotSamples) {
        if (draw->post_inputs || draw->vertex_count || draw->second)
            airHorLineageDraw(_replay,draw,"fullscreen",target,image,(unsigned)pass.colorAttachments[0].loadAction);
        else airHorLineageDraw(_replay,draw,"fullscreen",target,nil,(unsigned)pass.colorAttachments[0].loadAction);
    }
#endif
#if G3_PLAY_ASPECT && defined(G3_HOST_EOP_PROBE)
    if (compareExposure && g3FixedActive())
        g3FixedExposure(commands,_exposureTail,G3_SURFACE_GET(draw->postPrefix->color_source),g3TextureRoot(image),target);
#endif
    if (target.pixelFormat==MTLPixelFormatRG16Float && target.width==1 && target.height==1 && draw->vertex_count==3)
        return [self publishExposure:target address:draw->address error:error];
    // An explicitly requested validation read must wait for the writer on
    // either host. Normal Play never drains for these startup probes.
    BOOL probeImage=_renderReadbackProbe && slot<16 && draw->texture &&
        !_verifiedImage && _renderImageProbeAttempts<32;
    BOOL probeClear=_renderReadbackProbe && slot<16 && !draw->texture &&
        !draw->vertex_count && !_verifiedClear[slot] &&
        !(draw->color[0] | draw->color[1] | draw->color[2] | draw->color[3]);
    if (slot<16) {
#if G3_PLAY_ASPECT
        if (![self updateScanout:slot error:error]) return NO;
#endif
#if G3_TRACK_GUEST_EOP
        if (_eopSnapshots && _traceFetch) fprintf(stderr,"G3 EOP draw-order job=%llu slot=%u linear=%d words=%u\n",
            (unsigned long long)g3WorkerIngressJob(),slot,g3LinearEop(draw->following,draw->remaining),draw->remaining);
#endif
#if G3_TRACK_GUEST_EOP
        const uint32_t *handoff=NULL;
        if (!_forceWriterDrain && !_macWriterExperiment && _eopSnapshots && !_mobileDrainAudit && !_strictWaits && g3CanDeferSlotDrain())
            handoff=g3NextHostDrain(draw->following,draw->remaining);
#endif
#if defined(G3_HOST_EOP_PROBE)
        if (_auditSnapshotPixels) {
            char kinds[256]; g3EopTailKinds(draw->following,draw->remaining,kinds);
            fprintf(stderr,"G3 EOP tail job=%llu slot=%u kinds=%s\n",(unsigned long long)g3WorkerIngressJob(),slot,kinds);
        }
        g3FixedVideo(target);
#endif
        BOOL readback=probeImage || probeClear || _forceWriterDrain;
#if G3_AIR_NATIVE_HORPLUS_SPOTS
        readback=readback || spotSamples!=nil;
#endif
#if G3_TRACK_GUEST_EOP
        if (!_macWriterExperiment && !handoff &&
            (TARGET_OS_IOS || _eopSnapshots || _mobileDrainAudit)) readback=YES;
#endif
#ifdef G3_IOS_FIRST_BATTLE
        unsigned readbackKind=draw->texture ? (draw->vertex_count ? 2u : 1u) : 0u;
        uint64_t readbackStart=g3NxNow();
#endif
#if defined(G3_HOST_EOP_PROBE)
        if (_macWriterExperiment || _mobileDrainAudit) {
            if (readback) ++_auditSlotDrain; else ++_auditSlotSubmit;
            if (((_auditSlotDrain+_auditSlotSubmit)%120)==0)
                fprintf(stderr,"G3 registered writer audit drains=%llu submits=%llu\n",
                        (unsigned long long)_auditSlotDrain,(unsigned long long)_auditSlotSubmit);
        }
#endif
        if (readback ? ![self drain:error] : ![_replay submitVideoSlot:slot error:error]) return NO;
#if G3_AIR_NATIVE_HORPLUS_SPOTS
        if (spotSamples) airHorSpotReport(spotSamples,slot);
#endif
        if (_forceWriterDrain && !_confirmedManualWriterDrain) {
            _confirmedManualWriterDrain=YES;
            g3RenderLog("G3 registered writer manual drain completed slot=%u",slot);
        }
#if G3_TRACK_GUEST_EOP
        if (!readback && handoff) g3DeferSlotDrain(handoff);
        if (_eopSnapshots && _traceFetch)
            fprintf(stderr,"G3 EOP draw-submit job=%llu slot=%u deferred=%d\n",
                    (unsigned long long)g3WorkerIngressJob(),slot,!readback && handoff!=NULL);
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        if (readback) { _testReadbackCount[readbackKind]++; _testReadbackNs[readbackKind]+=g3NxNow()-readbackStart; }
#endif
#if G3_TRACK_GUEST_EOP
        if (g3EopTraceEnabled) g3MarkObservedSlot(slot,g3WorkerIngressJob(),&_renderedSlots);
        else
#endif
        _renderedSlots |= 1u<<slot;
        if (draw->texture || draw->vertex_count) _texturedSlots |= 1u<<slot;
        else _texturedSlots &= ~(1u<<slot);
    }
    if (_renderReadbackProbe && slot==16 && draw->post_inputs) {
        const unsigned pass=++self.postPasses;
        if (pass<=5) g3RenderLog("Metal 4 offscreen pass %ux%u format=%#x outputs=%d",draw->width,draw->height,draw->format,second ? 2 : 1);
    }
    if (probeImage) {
        _renderImageProbeAttempts++;
        NSUInteger count = target.width*target.height;
        NSMutableData *pixels = [NSMutableData dataWithLength:count*4];
        if (![self readTexture:target region:MTLRegionMake2D(0,0,target.width,target.height)
                          bytes:pixels.mutableBytes row:4*target.width]) return NO;
        const uint8_t *bgra = pixels.bytes;
        int lo=255,hi=0;
        for (NSUInteger k=0;k<count;k++) {
            lo=MIN(lo,bgra[k*4+2]);
            hi=MAX(hi,bgra[k*4+2]);
        }
        if (hi-lo>20) {
            g3RenderLog("Metal 4 texture readback: slot=%u pixels=%lu red range %d..%d",slot,(unsigned long)count,lo,hi);
            self.firstFrame = pixels;
            _verifiedImage = YES;
        }
    } else if (probeClear) {
        NSUInteger count = target.width*target.height;
        NSMutableData *pixels = [NSMutableData dataWithLength:count*4];
        if (![self readTexture:target region:MTLRegionMake2D(0,0,target.width,target.height)
                          bytes:pixels.mutableBytes row:4*target.width]) return NO;
        const uint32_t *bgra = pixels.bytes;
        for (NSUInteger k=0;k<count;k++) if (bgra[k]) {
            NSLog(@"Unwritten guest pixel %lu: %x",(unsigned long)k,bgra[k]);
            return NO;
        }
        _verifiedClear[slot] = YES;
        g3RenderLog("Metal 4 guest readback: slot=%u pixels=%lu BGRA=0",slot,(unsigned long)count);
    }
    return YES;
}

static void logComputeRequest(const G3Draw *draw,unsigned variant) {
    static _Atomic unsigned remaining=8;
    unsigned old=atomic_load(&remaining);
    while (old && !atomic_compare_exchange_weak(&remaining,&old,old-1)) {}
    if (old) {
        g3RenderLog("metal-compute-request cs=%016llx variant=%u",draw->cs,variant);
    }
}

static int drawGuest(void *context, unsigned slot, const G3Draw *draw) {
    @autoreleasepool {
        G3Screen *screen = (__bridge G3Screen *)context;
        NSError *error = nil;
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
        G3ScreenPacing *pacing=atomic_load_explicit(&screen->_pacing,memory_order_acquire);
        const BOOL traceWriter=pacing && screen->_displayRing && slot<16 &&
            !draw->cs && !draw->depth_sync && (!draw->context || (draw->context[0x8e]&draw->context[0x8f]&15));
        uint64_t writing=0;
        if (traceWriter) {
            writing=(atomic_fetch_add_explicit(&pacing->writeSerial,1,memory_order_relaxed)+1)<<1 | 1;
            atomic_store_explicit(&pacing->slotWriter[slot],writing,memory_order_release);
        }
#endif
#if G3_AIR_NATIVE_UI_TRACE
        if (!draw->cs && !draw->depth_sync)
            g3AirUiTraceDraw(draw,"stock_draw_requested",slot,slot<16 ? screen->_targets[slot] : nil,nil,NULL,0);
#endif
        BOOL ok = [screen drawGuest:draw slot:slot error:&error];
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
        // A registered writer has published its enqueue note by now.
        // Geometry can still be buffered; invalidate rather than infer it.
        // Do not publish a writer that raced slot replacement.
        if (writing && ok && !draw->context)
            atomic_compare_exchange_strong_explicit(&pacing->slotWriter[slot],&writing,writing&~1ull,
                                                    memory_order_release,memory_order_relaxed);
#endif
        if (ok && !draw->cs) G3_PHASE_COUNT(GPDraws,draw->postPrefix ? 2 : 1);
        if (!ok) {
            if (screen->_ps4ComputeEncoder) [screen finishPS4Compute];
#if G3_PLAY_ASPECT
            if (draw->context) {
                G3PlayExtent scene=screen->_scene;
                unsigned msaa=screen->_singleSample ? 1u : 2u;
                g3_render_indexed_scene(scene.width,scene.height,msaa);
                g3RenderLog("gnm-indexed-scene scene=%ux%u msaa=%ux guestDraw=%ux%u guestSamples=%u",
                            scene.width,scene.height,msaa,draw->width,draw->height,draw->color_samples);
            }
#endif
            // Host-side validation can reject a draw before Metal returns an NSError.
            char code[32]="none";
            if (error) snprintf(code,sizeof(code),"%ld",(long)error.code);
            g3RenderLog("metal-draw-failed code=%s vs=%016llx ps=%016llx cs=%016llx",
                        code,draw->vs,draw->ps,draw->cs);
            if (draw->cs && [error.domain isEqualToString:G3ComputeFunctionErrorDomain]) {
                bool wrong=error.code==G3ComputeWrongFunctionStage;
                g3_render_compute_failure(draw->cs,wrong);
                g3RenderLog("metal-compute-rejected cs=%016llx reason=%s",draw->cs,wrong ? "wrong-stage" : "missing-program");
            } else if (draw->cs && draw->shader) {
                g3_render_compute_rejection(draw->cs,G3ComputeDispatch);
            }
            NSLog(@"Metal 4 draw failed: %@",error);
        }
        return ok;
    }
}

static int finishGeometry(void *context,int wait) {
    @autoreleasepool {
        G3Screen *screen=(__bridge G3Screen *)context;
        NSError *error=nil;
#if G3_PLAY_ASPECT
        if (wait==G3_FRAME_START) {
            if (screen->_textureCapture) {
                if (![screen drainFor:G3Readback error:&error]) {
                    screen->_textureCapture=nil;
                    g3TraceFinish(G3TraceFailed);
                    NSLog(@"Metal texture capture drain failed: %@",error);
                    return NO;
                }
                [screen->_textureCapture exportAfterDrain];
                screen->_textureCapture=nil;
            }
            BOOL ok=[screen applySceneRequest:&error];
            if (ok) [screen beginTemporalScene];
            if (!ok) NSLog(@"Metal scene resize failed: %@",error);
            if (ok && atomic_load_explicit(&g3TraceActive,memory_order_relaxed) && g3TraceClaim())
                screen->_textureCapture=[G3TextureCapture new];
            return ok;
        }
#endif
        if (screen->_ps4ComputeEncoder) [screen finishPS4Compute];
        if (wait==G3_END_COMPUTE) return 1;
        G3Reason reason=wait==G3_END_PASS ? G3Barrier : wait==G3_SEAL ? G3Submit :
                        wait==G3_QUERY ? G3Query : wait==G3_PREDICATE ? G3Predicate :
                        wait==G3_WAIT_LABEL ? G3WaitMemory : wait==G3_DMA_WAIT ? G3DmaWait : G3Readback;
        BOOL ok=[screen finishGeometry:reason error:&error];
        if (ok && wait==G3_SEAL) ok=[screen->_replay submit:NO error:&error];
        else if (ok && wait!=G3_END_PASS) ok=[screen drainFor:reason error:&error];
        // Only a completed GNM job boundary starts a new allocator epoch.
        if (ok && (wait==G3_SEAL || wait==G3_QUERY)) {
            screen->_predicateCounts=nil;
            screen->_depthResolve.source=nil;
            [screen->_replay advanceFrame];
#if !defined(G3_IOS_FIRST_BATTLE)
            if (screen->_traceFetch && !(++screen->_profileJobs%60)) {
                G3Uniforms *u=&screen->_uniform;
                g3RenderLog("Metal 4 predicates at %u jobs: GPU %.1f CPU %.1f indirect draws %.1f per job",
                    screen->_profileJobs,screen->_gpuPredicates/60.,screen->_cpuPredicates/60.,screen->_indirectDraws/60.);
                screen->_gpuPredicates=screen->_cpuPredicates=screen->_indirectDraws=0;
                g3RenderLog("Metal 4 depth at %u jobs: %.2f resolves, %.2f reused, %.2f MiB plane writes avoided, %.1f tighter scissors per job",
                    screen->_profileJobs,screen->_depthPasses/60.,screen->_depthHits/60.,screen->_depthBytesAvoided/62914560.,screen->_tightScissors/60.);
                screen->_tightScissors=0;
                screen->_depthPasses=screen->_depthHits=screen->_depthBytesAvoided=0;
                if (screen->_transferPixels) {
                    g3RenderLog("Metal 4 transfer stages at %u jobs: %.0f pixels, %.3f ms setup, %.3f ms readback, %.2f pinned per job, native=%u unchanged=%u",
                        screen->_profileJobs,screen->_transferPixels/60.,screen->_transferSetupNS/6e7,
                        screen->_transferWriteNS/6e7,screen->_pinnedTransfers/60.,screen->_planeTransfers,screen->_planeMatches);
                    screen->_planeTransfers=screen->_planeMatches=0;
                    screen->_transferPixels=screen->_transferSetupNS=screen->_transferWriteNS=screen->_pinnedTransfers=0;
                }
#if TARGET_OS_OSX
                const NSUInteger allocation=screen->_device.currentAllocatedSize;
                screen->_texturePeakAllocated=MAX(screen->_texturePeakAllocated,allocation);
                printf("G3 texuse stats alloc=%llu minimal=%llu reuse=%llu upgrades=%llu copybytes=%llu aliases=%llu rejected=%llu device_alloc=%lu device_peak=%lu\n",
                    screen->_textureAllocated,screen->_textureMinimal,screen->_textureReused,
                    screen->_textureUpgrades,screen->_textureUpgradeBytes,screen->_textureUpgradeAliases,
                    screen->_textureUpgradeRejected,(unsigned long)allocation,(unsigned long)screen->_texturePeakAllocated);
                printf("Metal 4 uniform snapshots at %u jobs: %.1f reused, %.1f copied, %.2f MiB avoided per job\n",
                    screen->_profileJobs,u->hits/60.,u->misses/60.,u->avoided/62914560.);
                if (screen->_ps4CopyChain)
                    printf("G3 PS4 copy chain copies=%llu bytes=%llu\n",screen->_ps4CopyChains,screen->_ps4CopyChainBytes);
                if (screen->_ps4ComputePair)
                    printf("G3 PS4 compute pair first=%llu pairs=%llu rejected=%llu\n",
                           screen->_ps4ComputeFirst,screen->_ps4ComputePairs,screen->_ps4ComputeRejected);
#else
                g3_mobile_log("Metal 4 uniform snapshots at %u jobs: %.1f reused, %.1f copied, %.2f MiB avoided per job enabled=%d",
                    screen->_profileJobs,u->hits/60.,u->misses/60.,u->avoided/62914560.,screen->_useUniformSnapshots);
#endif
                u->hits=u->misses=u->avoided=0;
            }
#endif
        }
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        if (ok && wait==G3_SEAL && screen->_testUniformSnapshots && !(++screen->_profileJobs%60)) {
            G3Uniforms *u=&screen->_uniform;
            g3_mobile_log("first-battle-nx-uniform-snapshot jobs=%u hits=%llu misses=%llu avoided_bytes=%llu",
                screen->_profileJobs,(unsigned long long)u->hits,(unsigned long long)u->misses,(unsigned long long)u->avoided);
            u->hits=u->misses=u->avoided=0;
        }
#endif
        if (!ok) {
            g3RenderLog("metal-render-pass-failed reason=%u code=%ld",(unsigned)reason,(long)error.code);
            NSLog(@"Metal 4 render pass failed: %@", error);
        }
        return ok;
    }
}

static int queryGuest(void *context,uintptr_t address,int operation) {
    @autoreleasepool {
        G3Screen *screen=(__bridge G3Screen *)context;
        G3MetalReplay *replay=screen->_replay;
        NSError *error=nil;
        if (operation==G3_WAIT_WORD) {
            // Issue all prior stores, but only block the CP for a producer
            // of this word. The interrupt still follows the entire GPU queue.
            return [screen finishGeometry:G3WaitMemory error:&error] &&
                   [replay submit:NO reason:G3WaitMemory error:&error] &&
                   [replay waitLabel:address error:&error];
        }
        if (operation==G3_TRY_GPU_PREDICATE) {
            if (!replay.gpuPredicates) return 0;
            // The next draw is outside ZPASS and already needs a new pass.
            // Submit its completed producer before resolving the dependency.
            if (screen->_pass.visibility && ![screen finishGeometry:G3Query error:&error]) return -1;
            screen->_predicateCounts=[replay meshPredicate:address slot:&screen->_predicateSlot];
            if (screen->_traceFetch && screen->_predicateCounts) ++screen->_gpuPredicates;
            return screen->_predicateCounts!=nil;
        }
        if (operation==G3_TEST_PREDICATE) {
            if (screen->_traceFetch) ++screen->_cpuPredicates;
            BOOL seal=NO;
            if (![replay waitPredicate:address needsSeal:&seal error:&error]) return 0;
            if (!seal) return 1;
            return finishGeometry(context,G3_PREDICATE);
        }
        if (operation!=G3_ZPASS_EVENT || ![replay begin:&error]) return 0;
        G3Pass *pass=screen->_pass;
        unsigned first=pass.visibility ? pass->visibilityStart+pass->visibilityReported : 0;
        unsigned end=pass.visibility ? pass->visibilityStart+pass->visibilityUsed : 0;
        if (![replay visibility:pass.visibility from:first count:end-first event:address]) return 0;
        if (pass.visibility) pass->visibilityReported=pass->visibilityUsed;
        return 1;
    }
}

static int releaseGuest(void *context,G3Release event) {
    @autoreleasepool {
        G3Screen *screen=(__bridge G3Screen *)context;
        G3MetalReplay *replay=screen->_replay;
        NSError *error=nil;
        // PS4 Native AfterGpuImpl / FenceNeeds: associate non-interrupt
        // labels with the open generation. An unresolved wait, IB fetch,
        // readback or the end of this CP job always seals pending work.
        BOOL timestamp=!event.interrupt && (event.source==3 || event.source==4);
        G3Reason reason=event.interrupt ? G3Present : G3ReleaseLabel;
        if (!timestamp && ![screen finishGeometry:reason error:&error]) return 0;
        // Pending labels only order later PM4 work. The guest CPU sees
        // the actual write and interrupt from the ordered completion.
        g3_pending_label(event.address,event.value,event.source,1);
#if G3_TRACK_GUEST_EOP
        G3ObservedWriter origin=g3EopTraceEnabled && event.interrupt ? g3CaptureObserved(g3WorkerIngressJob()) : (G3ObservedWriter){0};
        G3_GRAPH(if (event.interrupt && origin.job && origin.slot<16) {
            fprintf(g3GraphFile,"eop %llu %u %llu\n",(unsigned long long)origin.job,origin.slot,(unsigned long long)origin.write);
            g3GraphImage("output",origin.slot,[screen scanout:origin.slot]);
        });
        G3EopSnapshots *pool=screen->_eopSnapshots;
        G3EopSnapshot *snap=nil;
#if defined(G3_HOST_EOP_PROBE)
        id<MTLBuffer> beforeCopy=nil,afterCopy=nil;
#endif
        if (pool && origin.job && origin.slot<16) {
            id<MTLTexture> source=[screen scanout:origin.slot];
            snap=[pool reserve:origin source:source];
            if (snap) {
                if (![replay begin:&error] || ![replay flushScanout:&error]) {
                    [pool complete:snap key:snap->writer.snapshot ok:NO];
                    return 0;
                }
                id<MTL4ComputeCommandEncoder> copy=[replay.commands computeCommandEncoder];
                if (!copy) { [pool complete:snap key:snap->writer.snapshot ok:NO]; return 0; }
                orderedCompute(copy);
                [replay.residency addAllocation:source];
                [replay.residency addAllocation:snap->image];
                [copy copyFromTexture:source toTexture:snap->image];
                [copy endEncoding];
                [replay encoded:@[source,snap->image]];
#if defined(G3_HOST_EOP_PROBE)
                // Full-byte oracle on the same native GPU submission, not a
                // comparison between nondeterministic gameplay replays.
                if (screen->_auditSnapshotPixels && !(origin.job%60)) {
                    NSUInteger row=source.width*4,size=row*source.height;
                    if (row%256) return 0;
                    beforeCopy=[screen.device newBufferWithLength:size options:MTLResourceStorageModeShared];
                    afterCopy=[screen.device newBufferWithLength:size options:MTLResourceStorageModeShared];
                    id<MTL4ComputeCommandEncoder> sample=[replay.commands computeCommandEncoder];
                    if (!sample || !beforeCopy || !afterCopy) return 0;
                    [replay.residency addAllocation:beforeCopy]; [replay.residency addAllocation:afterCopy];
                    orderedCompute(sample);
                    for (unsigned i=0;i<2;i++)
                        [sample copyFromTexture:i?snap->image:source sourceSlice:0 sourceLevel:0
                            sourceOrigin:MTLOriginMake(0,0,0) sourceSize:MTLSizeMake(source.width,source.height,1)
                            toBuffer:i?afterCopy:beforeCopy destinationOffset:0 destinationBytesPerRow:row
                            destinationBytesPerImage:size];
                    [sample endEncoding]; [replay encoded:@[source,snap->image,beforeCopy,afterCopy]];
                }
#endif
                snap->textured=(screen->_texturedSlots & (1u<<origin.slot))!=0;
                origin.snapshot=snap->writer.snapshot;
            }
        }
#endif
#if defined(G3_HOST_EOP_PROBE)
        uint64_t auditJob=screen->_auditSnapshotPixels ? g3WorkerIngressJob() : 0;
#endif
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
        extern uint64_t g3Air1680StockSignalEpoch(void);
        extern int g3Air1680PublishProvenStock(G3Release,uint64_t *,uint64_t);
        const uint64_t pinnedSignal=g3Air1680StockSignalEpoch();
        if (!pinnedSignal) return 0;
#endif
        G3LabelAction publish=^BOOL(uint64_t *physical){
#if G3_TRACK_GUEST_EOP
#if defined(G3_HOST_EOP_PROBE)
            if (beforeCopy) {
                BOOL same=beforeCopy.length==afterCopy.length && !memcmp(beforeCopy.contents,afterCopy.contents,beforeCopy.length);
                fprintf(stderr,"G3 EOP immutable-check job=%llu bytes=%lu equal=%d\n",
                    (unsigned long long)origin.job,(unsigned long)beforeCopy.length,same);
                if (!same) { [pool complete:snap key:origin.snapshot ok:NO]; return NO; }
            }
#endif
            // afterGPU runs on ordered successful Metal completion, not CP retirement.
            if (snap) [pool complete:snap key:origin.snapshot ok:YES];
            if (g3EopTraceEnabled && event.interrupt) g3EopPublishingWriter(origin);
#endif
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
            BOOL ok=g3Air1680PublishProvenStock(event,physical,pinnedSignal)!=0;
#else
            BOOL ok=gow3_ios_publish(event,physical)!=0;
#endif
#if defined(G3_HOST_EOP_PROBE)
            if (auditJob && !(auditJob%60) && !event.interrupt)
                fprintf(stderr,"G3 EOP completion job=%llu src=%u irq=%u wrote=%d ok=%d\n",
                    (unsigned long long)auditJob,event.source,event.interrupt,event.source!=0 && ok,ok);
#endif
#if G3_TRACK_GUEST_EOP
            if (g3EopTraceEnabled && event.interrupt) g3EopPublishingWriter((G3ObservedWriter){0});
#endif
            g3_pending_label(event.address,event.value,event.source,0);
            return ok;
        };
        BOOL deferred=timestamp;
        if (!event.interrupt && !screen->_strictWaits) deferred=YES;
        if ([replay afterGPU:publish defer:deferred reason:reason write:event.address
              bytes:!event.source ? 0 : event.source==1 ? 4 : 8 error:&error]) return 1;
        g3_pending_label(event.address,event.value,event.source,0);
        return 0;
    }
}

extern int runtime_memory_dma(uintptr_t,uintptr_t,uint32_t,void *,void (*)(void *,uint8_t *,const uint8_t *));
static int dmaGuest(void *context,G3Dma transfer) {
    @autoreleasepool {
        G3Screen *screen=(__bridge G3Screen *)context;
        G3MetalReplay *replay=screen->_replay;
        // PM4 drained before entering. Memory-only DMA cannot source or
        // partially overwrite CPU-stale private attachments.
        if ((!transfer.fill && ![replay backingCurrent:transfer.source bytes:transfer.size]) ||
            ![replay backingCurrent:transfer.destination bytes:transfer.size]) return 0;
        if (!runtime_memory_dma(transfer.destination,transfer.source,transfer.size,&transfer,g3ApplyDma)) return 0;
        [replay wrote:transfer.destination bytes:transfer.size];
        return 1;
    }
}

#if G3_AIR_WIDE_FIRST_RECT || G3_AIR_WIDE_1680_FIRST_DRAW || G3_AIR_NATIVE_43_FIRST_DRAW
static uint32_t airWideSentinelWord(size_t i) {
    return 0x81010101u | ((((uint32_t)i*0x9e3779b9u)>>8)&0x007efefeu);
}
static int airWideDrawStockRect(void *context,unsigned slot,const G3Draw *draw,unsigned width,unsigned height) {
    @autoreleasepool {
        G3Screen *screen=(__bridge G3Screen *)context;
        id<MTLTexture> target=screen->_targets[0];
        if (slot || !draw || !target || target.width!=width || target.height!=height ||
            target.sampleCount!=1 || target.storageMode!=MTLStorageModeShared ||
            target.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB || !screen->_commonColorLoad ||
            atomic_load(&screen->_initializedVideoColor)&1) return 0;
        NSString *vs=@"g3_2bde139b2d7fe5be_0",*ps=@"g3_2bde139bde4ef56e_0";
        if ([screen->_supplementNames containsObject:vs] || [screen->_supplementNames containsObject:ps] ||
            [screen->_guest newFunctionWithName:vs].functionType!=MTLFunctionTypeVertex ||
            [screen->_guest newFunctionWithName:ps].functionType!=MTLFunctionTypeFragment) return 0;
        const size_t count=width*height;
        NSMutableData *sentinel=[NSMutableData dataWithLength:count*4];
        NSMutableData *readback=[NSMutableData dataWithLength:count*4];
        if (!sentinel || !readback) return 0;
        uint32_t *initial=sentinel.mutableBytes,*pixels=readback.mutableBytes;
        for (size_t i=0;i<count;i++) initial[i]=airWideSentinelWord(i);
        const MTLRegion region=MTLRegionMake2D(0,0,width,height);
        [target replaceRegion:region mipmapLevel:0 withBytes:initial bytesPerRow:width*4];
        if (![screen readTexture:target region:region bytes:pixels row:width*4] ||
            memcmp(initial,pixels,count*4)) return 0;
        atomic_fetch_or(&screen->_initializedVideoColor,1);
        screen->_airWideSawStockPass=NO;
        screen->_airWideStrictLoad=YES;
        NSError *error=nil;
        BOOL queued=[screen drawGuest:draw slot:slot error:&error];
        screen->_airWideStrictLoad=NO;
        BOOL drained=[screen drain:&error];
        if (!queued || !drained || !screen->_airWideSawStockPass ||
            ![screen readTexture:target region:region bytes:pixels row:width*4]) return 0;
        size_t zero=0,unchanged=0;
        for (size_t i=0;i<count;i++) {
            zero+=(pixels[i]==0);
            unchanged+=(pixels[i]==initial[i]);
        }
        if (width==1680) fprintf(stderr,"AIR_1680_SENTINEL before=%zu after_zero=%zu unchanged=%zu other=%zu queued=1 drained=1 load=1 store=1\n",
                                  count,zero,unchanged,count-zero-unchanged);
        else if (height==960) fprintf(stderr,"AIR_NATIVE43_SENTINEL before=%zu after_zero=%zu unchanged=%zu other=%zu queued=1 drained=1 load=1 store=1\n",
                                       count,zero,unchanged,count-zero-unchanged);
        else printf("AIR_WIDE_SENTINEL before=%zu after_zero=%zu unchanged=%zu other=%zu queued=1 drained=1 load=1 store=1\n",
                    count,zero,unchanged,count-zero-unchanged);
        return zero==count && !unchanged;
    }
}
#if G3_AIR_WIDE_1680_FIRST_DRAW
static int airWide1680Draw(void *context,unsigned slot,const G3Draw *draw) {
    return airWideDrawStockRect(context,slot,draw,1680,720);
}
#endif
#if G3_AIR_NATIVE_43_FIRST_DRAW
static int airNative43Draw(void *context,unsigned slot,const G3Draw *draw) {
    return airWideDrawStockRect(context,slot,draw,1280,960);
}
#endif
#endif

#if G3_AIR_WIDE_FIRST_RECT
static int airWideDrawOnly(void *context,unsigned slot,const G3Draw *draw) {
    return airWideDrawStockRect(context,slot,draw,1560,720);
}
#if G3_AIR_WIDE_BLANK_PROOF
- (BOOL)airWideBlankProof:(NSError **)error {
    // A separate texture, not a registered guest target, UI surface or ring slot.
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                   width:1560 height:720 mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> output=[_device newTextureWithDescriptor:desc];
    id<MTL4CommandAllocator> allocator=[_device newCommandAllocator];
    id<MTL4CommandBuffer> commands=[_device newCommandBuffer];
    id<MTLResidencySet> resident=[_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!output || !allocator || !commands || !resident || output.storageMode!=MTLStorageModeShared ||
        output.sampleCount!=1 || output.width!=1560 || output.height!=720 || output.parentTexture ||
        _displayRing || output==_video) return NO;
    const size_t count=1560*720;
    NSMutableData *before=[NSMutableData dataWithLength:count*4];
    NSMutableData *readback=[NSMutableData dataWithLength:count*4];
    if (!before || !readback) return NO;
    uint32_t *pattern=before.mutableBytes,*pixel=readback.mutableBytes;
    for (size_t i=0;i<count;i++) pattern[i]=airWideSentinelWord(i);
    MTLRegion region=MTLRegionMake2D(0,0,1560,720);
    [output replaceRegion:region mipmapLevel:0 withBytes:pattern bytesPerRow:6240];
    if (![self readTexture:output region:region bytes:pixel row:6240] || memcmp(pattern,pixel,count*4)) return NO;
    MTLClearColor color=[MTL4RenderPassDescriptor new].colorAttachments[0].clearColor;
    if (color.red || color.green || color.blue || (color.alpha!=0 && color.alpha!=1)) return NO;
    const uint32_t expected=color.alpha==1 ? 0xff000000u:0;
    [resident addAllocation:output];
    [resident commit];
    [commands beginCommandBufferWithAllocator:allocator];
    [commands useResidencySet:resident];
    BOOL encoded=encodeVideoOutBlank(commands,output);
    [commands endCommandBuffer];
    if (!encoded || ![self submit:commands retaining:@[allocator,commands,resident,output] error:error] ||
        ![self readTexture:output region:region bytes:pixel row:6240]) return NO;
    size_t equal=0,unchanged=0;
    for (size_t i=0;i<count;i++) {equal+=pixel[i]==expected;unchanged+=pixel[i]==pattern[i];}
    fprintf(stderr,"AIR_WIDE_BLANK pixels=%zu equal=%zu unchanged=%zu alpha=%u gpu_complete=1 ack=0\n",
        count,equal,unchanged,(unsigned)(expected>>24));
    return equal==count && !unchanged;
}
#endif
- (G3Display)airWideOffscreenDisplay {
    return (G3Display){.context=(__bridge void *)self,.width=1560,.height=720,
        .resize=resizeOutput,.targets=registerTargets,.drawGuest=airWideDrawOnly};
}
#endif

#if TARGET_OS_OSX && G3_AIR_WIDE_1680_ADAPTER
- (G3Display)airWide1680MetadataDisplay {
    return (G3Display){.context=(__bridge void *)self,.width=1680,.height=720,
        .resize=resizeOutput,.targets=registerTargets,
#if G3_AIR_WIDE_1680_FIRST_DRAW
        .drawGuest=airWide1680Draw,
#endif
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
        .release=releaseGuest,
#endif
#if G3_AIR_NATIVE_REGISTERED_FLIP
        .flip=flip,
#endif
    };
}
- (BOOL)airWide1680AllocationProof {
    G3Display d=[self airWide1680MetadataDisplay];
    if (!d.context || !d.resize || !d.targets || d.drawGuest || d.flip || d.release ||
        d.flush || d.dma || d.query || _displayRing || _video) return NO;
    for (unsigned i=0;i<16;++i) if (_targets[i]) return NO;
    if (d.resize(d.context,d.width,d.height)!=G3_VIDEO_RESIZED || !_video ||
        _video.width!=1680 || _video.height!=720 || _video.sampleCount!=1 ||
        _video.pixelFormat!=MTLPixelFormatBGRA8Unorm) return NO;
    const G3BufferAttribute exact={.format=0x80000000,.width=1680,.height=720,.pitch=1792};
    G3BufferAttribute invalid=exact;
    invalid.format=0;
    if (d.targets(d.context,0,3,&invalid)) return NO;
    for (unsigned i=0;i<16;++i) if (_targets[i]) return NO;
    if (!d.targets(d.context,0,3,&exact)) return NO;
    for (unsigned i=0;i<3;++i) {
        id<MTLTexture> t=_targets[i];
        if (!t || t==_video || t.width!=1680 || t.height!=720 || t.sampleCount!=1 ||
            t.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB || t.parentTexture ||
            (t.usage&(MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead))!=
                      (MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead))
            return NO;
        for (unsigned j=0;j<i;++j) if (t==_targets[j]) return NO;
    }
    for (unsigned i=3;i<16;++i) if (_targets[i]) return NO;
    fprintf(stderr,"AIR_1680_TARGETS width=1680 height=720 guest_pitch=1792 stock_textures=3 present=0 draw=0 ack=0 guest=0\n");
    return YES;
}
#endif

#if TARGET_OS_OSX && G3_AIR_NATIVE_43_ADAPTER
- (G3Display)airNative43MetadataDisplay {
    return (G3Display){.context=(__bridge void *)self,.width=1280,.height=960,
        .resize=resizeOutput,.targets=registerTargets,
#if G3_AIR_NATIVE_43_FIRST_DRAW
        .drawGuest=airNative43Draw,
#endif
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
        .release=releaseGuest,
#endif
#if G3_AIR_NATIVE_REGISTERED_FLIP
        .flip=flip,
#endif
    };
}
#endif

#if G3_PLAY_ASPECT
- (G3PlayExtent)playExtent {
    const CGSize viewport=self.playViewport;
    return g3PlayExtent(720,viewport.width,viewport.height);
}
#endif

- (G3Display)display {
#if G3_PLAY_ASPECT
    const G3PlayExtent extent=self.playExtent;
    G3Display result={.context=(__bridge void *)self,.width=extent.width,.height=extent.height,
#elif G3_AIR_NATIVE_STOCK_FLOW
#if !TARGET_OS_OSX
#error independently sealed native Gaia flow is Mac diagnostic only
#endif
    G3Display result={.context=(__bridge void *)self,.width=G3_AIR_WIDE_WIDTH,.height=G3_AIR_WIDE_HEIGHT,
#elif G3_INTERNAL_540_LOCAL_PROOF
    G3Display result={.context=(__bridge void *)self,.width=960,.height=540,
#else
    G3Display result={.context=(__bridge void *)self,.width=1280,.height=720,
#endif
        .resize=resizeOutput,.targets=registerTargets,.drawGuest=drawGuest,.flip=flip,
        .flush=finishGeometry,.release=releaseGuest,.dma=dmaGuest,.query=queryGuest};
    result.delayedCopyPublication=_displayRing!=nil;
    result.sourceFPS=self.mobilePresentationFPSCap;
    result.checkedPairs=_checkedPairs.bytes;
    result.checkedPairCount=(unsigned)(_checkedPairs.length/sizeof(G3EmbeddedPair));
    return result;
}

- (instancetype)init {
    if ((self = [super init])) {
        _frameBuffering=YES;
#if G3_PLAY_ASPECT
        _playQuality=g3LaunchQuality();
        _displaySettings=g3DisplayDefaults();
#endif
#if TARGET_OS_OSX
        _refreshQueue=kqueue();
        if (_refreshQueue<0) return nil;
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
        atomic_init(&_pacing,NULL);
#endif
        _device = MTLCreateSystemDefaultDevice();
        if ([_device supportsFamily:MTLGPUFamilyMetal4]) {
#if TARGET_OS_OSX
            // The serial VideoOut producer and GNM flight retirement both
            // wait for these callbacks. Keep them off the default queue.
            _gameFeedback=dispatch_queue_create("org.gow3.metal4.game-feedback",
                dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL,QOS_CLASS_USER_INTERACTIVE,0));
            MTL4CommandQueueDescriptor *desc=[MTL4CommandQueueDescriptor new];
            desc.feedbackQueue=_gameFeedback;
            _queue=[_device newMTL4CommandQueueWithDescriptor:desc error:nil];
            desc.feedbackQueue=nil;
#else
            _queue=[_device newMTL4CommandQueue];
#endif
        }
    }
    return self;
}

- (void)observeStartupWarmup:(void (^)(NSUInteger, NSUInteger, NSUInteger))progress {
    [_pipelineCache observeStartupWarmup:progress];
}
#if TARGET_OS_OSX
- (void)cancelPipelinePreparation { [_pipelineCache cancelSpeculation]; }
#endif
#if TARGET_OS_IOS
- (void)observeStartupWarmup:(void (^)(NSUInteger, NSUInteger, NSUInteger))progress
             archiveProgress:(void (^)(NSUInteger, NSUInteger, NSUInteger))archiveProgress {
    [_pipelineCache observeStartupWarmup:progress archiveProgress:archiveProgress];
}

#endif

- (BOOL)prepare:(NSDictionary *)assets error:(NSError **)error {
#if G3_PLAY_ASPECT
    // Both prewarming and on-demand shader creation need the same policy.
    // The guest and the pipeline workers start after this launch snapshot.
    g3ActiveQuality=_playQuality;
#endif
    _renderReadbackProbe=g3_render_readback_enabled(getenv("G3_RENDER_READBACK_PROBE"));
    g3RenderLog("G3 startup CPU readback probes=%s",_renderReadbackProbe ? "on" : "off");
    _gpuTextureStorage=g3GPUTextureStorage(getenv("G3_PRIVATE_GPU_SURFACES"));
    fprintf(stderr,"G3 GPU texture storage=%s\n",_gpuTextureStorage==MTLStorageModePrivate ? "private" : "shared");
    BOOL colorDefault=NO, writerDefault=YES;
#if defined(GOW3_IOS_PLAY) && TARGET_OS_OSX
    colorDefault=YES;
#elif defined(GOW3_IOS_PLAY) && TARGET_OS_IOS && !defined(G3_IOS_FIRST_BATTLE)
    colorDefault=self.mobilePlayUsesSharedCore;
#endif
    _commonColorLoad=g3RenderSwitch("G3_COMMON_COLOR_LOAD",colorDefault);
    _particlePass=g3RenderSwitch("G3_PARTICLE_PASS",true);
    // Delaying a split may cost more queue overlap than it saves in
    // attachment traffic. Keep the experiment opt-in on both platforms.
    _shadowPass=g3RenderSwitch("G3_SHADOW_PASS",false);
    // Stock material sampling can vary across identical color replays.
    // Only depth-only meshes have a byte-exact stock comparison so far.
    _meshColor=g3RenderSwitch("G3_MESH_COLOR",false);
#if defined(G3_HOST_EOP_PROBE)
    const char *control=getenv("G3_FIXED_CONTROL");
    if (control && !strcmp(control,"fills")) _particlePass=NO;
    if (control && !strcmp(control,"shadow-pass")) _shadowPass=YES;
    if (control && !strcmp(control,"mesh-lod0")) _meshColor=YES;
#endif
    fprintf(stderr,"G3 color load policy %s\n",_commonColorLoad ? "common" : "legacy");
#if TARGET_OS_IOS
    // Presentation owns its ring independently of optional EOP diagnostics.
    if (self.mobilePlayUsesSharedCore || g3RenderFlag("G3_MAC_RING_EXPERIMENT")) self.orderedPresentationSink=YES;
#if G3_TRACK_GUEST_EOP
    writerDefault=self.mobilePlayUsesSharedCore;
#endif
#elif defined(G3_HOST_EOP_PROBE)
    writerDefault=self.orderedPresentationSink;
#endif
    const int writer=g3SwitchValue(getenv("G3_MAC_WRITER_EXPERIMENT"));
    _macWriterExperiment=writer<0 ? writerDefault : writer!=0;
    _forceWriterDrain=writer==0;
    fprintf(stderr,"G3 registered writer manual mode=%s\n",_forceWriterDrain ? "sync" : "auto");
#if G3_TRACK_GUEST_EOP
    _mobileDrainAudit=g3RenderFlag("G3_EOP_MOBILE_CONTROL");
#if defined(G3_HOST_EOP_PROBE)
    if (g3RenderFlag("G3_MAC_RING_EXPERIMENT")) self.orderedPresentationSink=YES;
    if (g3RenderFlag("G3_HOST_SINGLE_SINK")) self.orderedPresentationSink=NO;
#endif
    if (_macWriterExperiment || _mobileDrainAudit)
        fprintf(stderr,"G3 registered writer policy mac=%d control=%d\n",_macWriterExperiment,_mobileDrainAudit);
    const char *snapshotRequest=getenv("G3_EOP_SNAPSHOT");
    BOOL snapshots=snapshotRequest && !strcmp(snapshotRequest,"1");
    _eopVerbose=g3RenderFlag("G3_EOP_TRACE");
    g3ConfigureEopTrace(snapshots || _eopVerbose);
    if (snapshots && g3EopTraceEnabled) {
        _eopSnapshots=[G3EopSnapshots new];
        if (_eopSnapshots) self.orderedPresentationSink=YES;
#if defined(G3_HOST_EOP_PROBE)
        _auditSnapshotPixels=g3RenderFlag("G3_EOP_VALIDATE_PIXELS");
        _auditScanoutLive=g3RenderFlag("G3_EOP_COMPARE_LIVE");
#endif
    }
#endif
    if (!_queue) return NO;
    _catalog = _recipes = assets[@"recipes"];
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    _testUniformSnapshots=[NSProcessInfo.processInfo.arguments containsObject:@"--g3-first-battle-nx-ub-snap-v1"];
    g3_mobile_log("first-battle-nx-uniform-snapshot enabled=%u",(unsigned)_testUniformSnapshots);
#endif
#if TARGET_OS_IOS
    if (self.shaderPreparation) self.shaderPreparation(0,3);
#endif
    _auxLayouts=assets[@"auxLayouts"];
    _guest = library(_device, assets[@"library"], error);
#ifdef G3_IOS_FIRST_BATTLE
    // Both the compact ROM directory and signed iOS guest metadata were
    // validated by the mount. Resolve this exact pinned bank's _2 entry.
    id<MTLFunction> openingD2=[_guest newFunctionWithName:@"g3_3ea8243dc299f63d_2"];
    _testOpeningD2=([assets[@"battleMovieMask"] unsignedIntValue]&4u)!=0 &&
        [assets[@"testD2ShaderBank"] boolValue] && openingD2 && openingD2.functionType==MTLFunctionTypeFragment;
#endif
    if (!_guest || ![assets[@"programs"] count]) return NO;
    NSSet *names = [NSSet setWithArray:_guest.functionNames];
    for (NSDictionary *entry in assets[@"programs"]) {
        if (![names containsObject:entry[@"function"]]) return NO;
    }
#if TARGET_OS_IOS
    if (self.shaderPreparation) self.shaderPreparation(1,3);
#endif
    MTKTextureLoader *loader = [[MTKTextureLoader alloc] initWithDevice:_device];
#ifdef GOW3_IOS_PLAY
    NSData *cover = assets[@"art"];
    if (cover.length) {
        _texture = [loader newTextureWithData:cover options:@{MTKTextureLoaderOptionSRGB:@NO} error:nil];
    }
    if (!_texture) {
        // Some data-only packs omit the cover. Show a neutral launch surface.
        MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
            width:1 height:1 mipmapped:NO];
        desc.storageMode = MTLStorageModeShared;
        _texture = [_device newTextureWithDescriptor:desc];
        uint32_t color = 0xff0b0b0b;
        [_texture replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:&color bytesPerRow:4];
    }
#else
    _texture = [loader newTextureWithData:assets[@"art"]
                                options:@{MTKTextureLoaderOptionSRGB:@NO} error:error];
#endif
    if (!_texture) return NO;
    id<MTLLibrary> screen = library(_device, assets[@"display"], error);
    if (!screen) return NO;
#if TARGET_OS_IOS
    if (self.shaderPreparation) self.shaderPreparation(2,3);
#endif
    id<MTL4Compiler> compiler = [_device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:error];
    if (!compiler) return NO;
    _compiler = compiler;
#if G3_PLAY_ASPECT
    if (self.frameGeneration) {
        if (!self.orderedPresentationSink || !g3CanGenerate(self.mobilePresentationFPSCap)) return NO;
        _flowLibrary=g3FlowLibrary(_device,error);
        if (!_flowLibrary) return NO;
    }
#endif
    _replay=[[G3MetalReplay alloc] initWithDevice:_device queue:_queue error:error];
    if (!_replay) return NO;
#if G3_PLAY_ASPECT
    __weak G3Screen *resizeOwner=self;
    _replay.encodeScanout=^BOOL(id<MTLTexture> source,id<MTLTexture> output,NSError **failure) {
        return [resizeOwner resizeTexture:source into:output error:failure];
    };
#endif
#if defined(GOW3_IOS_PLAY)
    [_replay enableRecording];
#endif
    if (self.orderedPresentationSink) {
        G3PresentRing *ring=[G3PresentRing new];
        if (![ring open:_device error:error]) return NO;
        _displayRing=ring;
        NSLog(@"Metal 4: separate presentation queue with three VideoOut surfaces");
    }
    _textureApple5=[_device supportsFamily:MTLGPUFamilyApple5];
    _textureUsageTrace=getenv("G3_TEXTURE_USAGE_TRACE")!=NULL;
    const char *requestedTextureUsage=getenv("G3_TEXTURE_USAGE"), *textureReason;
#if TARGET_OS_OSX && defined(GOW3_IOS_PLAY)
    requestedTextureUsage=g3MacPlayTextureRequest(requestedTextureUsage);
#endif
    _textureUsageMode=g3TextureUsageModeFor(requestedTextureUsage,_textureApple5,&textureReason);
    printf("G3 texuse mode requested=%s actual=%s reason=%s apple5=%d\n",
        requestedTextureUsage ?: "legacy",g3TextureUsageName(_textureUsageMode),textureReason,_textureApple5);
    const uint64_t workingSet=_device.recommendedMaxWorkingSetSize;
    const G3RenderOptions options=g3ReadRenderOptions(workingSet);
    _strictWaits=options.strictWaits;
    _particleDepth=_particlePass && _commonColorLoad && !_strictWaits && !_renderReadbackProbe &&
        g3RenderSwitch("G3_FILL_PAIR",true) && !g3RenderFlag("G3_STRICT_BARRIERS") &&
        !_forceWriterDrain && g3RenderSwitch("G3_PARTICLE_DEPTH",true);
#if defined(G3_HOST_EOP_PROBE)
    if (control && strcmp(control,"particle-depth")) _particleDepth=NO;
#endif
    // Install switches once at startup, never via dispatch_once on the
    // indexed draw or material hit path when the experiments are disabled.
    _ps4IndexMemo=g3RenderFlag("G3_INDEX_RANGE_MEMO");
    _ps4IndexStats=g3RenderFlag("G3_INDEX_RANGE_STATS");
    _ps4DetileGPU=g3RenderFlag("G3_MATERIAL_GPU_DETILE");
    _ps4DetileStats=g3RenderFlag("G3_MATERIAL_DETILE_STATS");
    _ps4CopyChain=g3RenderFlag("G3_PS4_COPY_CHAIN");
    if (_ps4CopyChain) puts("G3 PS4 copy chain enabled=1");
    _ps4ComputePair=g3RenderFlag("G3_PS4_COMPUTE_PAIR");
    if (_ps4ComputePair) puts("G3 PS4 compute pair enabled=1");
    _traceFetch=options.profile;
#if TARGET_OS_IOS
    g3HitchEnable(_traceFetch);
#endif
    if (g3SwitchValue(getenv("G3_MATERIAL_GROUPS"))==1 && !_materialGroups) {
        _materialGroups=calloc(1,sizeof(*_materialGroups));
        if (!_materialGroups) return NO;
    }
    _useUniformSnapshots=options.uniformSnapshots;
    const char *uniformSource=options.uniformRequested ? "request" :
                              G3PlayReplayDefaults ? "play" : "device-budget";
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    if (_testUniformSnapshots) {
        _useUniformSnapshots=YES;
        uniformSource="b15-control";
    }
#endif
    printf("G3 shared config uniform=%d working_set=%llu uniform_source=%s\n",
           _useUniformSnapshots,(unsigned long long)workingSet,uniformSource);
    // nxnative dbnd_hw. The fixed-function test is unavailable before Apple10.
    _boundsSupported=[_device supportsFamily:MTLGPUFamilyApple10];
    _replay.onFailure=^(NSError *failure) {
        (void)failure;
        g3_submit_failed();
        gow3_ios_post_stop("Metal 4 queue feedback error");
    };
    nvn_hm_init(&_depthStates,4*sizeof(uint32_t));
    G3PsoLibraries *prebakedLibraries=nil;
    NSData *supplementData=nil;
#ifdef GOW3_IOS_PLAY
    NSDictionary *prebake=assets[@"prebake"];
    if (prebake.count) {
        NSFileHandle *file=prebake[@"file"];
        NSData *indexHash=prebake[@"indexHash"];
        const uint8_t *expected=indexHash.length==32 ? indexHash.bytes : NULL;
        _liveShaders=g3LiveCreate();
        if (!file || !expected || !g3LivePrebake(_liveShaders,file.fileDescriptor,
            [prebake[@"offset"] unsignedLongLongValue],[prebake[@"length"] unsignedLongLongValue],expected)) {
            NSLog(@"Invalid Metal 4 prebake index");
            return NO;
        }
        _computeShaders=g3ComputeCreate();
        if (!_computeShaders || !g3ComputePrebake(_computeShaders,file.fileDescriptor,
            [prebake[@"offset"] unsignedLongLongValue],[prebake[@"length"] unsignedLongLongValue],expected)) {
            NSLog(@"Invalid Metal 4 compute prebake index");
            return NO;
        }
        prebakedLibraries=[[G3PsoLibraries alloc] initWithFile:file];
        g3VisitPrebakedLibraries(_computeShaders,(__bridge void *)prebakedLibraries,g3IndexLibrary);
    }
    NSData *packed=assets[@"native"];
    if (!packed.length) return NO;
    NSDictionary *extra=[NSPropertyListSerialization propertyListWithData:packed options:0 format:nil error:error];
    if (![extra isKindOfClass:NSDictionary.class] || ![extra[@"library"] isKindOfClass:NSData.class] ||
        ![extra[@"variants"] isKindOfClass:NSDictionary.class] || ![extra[@"fetches"] isKindOfClass:NSDictionary.class] ||
        ![extra[@"layouts"] isKindOfClass:NSDictionary.class]) return NO;
    supplementData=extra[@"library"];
    _supplement=library(_device,supplementData,error);
    if (!_supplement) return NO;
#if TARGET_OS_IOS
    if (self.shaderPreparation) self.shaderPreparation(3,3);
#endif
    _variants=extra[@"variants"];
    NSDictionary *bindings=assets[@"resourceBindings"];
    NSMutableDictionary *fetches=[extra[@"fetches"] mutableCopy];
    [fetches addEntriesFromDictionary:bindings[@"fetches"]];
    _fetches=fetches;
    _supplementNames=[NSSet setWithArray:_supplement.functionNames];
    NSMutableDictionary *records=[_catalog mutableCopy];
    [records addEntriesFromDictionary:extra[@"layouts"]];
    // Only the indexed adapter consumes these recipes. Direct passes keep
    // their original fixed bindings and exports. The geometry resolver reads
    // the actual GCN code and state for incompatible indexed recipes.
    NSDictionary *routes=extra[@"routes"];
    if (routes) {
        if (![routes isKindOfClass:NSDictionary.class] || !prebake.count ||
            ![routes[@"version"] isEqual:@1] || ![routes[@"checked"] isKindOfClass:NSArray.class] ||
            ![routes[@"pairs"] isKindOfClass:NSData.class]) return NO;
        _checkedPairs=routes[@"pairs"];
        if (_checkedPairs.length%sizeof(G3EmbeddedPair) || _checkedPairs.length>4096*sizeof(G3EmbeddedPair)) return NO;
        for (id name in routes[@"checked"]) {
            if (![name isKindOfClass:NSString.class] || !records[name]) return NO;
            [records removeObjectForKey:name];
        }
    }
    // Keep checked routes inactive. A supplement layout belongs to its
    // selected function, even when a guest function has the same name.
    NSSet *live=[NSSet setWithArray:bindings[@"live"] ?: @[]];
    for (NSString *name in _catalog) {
        if (!records[name] || extra[@"layouts"][name]) continue;
        NSData *plan=bindings[@"layouts"][name];
        if ([live containsObject:name]) {
            if (plan) return NO;
            [records removeObjectForKey:name];
        } else {
            if (![plan isKindOfClass:NSData.class] || plan.length<16 || memcmp(plan.bytes,"G3L2",4)) return NO;
            records[name]=plan;
        }
    }
    _recipes=records;
#endif
    _pipelineCache=[[G3MetalPipelines alloc] initWithDevice:_device compiler:_compiler
        guest:_guest supplement:_supplement guestData:assets[@"library"] supplementData:supplementData
        caches:nil documents:nil liveImageDigest:assets[@"pairedShaderIdentity"]
        seedData:assets[@"psoSeed"] shaderID:assets[@"psoShaderID"] prebaked:prebakedLibraries];
    if (!_pipelineCache) return NO;
    G3MetalReplay *replay=_replay;
    _pipelineCache.beforeDemandWait=^{ [replay publishBeforePipelineWait]; };
#ifdef GOW3_IOS_PLAY
    if (_pipelineCache.acceptsLiveVariants) {
        if (!_liveShaders) _liveShaders=g3LiveCreate();
        g3LiveRecordCaching(_liveShaders,true);
        for (NSData *record in _pipelineCache.acceptedLiveVariantRecords)
            g3LiveAddRecord(_liveShaders,record.bytes,record.length);
    }
#endif
#if TARGET_OS_IOS
    self.pipelineCacheForFlush=_pipelineCache;
#endif
    g3PsoResidentInit(&_postPipelines,sizeof(G3PostKey),G3PsoResidentLimit);
    nvn_hm_init(&_programs,sizeof(uint64_t));
    _layoutPlans=calloc(_recipes.count,sizeof(*_layoutPlans));
    if (_recipes.count && !_layoutPlans) return NO;
    NSUInteger planned=0;
    NSSet *guestExports=[NSSet setWithArray:_guest.functionNames];
    for (NSString *name in _recipes) {
        unsigned long long program;
        unsigned k;
        int end=0;
        if (sscanf(name.UTF8String,"g3_%16llx_%u%n",&program,&k,&end)!=2 ||
            k>=32 || end!=(int)name.length ||
            ![name isEqualToString:[NSString stringWithFormat:@"g3_%016llx_%u",program,k]]) continue;
        G3ShaderRecord *record=nvn_hm_get(&_programs,&program);
        if (!record) {
            record=calloc(1,sizeof(*record));
            if (!record) return NO;
            nvn_hm_put(&_programs,&program,record);
        }
        record->name[k]=name;
        record->recipe[k]=_recipes[name];
        NSData *fetch=_fetches[name];
        if (fetch) {
            const uint8_t *bytes=fetch.bytes;
            if (fetch.length<5 || memcmp(bytes,"G3V1",4) || bytes[4]>12 || fetch.length!=5+9*bytes[4]) return NO;
            record->fetch[k]=bytes; // immutable bytes retained by _fetches
        }
        record->clip[k]=[_supplementNames member:[@"clip_" stringByAppendingString:name]];
        // A stale recipe can survive the loss of a linked function. Such a
        // row must take the same first-use path as a missing program.
        NSString *alias=_variants[name];
        if (!record->clip[k] && ![guestExports containsObject:alias ?: name] &&
            (alias || ![_supplementNames containsObject:name])) record->recipe[k]=nil;
        if (record->recipe[k] && g3CompileLayout(record->recipe[k],program,&_layoutPlans[planned]))
            record->layout[k]=&_layoutPlans[planned++];
    }
    // Recipe iteration order is unspecified. Compare only linked variants
    // after all of their plans, including variant zero, are available.
    for (uint32_t i=0;i<_programs.cap;i++) {
        G3ShaderRecord *record=_programs.vals[i];
        if (!record || !record->layout[0]) continue;
        for (unsigned k=1;k<32;k++)
            if (g3SameLayoutReads(record->layout[0],record->layout[k]))
                record->sameVertexReads|=1u<<k;
    }
    g3PsoResidentInit(&_drawPipelines,sizeof(G3PipelineKey),G3PsoResidentLimit);
    _drawLiveKeys=[NSMutableDictionary dictionary];
    g3SurfaceMapReset(&_surfaceMap);
    g3TwoSampleReset(&_twoSampleSurfaces);
    _resolved = [NSMutableDictionary dictionary];
    if (_textureUsageMode==G3TextureAdaptive) {
        _resolvedSources=[NSMapTable strongToWeakObjectsMapTable];
        _resolvedEpochs=[NSMutableDictionary dictionary];
    }
    _stencilAddresses = [NSMutableDictionary dictionary];
    MTL4ComputePipelineDescriptor *compute = [MTL4ComputePipelineDescriptor new];
#ifdef GOW3_IOS_PLAY
#if G3_PLAY_ASPECT
    _singleSample=_playQuality.singleSample;
    g3LiveSingleSample(_liveShaders,_singleSample);
    const bool *fx=_playQuality.enabled;
    g3RenderLog("G3 Play quality msaa=%u shadows=%d ssao=%d motion_blur=%d dof=%d bloom=%d soft_particles=%d reduce_textures=%d camera_shake_percent=%u",
                _singleSample ? 1u : 2u,fx[G3Shadows],fx[G3SSAO],fx[G3MotionBlur],
                fx[G3DepthOfField],fx[G3Bloom],fx[G3SoftParticles],fx[G3ReduceTextures],_playQuality.cameraShakePercent);
#else
    const char *single=getenv("GOW3_NO_MSAA");
    const BOOL pinnedTwoSample=
#ifdef G3_IOS_FIRST_BATTLE
        YES;
#else
        NO;
#endif
    _singleSample=g3OneSampleRequested(single,pinnedTwoSample);
    if (pinnedTwoSample && g3SwitchValue(single)==1)
        g3RenderLog("G3 single-sample request ignored by pinned 2x first-battle diagnostic");
#endif
    g3RenderLog("G3 guest 2x surfaces use %u host samples",_singleSample ? 1u : 2u);
#endif
    compute.computeFunctionDescriptor = _singleSample ? function(_supplement,@"g3_read_depth_single") :
                                                       function(screen,@"g3_read_depth");
    _resolve = [compiler newComputePipelineStateWithDescriptor:compute compilerTaskOptions:nil error:error];
    if (!_resolve) return NO;
#if G3_PLAY_ASPECT
    unsigned long depthSize=0;
    const void *depthBytes=getsectiondata(&_mh_execute_header,"__TEXT","__g3depth",&depthSize);
    if (!depthBytes || !depthSize) return NO;
    id<MTLLibrary> depthLibrary=library(_device,[NSData dataWithBytes:depthBytes length:depthSize],error);
    if (!depthLibrary) return NO;
    _temporalLibrary=depthLibrary;
    G3DisplaySettings display=self.displaySettings;
    const unsigned *color=display.value;
    g3RenderLog("G3 Play color shadow_boost=%u gamma_percent=%u contrast_percent=%u saturation_percent=%u",
                color[G3ShadowBoost],color[G3Gamma],color[G3Contrast],color[G3Saturation]);
    compute.computeFunctionDescriptor=function(depthLibrary,_singleSample ? @"g3_depth_only_single" : @"g3_depth_only_msaa");
    _resolveDepthOnly=[compiler newComputePipelineStateWithDescriptor:compute compilerTaskOptions:nil error:error];
    if (!_resolveDepthOnly) return NO;
#if TARGET_OS_OSX && G3_PLAY_ASPECT
    // G3_FRAMEGEN_MODE=metalfx uses Apple's interpolator, flow the older block matcher.
    const char *mode=getenv("G3_FRAMEGEN_MODE");
    if (self.frameGeneration && !(mode && !strcmp(mode,"flow")) && [MTLFXFrameInterpolatorDescriptor supportsMetal4FX:_device]) {
        NSArray *names=@[@"g3_game_motion_depth",@"g3_game_motion_color",@"g3_motion_pin"];
        const BOOL own=!(mode && !strcmp(mode,"metalfx"));
        if (own) names=[names arrayByAddingObjectsFromArray:@[@"g3_mid_clear",@"g3_mid_mark",@"g3_mid_fill"]];
        id<MTLComputePipelineState> made[6]={nil};
        for (unsigned i=0;i<names.count;++i) {
            compute.computeFunctionDescriptor=function(depthLibrary,names[i]);
            made[i]=[compiler newComputePipelineStateWithDescriptor:compute compilerTaskOptions:nil error:error];
            if (!made[i]) return NO;
        }
        _gameMotionDepth=made[0]; _gameMotionColor=made[1]; _motionPin=made[2];
        if (own) _middle=@[made[3],made[4],made[5]];
    }
#endif
    if (g3RenderSwitch("G3_EXPOSURE_TAIL",true)) {
        compute.computeFunctionDescriptor=function(depthLibrary,@"g3_exposure_tail");
        _exposureTail=[compiler newComputePipelineStateWithDescriptor:compute compilerTaskOptions:nil error:error];
        if (!_exposureTail || _exposureTail.maxTotalThreadsPerThreadgroup<72) return NO;
    }
    if (!_strictWaits && g3RenderSwitch("G3_GPU_PREDICATES",true)) {
        compute.computeFunctionDescriptor=function(depthLibrary,@"g3_predicate_indexed");
        _predicatePipeline=[compiler newComputePipelineStateWithDescriptor:compute compilerTaskOptions:nil error:error];
        if (!_predicatePipeline) return NO;
        _replay.gpuPredicates=YES;
    }
#endif
#ifdef GOW3_IOS_PLAY
#if G3_PLAY_ASPECT
    compute.computeFunctionDescriptor=function(depthLibrary,@"g3_video_color");
#else
    compute.computeFunctionDescriptor=function(_supplement,@"g3_video_gamma");
#endif
    _gamma=[compiler newComputePipelineStateWithDescriptor:compute compilerTaskOptions:nil error:error];
    if (!_gamma) return NO;
#endif
    MTL4RenderPipelineDescriptor *desc = [MTL4RenderPipelineDescriptor new];
    desc.vertexFunctionDescriptor = function(screen, @"g3_screen_vertex");
    desc.fragmentFunctionDescriptor = function(screen, @"g3_screen_fragment");
    desc.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
    desc.inputPrimitiveTopology = MTLPrimitiveTopologyClassTriangle;
    _pipeline = [compiler newRenderPipelineStateWithDescriptor:desc compilerTaskOptions:nil error:error];
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    // Only successful game preparation publishes the observer. Retries before
    // this point may change pre-play settings without exposing partial state.
    if (_pipeline && _traceFetch && _displayRing && !_pacing) [self startPacingObservation];
#endif
    return _pipeline != nil;
}

// The callback reports a real display time, not a GPU completion or a flip.
// Serialize updates because Metal may deliver presentation callbacks on
// different threads. A zero time is not a confirmed presentation.
- (void)recordPresentedTime:(CFTimeInterval)time {
#if TARGET_OS_OSX && defined(GOW3_IOS_PLAY)
    extern void g3_host_presented(double);
    g3_host_presented(time);
#endif
    @synchronized (self) {
        ++_presentCallbacks;
        if (time > 0 && isfinite(time)) {
            ++_shownTotal;
            ++_shownWindow;
            if (!_firstShown || time < _firstShown) _firstShown = time;
            if (time > _lastShown) _lastShown = time;
        } else ++_notShownTotal;
        if (_presentCallbacks == 60) {
            if (_shownWindow > 1 && _lastShown > _firstShown) {
                double fps = (_shownWindow - 1) / (_lastShown - _firstShown);
                NSLog(@"Metal 4 display: %llu presented, %llu not confirmed; last 60 callbacks: %llu presented, %.2f presented FPS",
                      (unsigned long long)_shownTotal, (unsigned long long)_notShownTotal,
                      (unsigned long long)_shownWindow, fps);
            } else {
                NSLog(@"Metal 4 display: %llu presented, %llu not confirmed; last 60 callbacks: %llu presented, FPS unavailable",
                      (unsigned long long)_shownTotal, (unsigned long long)_notShownTotal,
                      (unsigned long long)_shownWindow);
            }
            _shownWindow = _presentCallbacks = 0;
            _firstShown = _lastShown = 0;
        }
    }
}

// Each on-demand draw owns its allocator, bindings and residency set until
// the queue returns feedback. Rotation can submit another draw in flight.
- (BOOL)render:(id<MTLTexture>)target drawable:(id<CAMetalDrawable>)drawable
    completion:(void (^)(NSError *))completion error:(NSError **)error {
    if (_displayRing && self.showVideo) {
        @synchronized(_displayRing) {
            return [self renderSource:drawable ? _displayRing.current : _displayRing->publishedRaw target:target drawable:drawable completion:completion retire:nil accepted:NULL error:error];
        }
    }
    id<MTLTexture> source = self.showVideo ? _video : _texture;
    return [self renderSource:source target:target drawable:drawable completion:completion retire:nil accepted:NULL error:error];
}

- (BOOL)renderSource:(id<MTLTexture>)source target:(id<MTLTexture>)target drawable:(id<CAMetalDrawable>)drawable
    completion:(void (^)(NSError *))completion retire:(void (^)(void))retire accepted:(BOOL *)accepted error:(NSError **)error {
    return [self renderSource:source target:target drawable:drawable completion:completion
                        retire:retire accepted:accepted plan:nil error:error];
}
- (BOOL)renderSource:(id<MTLTexture>)source target:(id<MTLTexture>)target drawable:(id<CAMetalDrawable>)drawable
    completion:(void (^)(NSError *))completion retire:(void (^)(void))retire accepted:(BOOL *)accepted
    plan:(G3FGPresent *)plan error:(NSError **)error {
    if (!_pipeline || !source || !target.width || !target.height) return NO;
    BOOL ringRead=(!plan || !drawable) && _displayRing && self.showVideo;
    // Selection and commit share the ring monitor. A drawable can sample
    // the previous snapshot while readback and interpolation use the latest.
    uint64_t ticket=ringRead ? _displayRing->picture : 0;
    if (ringRead && source!=_displayRing.current && source!=_displayRing->publishedRaw) {
        ticket=[_displayRing nextPicture:YES];
        if (source!=[_displayRing textureForPicture:ticket]) return NO;
    }
    double presentAt=0;
    uint64_t sourcePicture=0;
    void (^shownCallback)(double)=nil;
#if G3_PLAY_ASPECT
    if (plan) {
        presentAt=plan.at;
        sourcePicture=plan.picture;
        shownCallback=plan.shown;
    }
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    // The render: caller holds the ring monitor while selecting and encoding.
    // Keep this exact ring generation with its drawable even if newer copies publish.
    const BOOL pacingDisplay=_pacing && drawable && self.showVideo && _displayRing;
    const uint64_t pacingPicture=pacingDisplay ? (plan ? sourcePicture : ticket) : 0;
#endif
    float aspect = ((float)target.width / target.height) * (float)source.height / source.width;
#if G3_PLAY_ASPECT
    // Play projects into the complete registered surface. Its storage size
    // no longer describes the camera or the output view after a live switch.
    if (self.showVideo || plan || !drawable) aspect=1;
#endif
    BOOL direct=NO;
    id<MTLTexture> sampled=source;
#if G3_PLAY_ASPECT
    id<MTL4FXSpatialScaler> fx=nil;
    if (drawable && (plan || self.showVideo)) {
        id<MTL4FXSpatialScaler> cached=plan ? plan.owner->scaler : _spatialScaler;
        BOOL hybrid=plan && plan.owner->spatial && plan.owner->temporal;
        BOOL spatial=plan ? plan.owner->spatial : self.upscaleMode==G3UpscaleSpatial;
        if (!plan && _displayRing) {
            G3Picture *slot=&_displayRing->g_pring[ticket%3];
            if (slot->enhanced==source) hybrid=spatial=slot->spatialAfterTemporal;
        }
        G3PlayExtent size=spatial ?
            g3SpatialExtent(source.width,source.height,target.width,target.height) : (G3PlayExtent){0};
        // Rounding or a custom scene aspect can make the second step
        // wider but no taller. The hybrid threshold is width-only.
        if (hybrid && target.width>source.width && !size.width)
            size=(G3PlayExtent){(unsigned)target.width,MAX((unsigned)source.height+1,
                  (unsigned)round((double)source.height*target.width/source.width))};
        if (size.width) {
            fx=g3SpatialScaler(cached,_compiler,source,size,error);
            if (!fx) return NO;
            if (fx!=cached)
                g3RenderLog("Metal 4 MetalFX spatial %lux%lu -> %ux%u",(unsigned long)source.width,
                            (unsigned long)source.height,size.width,size.height);
            // A 1:1 display triangle just reads and writes the very same
            // pixels. For a writable, opaque drawable MetalFX can produce
            // those pixels in place. Keep the triangle for any aspect fit.
            direct=!target.framebufferOnly && drawable.layer.opaque && aspect==1.f &&
                   fx.outputWidth==target.width && fx.outputHeight==target.height &&
                   fx.outputTextureFormat==target.pixelFormat &&
                   (target.usage & fx.outputTextureUsage)==fx.outputTextureUsage;
            if (fx!=cached) g3RenderLog("MetalFX drawable direct=%d opaque=%d size=%lux%lu usage=%lu required=%lu",direct,
                drawable.layer.opaque,(unsigned long)target.width,(unsigned long)target.height,
                (unsigned long)target.usage,(unsigned long)fx.outputTextureUsage);
            sampled=fx.outputTexture;
        } else if (cached) {
            g3RenderLog("Metal 4 output linear %lux%lu -> %lux%lu",(unsigned long)source.width,
                (unsigned long)source.height,(unsigned long)target.width,(unsigned long)target.height);
        }
        if (plan) plan.owner->scaler=fx;
        else _spatialScaler=fx;
    }
#endif

#if G3_PLAY_ASPECT
    G3PresentSlot *slot=direct && plan && g3RenderSwitch("G3_REUSE_PRESENT",false) ? g3TakePresentSlot(_device,source) : nil;
#else
    id slot=nil;
#endif
    id<MTLResidencySet> resources=nil;
#if G3_PLAY_ASPECT
    resources=slot ? slot->resident : nil;
#endif
    if (!slot) resources = [_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!resources) return NO;
    id<MTLBuffer> uv=nil;
    id<MTL4ArgumentTable> table=nil;
    if (!direct) {
        float crop[] = {fminf(1,aspect), fminf(1,1/aspect)};
        uv = [_device newBufferWithBytes:crop length:sizeof(crop) options:MTLResourceStorageModeShared];
        if (!uv) return NO;
        MTL4ArgumentTableDescriptor *layout = [MTL4ArgumentTableDescriptor new];
        layout.maxBufferBindCount = 1;
        layout.maxTextureBindCount = 1;
        table = [_device newArgumentTableWithDescriptor:layout error:error];
        if (!table) return NO;
        [table setAddress:uv.gpuAddress atIndex:0];
        [table setTexture:sampled.gpuResourceID atIndex:0];
        [resources addAllocation:uv];
        if (sampled!=source) [resources addAllocation:sampled];
    }
    id<MTL4CommandAllocator> allocator=nil;
    id<MTL4CommandBuffer> commands=nil;
#if G3_PLAY_ASPECT
    if (slot) { allocator=slot->allocator; commands=slot->commands; }
#endif
    if (!slot) {
        [resources addAllocation:source];
        if (!drawable) [resources addAllocation:target];
        [resources commit];
        allocator = [_device newCommandAllocator];
        commands = [_device newCommandBuffer];
    }
    if (!allocator || !commands || (drawable && !drawable.layer.residencySet)) return NO;
    [commands beginCommandBufferWithAllocator:allocator];
    [commands useResidencySet:resources];
    if (drawable) [commands useResidencySet:drawable.layer.residencySet];
#if G3_PLAY_ASPECT
    if (fx) {
        fx.colorTexture=source;
        if (direct) fx.outputTexture=target;
        [fx encodeToCommandBuffer:commands];
        // Never keep a drawable in the cached scaler across frames.
        if (direct) fx.outputTexture=sampled;
    }
#endif
    if (!direct) {
        MTL4RenderPassDescriptor *pass = [MTL4RenderPassDescriptor new];
        pass.colorAttachments[0].texture = target;
        pass.colorAttachments[0].loadAction = MTLLoadActionDontCare;
        pass.colorAttachments[0].storeAction = MTLStoreActionStore;
        id<MTL4RenderCommandEncoder> encoder = [commands renderCommandEncoderWithDescriptor:pass];
        if (!encoder) {
            [commands endCommandBuffer];
            return NO;
        }
        orderedRender(encoder);
        [encoder setRenderPipelineState:_pipeline];
        [encoder setArgumentTable:table atStages:MTLRenderStageVertex | MTLRenderStageFragment];
        [encoder setViewport:(MTLViewport){0, 0, target.width, target.height, 0, 1}];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
#if G3_PLAY_ASPECT
        // orderedRender made the scaler's writes visible to this read. Finish
        // sampling before the next frame on this queue reuses its private output.
        if (fx) [encoder barrierAfterStages:MTLStageFragment beforeQueueStages:MTLStageAll
                          visibilityOptions:MTL4VisibilityOptionDevice];
#endif
        [encoder endEncoding];
    }
    MTL4CommitOptions *options = [MTL4CommitOptions new];
#if TARGET_OS_OSX && G3_PLAY_ASPECT
    // Host-only, opt-in readback before the drawable is released to the compositor.
    extern void g3_host_check_scale(id<MTL4CommandBuffer>,MTL4CommitOptions *,
        id<MTL4FXSpatialScaler>,id<MTLTexture>,BOOL) __attribute__((weak_import));
    if (direct && plan && g3_host_check_scale)
        g3_host_check_scale(commands,options,fx,target,sourcePicture==0);
#endif
    [commands endCommandBuffer];

    NSArray *inFlight = direct ? @[allocator, commands, resources, source, target] :
        @[allocator, commands, table, resources, uv, source, target, _pipeline];
#if G3_PLAY_ASPECT
    if (fx) inFlight=[inFlight arrayByAddingObject:fx];
#endif
    __block uint64_t generation=0;
#if TARGET_OS_IOS
    BOOL presenting=drawable!=nil;
#endif
#if G3_NX_AGGREGATES
    BOOL gamePresent=drawable!=nil && self.showVideo;
#endif
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        (void)inFlight;
#if G3_PLAY_ASPECT
        if (slot) g3ReturnPresentSlot(slot);
#endif
        if (retire) retire(); // even if a scene transition suppresses the app completion below
#if G3_NX_AGGREGATES
        if (gamePresent && !feedback.error && feedback.GPUStartTime>0)
            g3NxPresentGPU(feedback.GPUEndTime-feedback.GPUStartTime);
#endif
#if TARGET_OS_IOS
        // A rejected *presentation-only* blit can be discarded across a
        // confirmed scene transition. Never pardon a guest draw/fence failure.
        NSError *failure=feedback.error;
        if (presenting && failure.code==MTLCommandBufferErrorNotPermitted &&
            [failure.domain isEqualToString:MTLCommandBufferErrorDomain] &&
            generation!=g3_mobile_state().generation) {
            g3_mobile_log("drawable-skipped-after-pause code=%ld",(long)failure.code);
            return;
        }
        if (failure) g3_mobile_log("drawable-feedback-error code=%ld",(long)failure.code);
#endif
        completion(feedback.error);
    }];
    id<MTL4CommandQueue> queue=_queue;
    if (ringRead) queue=_displayRing->g_pq4;
#if G3_PLAY_ASPECT
    if (plan) {
        if (plan.owner.stopped || CACurrentMediaTime()>=plan.deadline) return YES;
        queue=plan.queue;
    }
#endif
    if (!queue || !options) return NO;
    const id<MTL4CommandBuffer> batch[]={commands};
    const BOOL committed=g3CommitMetal4(queue,batch,1,options,!drawable && !plan,&generation,^{
        if (ringRead) [_displayRing beginRead:ticket];
        if (drawable) [queue waitForDrawable:drawable];
    },^{
        if (ringRead) [_displayRing finishRead:ticket presenting:drawable!=nil || plan!=nil];
        if (drawable) {
            [queue signalDrawable:drawable];
            BOOL report=_traceFetch;
            report=report || _displayRing!=nil;
#if TARGET_OS_IOS
            // Stop attaching confirmations after the first real display timestamp.
            BOOL first=self.showVideo && g3_mobile_state().firstFrame!=generation;
            dispatch_block_t ready=first ? self.firstVideoPresented : nil;
#else
            BOOL first=NO;
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
            const G3DisplayTicket hud=atomic_load_explicit(&_hudPresentEnabled,memory_order_relaxed) && self.showVideo ?
                [self issueHUDPresentTicket] : (G3DisplayTicket){0};
            const BOOL hudTracking=hud.number!=0;
            const uint64_t hudDrawable=hudTracking ? g3VideoOutSize((uint32_t)target.width,(uint32_t)target.height) : 0;
            if (pacingDisplay) [self pacingEvent:G3PaceSubmit scene:generation];
#else
            const BOOL hudTracking=NO;
#endif
            if (self.showVideo && (report || first || hudTracking)) {
                __weak G3Screen *weakSelf = self;
                [drawable addPresentedHandler:^(id<MTLDrawable> shown) {
#if TARGET_OS_IOS
                    if (first && g3_mobile_presented(generation,shown.presentedTime) && ready) {
                        dispatch_async(dispatch_get_main_queue(), ^{
                            // A pause may have invalidated the drawable en route to UIKit.
                            if (g3_mobile_state().generation==generation) ready();
                        });
                    }
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
                    if(hudTracking) [weakSelf recordHUDPresent:shown.presentedTime ticket:hud drawableSize:hudDrawable
                                                   generated:shownCallback && !sourcePicture];
                    if(pacingDisplay) [weakSelf pacingPresented:shown.presentedTime picture:pacingPicture scene:generation];
#endif
                    if (shownCallback) shownCallback(shown.presentedTime);
#if G3_PLAY_ASPECT
                    if (shownCallback && !sourcePicture && isfinite(shown.presentedTime) && shown.presentedTime>0) {
                        G3Screen *owner=weakSelf;
                        if (owner) atomic_fetch_add(&owner->_generatedPresented,1);
                    }
#endif
                    if (report) [weakSelf recordPresentedTime:shown.presentedTime];
                }];
            }
            if (presentAt>0) [drawable presentAtTime:presentAt];
            else [drawable present];
        }
    });
    // Scene inactive: drop this drawable without waiting or signaling.
    if (accepted) *accepted=committed;
    if (!committed && retire) retire();
    return committed || drawable!=nil;
}

#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
#include "MetalDisplayLink30.inc"
#endif
#if G3_PLAY_ASPECT
#include "FrameGeneration.inc"
#endif

#if TARGET_OS_OSX && G3_AIR_CAPTURE_FIT43
#include "AirFit43Pixels.h"
static NSData *airFit43Reject(const char *stage) {
    fprintf(stderr,"AIR_FIT43_REJECT stage=%s\n",stage);
    return nil;
}
- (NSData *)airCaptureStockFit43:(id<MTLTexture>)source error:(NSError **)error {
    if (!source || _displayRing || source.width!=1280 || source.height!=720 || source.sampleCount!=1 ||
        source.pixelFormat!=MTLPixelFormatBGRA8Unorm) {
        fprintf(stderr,"AIR_FIT43_REJECT stage=source source=%u ring=%u width=%lu height=%lu samples=%lu format=%lu\n",
            source!=nil,_displayRing!=nil,(unsigned long)source.width,(unsigned long)source.height,
            (unsigned long)source.sampleCount,(unsigned long)source.pixelFormat);
        return nil;
    }
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                      width:1024 height:576 mipmapped:NO];
    d.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
    d.storageMode=MTLStorageModeShared;
    id<MTLTexture> fit=[_device newTextureWithDescriptor:d];
    d.height=768;
    id<MTLTexture> result=[_device newTextureWithDescriptor:d];
    if (!fit || !result) return airFit43Reject("offscreen-allocation");
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block NSError *drawError=nil;
    if (![self renderSource:source target:fit drawable:nil completion:^(NSError *failure){
        drawError=failure; dispatch_semaphore_signal(done);
    } retire:nil accepted:NULL error:error]) return airFit43Reject("stock-encode");
    if(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)))
        return airFit43Reject("stock-feedback-timeout");
    if(drawError) {
        fprintf(stderr,"AIR_FIT43_REJECT stage=stock-feedback-error code=%ld\n",(long)drawError.code);
        return nil;
    }
    id<MTL4CommandAllocator> allocator=[_device newCommandAllocator];
    id<MTL4CommandBuffer> cb=[_device newCommandBuffer];
    id<MTLResidencySet> set=[_device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!allocator || !cb || !set) return airFit43Reject("compose-allocation");
    [set addAllocation:fit]; [set addAllocation:result]; [set commit];
    [cb beginCommandBufferWithAllocator:allocator]; [cb useResidencySet:set];
    if (!encodeVideoOutBlank(cb,result)) { [cb endCommandBuffer]; return airFit43Reject("blank-encoder"); }
    id<MTL4ComputeCommandEncoder> blit=[cb computeCommandEncoder];
    if (!blit) { [cb endCommandBuffer]; return airFit43Reject("copy-encoder"); }
    orderedCompute(blit);
    [blit copyFromTexture:fit sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
          sourceSize:MTLSizeMake(1024,576,1) toTexture:result destinationSlice:0 destinationLevel:0
          destinationOrigin:MTLOriginMake(0,96,0)];
    [blit endEncoding]; [cb endCommandBuffer];
    if (![self submit:cb retaining:@[allocator,cb,set,fit,result] error:error]) return airFit43Reject("compose-feedback");
    NSMutableData *full=[NSMutableData dataWithLength:1024*768*4],*inner=[NSMutableData dataWithLength:1024*576*4];
    if (!full || !inner) return airFit43Reject("readback-allocation");
    if (![self readTexture:result region:MTLRegionMake2D(0,0,1024,768) bytes:full.mutableBytes row:4096])
        return airFit43Reject("result-readback");
    if (![self readTexture:fit region:MTLRegionMake2D(0,0,1024,576) bytes:inner.mutableBytes row:4096])
        return airFit43Reject("fit-readback");
    size_t visible=0;
    G3Fit43Pixels proof=g3Fit43Pixels(full.bytes,inner.bytes,&visible);
    if(proof!=G3Fit43OK) {
        fprintf(stderr,"AIR_FIT43_REJECT stage=pixels proof=%u visible=%zu\n",(unsigned)proof,visible);
        if (proof==G3Fit43Dim && error) *error=[NSError errorWithDomain:@G3_FIT43_PIXEL_ERROR code:proof userInfo:nil];
        return nil;
    }
    fprintf(stderr,"AIR_FIT43 source=1280x720 output=1024x768 content=1024x576 bars=96+96 visible=%zu gpu=1\n",visible);
    return full;
}
#endif

- (void)mtkView:(MTKView *)view drawableSizeWillChange:(CGSize)size {
#if G3_PLAY_ASPECT
    atomic_store(&_outputPixels,g3PackScene((G3PlayExtent){(unsigned)size.width,(unsigned)size.height}));
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    // A layer resize/rotation can leave old drawables in flight. The new
    // layer always starts a new measurement, never a timestamp bridge.
    os_unfair_lock_lock(&_hudDisplayLock);
    if(_hudDisplayFPS.enabled) g3DisplayFPSReset(&_hudDisplayFPS,true);
    [self resetHUDMetricsLocked];
    os_unfair_lock_unlock(&_hudDisplayLock);
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    // The staged drawable was acquired for the previous output size. Drop
    // it before prefetch so the 30 Hz driver can immediately get a new one.
    if (_host30.view==view) _host30.fallbackDrawable=nil;
    [self requestMobilePresentation:view retained:YES];
#else
    requestDraw(view);
#endif
}

- (void)drawInMTKView:(MTKView *)view {
#if G3_PLAY_ASPECT
    CGSize pixels=view.drawableSize;
    atomic_store(&_outputPixels,g3PackScene((G3PlayExtent){(unsigned)pixels.width,(unsigned)pixels.height}));
#endif
#if TARGET_OS_IOS
    G3MobileState scene=g3_mobile_state();
    if (!scene.active) return;
#endif
    if (view.drawableSize.height < 1 || view.drawableSize.width < 1) return;
#if G3_PLAY_ASPECT
    if (_fgRetiring) return;
    if (self.frameGeneration && [self requestFrameGeneration:view]) return;
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if (_host30 || g3LayerLeased((CAMetalLayer *)view.layer)) return; // sole layer owner
    if ([self wantsHost30:view scene:scene]) {
        [self requestMobilePresentation:view retained:NO];
        return;
    }
#endif
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
    const BOOL pacingDrawable=_pacing && self.showVideo && _displayRing;
    if(pacingDrawable) [self pacingEvent:G3PaceOpportunity scene:scene.generation];
#endif
    id<CAMetalDrawable> drawable = view.currentDrawable;
    if (!drawable) {
#if TARGET_OS_IOS && defined(GOW3_IOS_PLAY)
        if(pacingDrawable) [self pacingEvent:G3PaceNoDrawable scene:scene.generation];
#endif
#if TARGET_OS_IOS
        if (_drawableRetryGeneration!=scene.generation) _drawableRetries=0;
        _drawableRetryGeneration=scene.generation;
        // A transient nil is normal returning from background; avoid a
        // tight retry loop if the layer is still unavailable.
        if (view.window && _drawableRetries++==0) {
            if (_drawableWarningGeneration!=scene.generation) {
                _drawableWarningGeneration=scene.generation;
                g3_mobile_log("drawable-not-ready generation=%llu",(unsigned long long)scene.generation);
            }
            __weak MTKView *weakView=view;
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW,80*NSEC_PER_MSEC),dispatch_get_main_queue(), ^{
                G3MobileState current=g3_mobile_state();
                if (current.active && current.generation==scene.generation) requestDraw(weakView);
            });
        }
#else
        if (view.window) requestDraw(view);
#endif
        return;
    }
#if TARGET_OS_IOS
    _drawableRetries=0;
#endif
    if (_displayRing && self.showVideo) {
        BOOL more=NO;
        @synchronized(_displayRing) {
            uint64_t ticket=[_displayRing nextPicture:self.frameBuffering && !self.frameGeneration];
            id<MTLTexture> source=[_displayRing textureForPicture:ticket];
            if (source && [self submitViewDrawable:drawable explicitSource:source retire:nil])
                more=ticket<_displayRing->picture;
        }
        // MTKView coalesces notifications. Drain the last queued image even
        // when the game pauses immediately after a burst of two flips.
        if (more) dispatch_async(dispatch_get_main_queue(),^{
            @synchronized(self->_displayRing) {
                if (self->_displayRing->admitted==self->_displayRing->picture) return;
            }
            requestDraw(view);
        });
        return;
    }
    [self submitViewDrawable:drawable explicitSource:nil retire:nil];
}

- (BOOL)submitViewDrawable:(id<CAMetalDrawable>)drawable explicitSource:(id<MTLTexture>)source
                    retire:(void (^)(void))retire {
    void (^done)(BOOL) = self.presented;
    self.presented = nil;
    void (^finish)(NSError *) = ^(NSError *error) {
        if (error) {
            NSLog(@"Metal 4 presentation failed: %@", error);
#if TARGET_OS_IOS
            g3_mobile_log("metal-presentation-failed code=%ld",(long)error.code);
#endif
            g3_submit_failed();
            gow3_ios_post_stop("Metal 4 presentation failed");
        }
        if (done) dispatch_async(dispatch_get_main_queue(), ^{ done(!error); });
    };
    NSError *error = nil;
    BOOL accepted=NO;
    const BOOL submitted=source ?
        [self renderSource:source target:drawable.texture drawable:drawable completion:finish retire:retire accepted:&accepted error:&error] :
        [self render:drawable.texture drawable:drawable completion:finish error:&error];
    if (!submitted) {
        if (retire) retire(); // failure before a queue feedback handler owns the slot
        finish(error ?: [NSError errorWithDomain:@"GOW3.Metal4" code:1 userInfo:nil]);
    }
    return source ? accepted : submitted;
}
@end
