// SPDX-License-Identifier: GPL-2.0-or-later
// Mac diagnostic only. rec_drain transfers exclusive ownership of the tape
// between the PM4 producer and the Metal recorder at both job boundaries.
#import "FixedReplay.h"
#include "PostCoverage.h"
#include "QuadInput.h"
#include "VertexInput.h"

@interface G3FixedDepth : NSObject {
@public
    NSUInteger start;
    id<MTLRenderPipelineState> pipeline;
    id<MTLTexture> source,stencil;
    uint64_t planes[2];
}
@end
@implementation G3FixedDepth
@end

typedef struct {
    unsigned colors,stencils,visibility,slots;
    uint64_t colorPixels,depthPixels,stencilPixels;
} G3MeshOutputs;

@interface G3FixedFrame : NSObject {
@public
    uint64_t job,reuseThrough;
    id<MTLTexture> pendingLoad;
    BOOL compareLoads,compareGrade,compareOutput,compareExposure;
    BOOL compareFills,compareParticles,compareParticleDepth;
    id<MTLTexture> particleSrgb;
    NSUInteger particleFirst,particleDual;
    NSMutableIndexSet *overlaySingle,*overlayDual;
    BOOL comparePrefix;
    NSMapTable<id<MTLRenderPipelineState>,id<MTLRenderPipelineState>> *overlayPipelines;
    NSMapTable<id<MTLRenderPipelineState>,id<MTLRenderPipelineState>> *quadPipelines;
    NSMapTable<id<MTLRenderPipelineState>,id<MTLRenderPipelineState>> *meshPipelines;
    unsigned meshDraws,meshFields;
    G3MeshOutputs meshOutputs;
    NSMutableData *quadStreams;
    NSMutableIndexSet *passCuts;
    BOOL shadowCuts;
    unsigned quadDual;
    id<MTLRenderPipelineState> splitFill;
    NSUInteger exposureStart[2],exposureEnd[2];
    id<MTLComputePipelineState> exposurePipeline;
    id<MTL4ArgumentTable> exposureTable;
    NSUInteger fillEnd,outputBegin;
    id<MTLTexture> outputTarget;
    NSUInteger gradeBegin,gradeEnd;
    id<MTLTexture> gradeTarget;
    id<MTLRenderPipelineState> gradeOriginal,gradeFetch;
    NSMutableIndexSet *motionPasses,*depthComputes;
    NSMutableArray<G3FixedDepth *> *depthPosts;
    unsigned motionInputs[3];
    unsigned loadCounts[G3CoverageCount];
    unsigned groups,draws,passes,dispatches,buffers,registered;
    NSMutableData *calls;
    // The producer and recorder can append concurrently. Keep their
    // lifetimes separate until rec_drain has joined the two streams.
    NSMutableArray *flightObjects;
    NSMutableArray *recordObjects,*resources,*written,*initial,*restoreArgs,*pendingArgs;
    NSHashTable *seen;
    id<MTLTexture> video,scene,sceneView;
    uint64_t sceneID,referenceID;
    id<MTLTexture> postRoot,postSnapshot,postViews[4];
    uint64_t postIDs[4];
    unsigned postSeen;
}
@end
@implementation G3FixedFrame
@end
static G3FixedFrame *fixedFrame;
static char fixedVariantKey;
#define FIXED_REQUIRE(x) do { if (!(x)) g3RecordFatal("fixed replay failed at %s:%d: %s",__FILE__,__LINE__,#x); } while (0)

BOOL g3FixedActive(void) { return fixedFrame!=nil; }

void g3FixedVariant(id<MTLRenderPipelineState> original,id<MTLRenderPipelineState> grey) {
    FIXED_REQUIRE(original && grey && original!=grey);
    objc_setAssociatedObject(original,&fixedVariantKey,grey,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
}

void g3FixedScene(id<MTLTexture> t) {
    FIXED_REQUIRE(fixedFrame && !fixedFrame->scene && t.width==1280 && t.height==720 &&
                  t.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB && t.textureType==MTLTextureType2D &&
                  t.mipmapLevelCount==1 && !t.parentRelativeLevel && !t.parentRelativeSlice);
    fixedFrame->scene=t;
    fixedFrame->sceneID=t.gpuResourceID._impl;
}

void g3FixedVideo(id<MTLTexture> target) {
    if (!fixedFrame) return;
    while (target.parentTexture) target=target.parentTexture;
    FIXED_REQUIRE(target && (!fixedFrame->video || fixedFrame->video==target));
    fixedFrame->video=target;
}

// Only GPU operations live on this tape. Save initial storage once even for
// views, preserve inactive channels, scissor borders, depth and query counts.
static void fixedWrite(id resource) {
    if (!resource) return;
    if ([resource conformsToProtocol:@protocol(MTLTexture)]) {
        id<MTLTexture> t=resource;
        while (t.parentTexture) t=t.parentTexture;
        resource=t.buffer ?: (id)t;
    }
    if (![fixedFrame->seen containsObject:resource]) {
        [fixedFrame->seen addObject:resource];
        [fixedFrame->written addObject:resource];
    }
}

static double fixedSubmit(id<MTL4CommandBuffer> const *buffers,NSUInteger count) {
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    __block double ms=0;
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        if (feedback.error) g3RecordFatal("fixed replay Metal error: %s",feedback.error.description.UTF8String);
        ms=1000*(feedback.GPUEndTime-feedback.GPUStartTime);
        dispatch_semaphore_signal(done);
    }];
    FIXED_REQUIRE(g3CommitMetal4(g_q4,buffers,count,options,YES,NULL,nil,nil));
    FIXED_REQUIRE(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC)));
    return ms;
}

static id fixedShadow(id r,BOOL live) {
    if ([r conformsToProtocol:@protocol(MTLBuffer)]) {
        id<MTLBuffer> b=r;
        return [b.device newBufferWithLength:b.length options:MTLResourceStorageModePrivate];
    }
    id<MTLTexture> t=r;
    FIXED_REQUIRE(t.sampleCount==1 && t.storageMode!=MTLStorageModeMemoryless && !t.framebufferOnly);
    MTLTextureDescriptor *d=[MTLTextureDescriptor new];
    d.pixelFormat=t.pixelFormat;
    d.textureType=t.textureType;
    d.width=t.width;
    d.height=t.height;
    d.depth=t.depth;
    d.arrayLength=t.arrayLength;
    d.mipmapLevelCount=t.mipmapLevelCount;
    d.storageMode=MTLStorageModePrivate;
    // Only inspect producer-owned bindings after rec_drain.
    if (live && t==(fixedFrame->scene.parentTexture ?: fixedFrame->scene))
        d.usage=MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
    return [t.device newTextureWithDescriptor:d];
}

// Copies and readbacks are independent synchronous submissions, outside
// the timed range. No game timeline signals or guest callbacks are replayed.
static void fixedCopy(NSMutableArray *shadows,BOOL restore,id<MTLBuffer> pixels) {
    G3FixedFrame *f=fixedFrame;
    NSUInteger first=restore ? 0 : shadows.count;
    if (!pixels && first==f->written.count) return;
    id<MTLDevice> dev=g_q4.device;
    __attribute__((objc_precise_lifetime)) id<MTLResidencySet> set=[dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    id<MTL4CommandBuffer> cb=[dev newCommandBuffer];
    __attribute__((objc_precise_lifetime)) id<MTL4CommandAllocator> allocator=[dev newCommandAllocator];
    FIXED_REQUIRE(cb && set && allocator);
    [cb beginCommandBufferWithAllocator:allocator];
    [cb useResidencySet:set];
    id<MTL4ComputeCommandEncoder> copy=[cb computeCommandEncoder];
    FIXED_REQUIRE(copy);
    orderedCompute(copy);
    if (pixels) {
        [set addAllocation:f->video];
        [set addAllocation:pixels];
        [copy copyFromTexture:f->video sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                   sourceSize:MTLSizeMake(1280,720,1) toBuffer:pixels destinationOffset:0
           destinationBytesPerRow:5120 destinationBytesPerImage:5120*720];
    } else for (NSUInteger i=first;i<f->written.count;++i) {
        id r=f->written[i];
        if (!restore) [shadows addObject:fixedShadow(r,shadows!=f->initial)];
        id src=restore ? shadows[i] : r,dst=restore ? r : shadows[i];
        [set addAllocation:src];
        [set addAllocation:dst];
        if ([src conformsToProtocol:@protocol(MTLBuffer)]) {
            [copy copyFromBuffer:src sourceOffset:0 toBuffer:dst destinationOffset:0 size:((id<MTLBuffer>)src).length];
        } else [copy copyFromTexture:src toTexture:dst];
    }
    [copy endEncoding];
    [set commit];
    [cb endCommandBuffer];
    fixedSubmit(&cb,1);
}

// Called on rec_thread immediately before the real command. nobj=0 on
// replay: a strong reference in recordObjects replaces the one-shot recorder retain.
static void fixedRecord(const rec_t *record) {
    G3FixedFrame *f=fixedFrame;
    rec_t r=*record;
    switch (r.op) {
        case RO_CB_BLOCK: case RO_NOTE: return; // allocator/residency and timeline plumbing
        case RO_COMMIT:
            FIXED_REQUIRE(!g_rx_enc && !g_rx_npend && !g3MergeEnabled);
            for (dispatch_block_t capture in f->pendingArgs) capture();
            [f->pendingArgs removeAllObjects];
            fixedCopy(f->initial,NO,nil);
            ++f->buffers;
            r=(rec_t){.op=RO_COMMIT};
            break;
        case RO_RE_BEGIN: {
            MTL4RenderPassDescriptor *p=rec_id(r.a[0]);
            if (f->pendingLoad) {
                FIXED_REQUIRE(p.colorAttachments[0].texture==f->pendingLoad &&
                              p.colorAttachments[0].loadAction==MTLLoadActionLoad);
                MTL4RenderPassDescriptor *alt=[p copy];
                alt.colorAttachments[0].loadAction=MTLLoadActionDontCare;
                if (p.colorAttachments[1].texture) {
                    FIXED_REQUIRE(p.colorAttachments[1].loadAction==MTLLoadActionLoad);
                    alt.colorAttachments[1].loadAction=MTLLoadActionDontCare;
                    FIXED_REQUIRE(p.colorAttachments[1].loadAction==MTLLoadActionLoad);
                }
                FIXED_REQUIRE(alt && p.colorAttachments[0].loadAction==MTLLoadActionLoad);
                objc_setAssociatedObject(p,&fixedVariantKey,alt,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
                f->pendingLoad=nil;
            }
            for (unsigned i=0;i<8;++i) {
                fixedWrite(p.colorAttachments[i].texture);
                fixedWrite(p.colorAttachments[i].resolveTexture);
            }
            fixedWrite(p.depthAttachment.texture);
            fixedWrite(p.stencilAttachment.texture);
            fixedWrite(p.visibilityResultBuffer);
            ++f->passes;
            break;
        }
        case RO_R_DRAW: case RO_R_DRAW_IDX: case RO_R_DRAW_INST:
        case RO_R_DRAW_IND: case RO_R_DRAW_IDX_IND: ++f->draws; break;
        case RO_C_DISPATCH: case G3DispatchThreads:
            FIXED_REQUIRE(++f->dispatches==f->registered);
            break;
        case RO_C_COPY_BB: case RO_C_COPY_BT: case RO_C_COPY_BT_OPT: case RO_C_COPY_TB:
        case RO_C_COPY_TB_OPT: case RO_C_COPY_TT: case G3CopyAll: fixedWrite(rec_id(r.a[1])); break;
        case RO_C_FILL: fixedWrite(rec_id(r.a[0])); break;
        case RO_CE_BEGIN: case RO_END: case RO_BAR_QUEUE: case RO_BAR_AFTER_STAGES: case RO_BAR_ENCODER:
        case RO_R_CMAP: case RO_R_TABLE: case RO_R_PSO: case RO_R_DSS: case RO_R_VIEWPORT: case RO_R_SCISSOR:
        case RO_R_CULL: case RO_R_WINDING: case RO_R_FILL: case RO_R_BIAS: case RO_R_CLIP:
        case RO_R_DBND: case RO_R_SREF: case RO_R_BLEND: case RO_R_VIS: case RO_R_STORE_C:
        case RO_R_STORE_D: case RO_R_STORE_S: case RO_C_TABLE: case RO_C_PSO: case RO_C_TGMEM:
        case RO_T_ADDR: case RO_T_ADDR_STRIDE: case RO_T_TEX: case RO_T_SAMP: case RO_T_RESOURCE:
        case RO_LABEL: case G3Bindings: case G3OptimizeTexture: break;
        default: g3RecordFatal("unsupported fixed replay opcode %u",r.op);
    }
    for (unsigned i=0;i<r.nobj;i++) if (r.a[i]) [f->recordObjects addObject:rec_id(r.a[i])];
    r.nobj=0;
    [f->calls appendBytes:&r length:sizeof(r)];
}
