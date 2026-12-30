// SPDX-License-Identifier: GPL-2.0-or-later
#import <Metal/Metal.h>
#import "FrameGraph.h"
#if defined(G3_HOST_EOP_PROBE)
#import "FixedReplay.h"
#endif
#import "PhysicalIndex.h"
#import "Timeline.h"
#include "RenderDiagnostic.h"

// The PM4 worker is the only producer. Metal snapshots argument bindings
// on draw. Referenced memory belongs to a submission until it retires.
typedef struct {
    MTLGPUAddress gpuAddress;
    void *contents;
    NSUInteger length;
} G3Range;

enum { G3ExposureTargets=4 }; // private sizes only, excludes the shared 1x1

typedef NS_ENUM(unsigned,G3Reason) {
    G3Target,G3Compute,G3Upload,G3Hazard,G3Readback,G3Query,G3Submit,G3Present,
    G3Barrier,G3Capacity,G3PostProcess,G3ReleaseLabel,G3Predicate,G3WaitMemory,G3DmaWait,G3Exposure,G3DispatchReadback,G3Segment,G3LongPass,
    G3DispatchInputs,G3DispatchOutputs,G3PassCount
};

typedef struct { uint64_t lo,hi,map,content,lastWrite; } G3TextureTargetStamp;
// Optional texture workload trace. Payloads do not leave the runtime, only
// ordered descriptor/input summaries, never a claim of identical texture bytes.
typedef struct { uint64_t key,input; unsigned bytes,omitted,images; } G3TextureDrawProbe;
void g3TextureProbeArm(void);
BOOL g3TextureProbeWindow(void);
void g3TextureProbeBytes(G3TextureDrawProbe *draw,const void *data,size_t size);
void g3TextureProbeDraw(id encoder,G3TextureDrawProbe draw,uint64_t program);
void g3TextureProbeEnd(id encoder,G3Reason reason,unsigned draws,BOOL discardDepth);
void g3ProfileStart(id encoder,char kind,MTL4RenderPassDescriptor *desc);
void g3ProfileProgram(id encoder,const char *op,uint64_t program,unsigned w,unsigned h,unsigned z);
void g3ProfileEnd(id encoder,unsigned draws,char kind);
// A successful label action returns its actual destination under the
// guest mapping lock. Source-less interrupts have no physical write.
typedef BOOL (^G3LabelAction)(uint64_t *physical);
@interface G3MetalReplay : NSObject
#ifdef G3_IOS_FIRST_BATTLE
- (void)markBattleCalibrationDraw:(BOOL)d2;
#endif
// Before begin, only on the main serial PM4 producer.
- (BOOL)enableRecording;
@property(nonatomic,readonly) id<MTL4CommandBuffer> commands;
@property(nonatomic,readonly) id<MTLResidencySet> residency;
@property(nonatomic,readonly) id<MTL4ArgumentTable> vertex, fragment;
@property(nonatomic,readonly) BOOL shouldSubmit;
@property(nonatomic,copy) void (^onFailure)(NSError *error);
- (instancetype)initWithDevice:(id<MTLDevice>)device queue:(id<MTL4CommandQueue>)queue error:(NSError **)error;
- (BOOL)begin:(NSError **)error;
- (void)encoded:(NSArray *)objects;
- (void)onCompletion:(G3PostAction)action;
- (BOOL)afterGPU:(G3PostAction)action defer:(BOOL)defer reason:(G3Reason)reason error:(NSError **)error;
- (BOOL)afterGPU:(G3LabelAction)action defer:(BOOL)defer reason:(G3Reason)reason
    write:(uintptr_t)address bytes:(NSUInteger)bytes error:(NSError **)error;
- (BOOL)submit:(BOOL)wait error:(NSError **)error;
- (BOOL)submit:(BOOL)wait reason:(G3Reason)reason error:(NSError **)error;
// Only CPU-local layout work is allowed between submission and the result fence.
- (BOOL)submitTransferPreparing:(BOOL (NS_NOESCAPE ^)(void))prepare error:(NSError **)error;
- (void)markMovie;
- (BOOL)submitVideoSlot:(unsigned)slot error:(NSError **)error;
// Nonblocking diagnostic for the presentation thread, not a GPU fence.
- (BOOL)videoSlotEnqueued:(unsigned)slot;
@property(nonatomic,copy) BOOL (^encodeScanout)(id<MTLTexture>,id<MTLTexture>,NSError **);
- (BOOL)deferScanoutFrom:(id<MTLTexture>)source into:(id<MTLTexture>)output error:(NSError **)error;
- (BOOL)flushScanout:(NSError **)error;
- (void)breakPass:(G3Reason)reason draws:(NSUInteger)draws;
- (void)foldedClear;
// Stable over encoder/segment cuts. Zero outside an active submission.
@property(nonatomic,readonly) uint64_t uploadEpoch;
- (G3Range)allocate:(NSUInteger)bytes;
// Only park unmapped root textures. An issued reader can outlive the mapping.
@property(nonatomic,readonly) BOOL reuseExposure;
- (id<MTLTexture>)takeExposure:(unsigned)stage width:(NSUInteger)width height:(NSUInteger)height;
- (void)retireExposure:(id<MTLTexture>)texture stage:(unsigned)stage;
// Full-surface attachment feedback only. Never published as a guest surface.
- (id<MTLTexture>)feedbackTextureFor:(id<MTLTexture>)source logicalSize:(uint64_t)size;
- (G3Range)guestRange:(uintptr_t)address bytes:(NSUInteger)bytes;
- (BOOL)track:(id)key kind:(unsigned)kind address:(uintptr_t)address bytes:(NSUInteger)bytes;
- (BOOL)valid:(id)key;
- (BOOL)valid:(id)key depthOwner:(G3DepthOwnerState *)owner;
- (BOOL)validDepthAt:(uintptr_t)address owner:(G3DepthOwnerState *)owner;
// Shared physical ownership. The optional token identifies aliases of one
// native allocation. Unrelated targets never alias merely because both lack it.
- (BOOL)registerTextureTarget:(uintptr_t)address bytes:(NSUInteger)bytes owner:(id)owner;
- (BOOL)validTextureTarget:(uintptr_t)address owner:(id)owner status:(G3ColorStatus *)status;
- (void)storedTextureTarget:(uintptr_t)address owner:(id)owner;
// A color fill may pass a pending D32S8 clear only on independent physical storage.
- (BOOL)motionMaterial:(uintptr_t)address bytes:(NSUInteger)bytes
                 color:(uintptr_t)color depth:(uintptr_t)depth stencil:(uintptr_t)stencil;
- (BOOL)independentFill:(uintptr_t)color depth:(uintptr_t)depth stencil:(uintptr_t)stencil;
- (BOOL)textureTargetStamp:(G3TextureTargetStamp *)stamp address:(uintptr_t)address;
#if G3_AIR_NATIVE_HORPLUS_SPOTS
// Read only: never consumes pending EOP publications.
- (BOOL)peekTextureTarget:(G3TextureTargetStamp *)stamp address:(uintptr_t)address;
#endif
#if G3_AIR_NATIVE_HORPLUS_SPOTS || G3_AIR_GLYPH_ROI || defined(G3_HOST_EOP_PROBE)
- (void)onHorReadback:(void (^)(void))readback;
#endif
- (void)advanceFrame;
- (G3Range)zeroVertexRange:(NSUInteger)bytes;
- (id<MTLBuffer>)visibilityBufferFrom:(unsigned *)first;
- (BOOL)consumeVisibility:(unsigned)slots;
@property(nonatomic) BOOL gpuPredicates;
- (id<MTLBuffer>)meshPredicate:(uintptr_t)address slot:(unsigned *)slot;
- (BOOL)sealVisibility:(NSError **)error;
- (BOOL)waitPredicate:(uintptr_t)address needsSeal:(BOOL *)seal error:(NSError **)error;
- (BOOL)waitLabel:(uintptr_t)address error:(NSError **)error;
- (void)publishBeforePipelineWait;
- (BOOL)cutAfterEncoder;
- (unsigned)splitThreshold:(unsigned)draws splits:(unsigned)splits;
- (BOOL)mirrorExposure:(id<MTLTexture>)source address:(uintptr_t)address;
// Serial producer only. Reuse or evict only after the final GPU reader.
- (id<MTLTexture>)takeCompletedTexture:(MTLTextureDescriptor *)descriptor;
- (int64_t)reclaimIdleWindows;
- (uint64_t)reclaimSampledTextures;
- (id<MTLTexture>)sampled:(NSData *)key;
- (id<MTLTexture>)sampled:(NSData *)key requiredWidth:(NSUInteger)width wasTracked:(BOOL *)tracked;
- (void)rememberTiledBytes:(NSData *)bytes forKey:(NSData *)key;
- (id<MTLTexture>)sampled:(NSData *)key requiredWidth:(NSUInteger)width wasTracked:(BOOL *)tracked
              matchTiled:(int (*)(uintptr_t,const void *,uint64_t))matches;
- (BOOL)cacheSampled:(id<MTLTexture>)image key:(NSData *)key address:(uintptr_t)address bytes:(NSUInteger)bytes
           generation:(uint64_t)expected;
- (void)forget:(id)key;
- (void)wrote:(uintptr_t)address bytes:(NSUInteger)bytes;
- (void)wroteRuns:(const uint32_t *)runs count:(size_t)count physical:(const uint64_t *)physical;
- (void)wrotePixels32:(const uint32_t *)map count:(size_t)count physicalBase:(uint64_t)base;
- (uint64_t)dualColorBacking:(uintptr_t)address bytes:(NSUInteger)bytes physical:(uint64_t *)physical;
- (BOOL)backingCurrent:(uintptr_t)address bytes:(NSUInteger)bytes;
- (BOOL)overlap:(uintptr_t)first with:(uintptr_t)second bytes:(NSUInteger)bytes;
- (BOOL)visibility:(id<MTLBuffer>)slots from:(unsigned)first count:(unsigned)count event:(uintptr_t)address;
- (BOOL)pendingVisibility:(uintptr_t)address;
// Independent of the optional, resetting 60-output diagnostics.
- (void)setSceneTiming:(BOOL)enabled;
- (void)setHUDTiming:(BOOL)enabled;
- (uint64_t)sceneGPUTimeWithInvalidCount:(uint64_t *)invalid;
- (void)profileFrame;
- (void)profilePacingFrom:(uint64_t)start to:(uint64_t)end;
@end
