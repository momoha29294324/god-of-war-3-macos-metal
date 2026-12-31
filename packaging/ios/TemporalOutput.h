// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "Upscale.h"
#import "FrameFlow.h"
#include "SceneSize.h"
#include "VideoColor.h"

// Immutable metadata for one registered scene writer. A nil color denotes
// the registered texture itself (avoid a reference cycle with its metadata).
@interface G3TemporalSource : NSObject {
@public
    id<MTLTexture> color, depth;
    uint64_t frame, projection;
    float jitterX,jitterY;
    BOOL reversed;
    // Set only for the frame interpolator, from the game's own velocity pass.
    id<MTLTexture> motion, motionDepth;
    float nearPlane, farPlane, fov;
    BOOL cut;
}
@end
@implementation G3TemporalSource
@end

static inline BOOL g3DirectScene(id<MTLTexture> scene,id<MTLTexture> logical) {
    return scene && scene!=logical && scene.sampleCount==1 && scene.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB &&
        scene.width>logical.width && scene.height>logical.height;
}

static inline float g3Halton(uint64_t index,unsigned base) {
    float value=0,weight=1;
    for (;index;index/=base) { weight/=base; value+=weight*(index%base); }
    return value-.5f;
}

static inline id<MTLTexture> g3FXTexture(id<MTLDevice> device,MTLPixelFormat format,G3PlayExtent size,MTLTextureUsage usage) {
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
        width:size.width height:size.height mipmapped:NO];
    d.usage=usage|MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
    d.storageMode=MTLStorageModePrivate;
    return [device newTextureWithDescriptor:d];
}

// Only the serial VideoOut producer calls this object. The existing synchronous
// copy feedback retires all per-frame bindings before their next CPU update.
@interface G3TemporalOutput : NSObject {
@public
    id<MTL4FXTemporalScaler> scaler;
    FgFlow *flow;
    id<MTLComputePipelineState> inputs,vectors;
    id<MTL4ArgumentTable> inputArgs,motionArgs;
    id<MTLBuffer> parameters;
    id<MTLTexture> color,depth,motion;
    id<MTLResidencySet> resident;
    uint64_t lastFrame,projection;
    double lastTime;
    float jitterX,jitterY;
    BOOL hadDepth, reversed;
    G3VideoColor lastColor;
}
- (void)detachTextures;
@end
@implementation G3TemporalOutput
- (void)detachTextures {
    scaler.colorTexture=nil;
    scaler.depthTexture=nil;
    scaler.motionTexture=nil;
    scaler.outputTexture=nil;
}
@end

static inline id<MTLComputePipelineState> g3TemporalPipeline(id<MTL4Compiler> compiler,id<MTLLibrary> library,
                                                           NSString *name,NSError **error) {
    MTL4LibraryFunctionDescriptor *fn=[MTL4LibraryFunctionDescriptor new];
    fn.library=library;
    fn.name=name;
    MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];
    desc.computeFunctionDescriptor=fn;
    return [compiler newComputePipelineStateWithDescriptor:desc compilerTaskOptions:nil error:error];
}

static inline BOOL g3TemporalMatches(id<MTL4FXTemporalScaler> s,G3PlayExtent input,G3PlayExtent output) {
    return s && s.inputWidth==input.width && s.inputHeight==input.height &&
        s.outputWidth==output.width && s.outputHeight==output.height;
}

static inline id<MTL4FXTemporalScaler> g3TemporalScaler(id<MTLDevice> device,id<MTL4Compiler> compiler,
                                                       G3PlayExtent inSize,G3PlayExtent outSize,NSError **error) {
    MTLFXTemporalScalerDescriptor *desc=[MTLFXTemporalScalerDescriptor new];
    desc.inputWidth=inSize.width; desc.inputHeight=inSize.height;
    desc.outputWidth=outSize.width; desc.outputHeight=outSize.height;
    desc.colorTextureFormat=MTLPixelFormatBGRA8Unorm;
    desc.outputTextureFormat=MTLPixelFormatBGRA8Unorm;
    desc.depthTextureFormat=MTLPixelFormatR32Float;
    desc.motionTextureFormat=MTLPixelFormatRG16Float;
    desc.autoExposureEnabled=NO;
    desc.requiresSynchronousInitialization=YES;
    id<MTL4FXTemporalScaler> s=[desc newTemporalScalerWithDevice:device compiler:compiler];
    if (!s) {
        if (error) *error=[NSError errorWithDomain:@"GOW3.MetalFX" code:2 userInfo:@{
            NSLocalizedDescriptionKey:[NSString stringWithFormat:@"MetalFX temporal setup failed for %u×%u → %u×%u",
                inSize.width,inSize.height,outSize.width,outSize.height]}];
        return nil;
    }
    return s;
}

// Keep only the compiled scaler while inactive. Each activation gets fresh
// motion history, and resets MetalFX on the first frame.
static inline G3TemporalOutput *g3NewTemporal(id<MTLDevice> device,id<MTL4Compiler> compiler,id<MTLLibrary> library,
                                            id<MTL4FXTemporalScaler> s,NSError **error) {
    G3PlayExtent inSize={(unsigned)s.inputWidth,(unsigned)s.inputHeight};
    G3TemporalOutput *t=[G3TemporalOutput new];
    t->scaler=s;
    s.fence=[device newFence];
    t->color=g3FXTexture(device,s.colorTextureFormat,inSize,s.colorTextureUsage);
    t->depth=g3FXTexture(device,s.depthTextureFormat,inSize,s.depthTextureUsage);
    t->motion=g3FXTexture(device,s.motionTextureFormat,inSize,s.motionTextureUsage);
    t->parameters=[device newBufferWithLength:512 options:MTLResourceStorageModeShared];
    if (!s.fence || !t->color || !t->depth || !t->motion || !t->parameters) return nil;
    id<MTLLibrary> matcher=g3FlowLibrary(device,error);
    if (!matcher) return nil;
    t->flow=fg_flow_create(device,compiler,matcher,inSize.width,inSize.height,YES,error);
    if (!t->flow) return nil;
    t->inputs=g3TemporalPipeline(compiler,library,@"g3_temporal_inputs",error);
    t->vectors=g3TemporalPipeline(compiler,library,@"g3_temporal_vectors",error);
    if (!t->inputs || !t->vectors) return nil;
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount=4;
    layout.maxBufferBindCount=1;
    t->inputArgs=[device newArgumentTableWithDescriptor:layout error:error];
    t->motionArgs=[device newArgumentTableWithDescriptor:layout error:error];
    if (!t->inputArgs || !t->motionArgs) return nil;
    [t->inputArgs setTexture:t->color.gpuResourceID atIndex:2];
    [t->inputArgs setTexture:t->depth.gpuResourceID atIndex:3];
    [t->inputArgs setAddress:t->parameters.gpuAddress atIndex:0];
    [t->motionArgs setTexture:t->flow->pinned.gpuResourceID atIndex:0];
    [t->motionArgs setTexture:t->motion.gpuResourceID atIndex:1];
    [t->motionArgs setAddress:t->parameters.gpuAddress+256 atIndex:0];
    return t;
}

static inline BOOL g3TemporalDispatch(id<MTL4CommandBuffer> cb,id<MTLComputePipelineState> pipeline,
                                      id<MTL4ArgumentTable> args,id<MTLTexture> color,BOOL beforeScaler) {
    id<MTL4ComputeCommandEncoder> enc=[cb computeCommandEncoder];
    if (!enc) return NO;
    orderedCompute(enc);
    [enc setComputePipelineState:pipeline];
    [enc setArgumentTable:args];
    [enc dispatchThreads:MTLSizeMake(color.width,color.height,1) threadsPerThreadgroup:MTLSizeMake(16,8,1)];
    if (beforeScaler) [enc barrierAfterStages:MTLStageDispatch beforeQueueStages:MTLStageAll
                          visibilityOptions:MTL4VisibilityOptionDevice];
    [enc endEncoding];
    return YES;
}

static inline BOOL g3TemporalEncode(G3TemporalOutput *t,id<MTL4CommandBuffer> cb,G3TemporalSource *scene,
                                    id<MTLTexture> view,id<MTLTexture> output,G3VideoColor color,double now,NSError **error) {
    id<MTL4FXTemporalScaler> s=t->scaler;
    BOOL hasDepth=scene->depth!=nil;
    BOOL reset=!t->lastFrame || memcmp(&color,&t->lastColor,sizeof(color)) ||
        scene->frame!=t->lastFrame+1 || t->projection!=scene->projection ||
        hasDepth!=t->hadDepth || scene->reversed!=t->reversed || now-t->lastTime>.2;
    id<MTLTexture> plane=scene->depth ?: view;
    if (!view || !output || view.width!=s.inputWidth || view.height!=s.inputHeight ||
        plane.width!=view.width || plane.height!=view.height) return NO;
    t->resident=[view.device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!t->resident) return NO;
    for (id<MTLAllocation> allocation in @[view.parentTexture ?: view,plane.parentTexture ?: plane,output,
                                           t->parameters,t->color,t->depth,t->motion])
        [t->resident addAllocation:allocation];
    [t->resident commit];
    [cb useResidencySet:t->resident];
    [t->inputArgs setTexture:view.gpuResourceID atIndex:0];
    [t->inputArgs setTexture:plane.gpuResourceID atIndex:1];
    float *params=t->parameters.contents;
    memcpy(params,&color,sizeof(color));
    params[4]=hasDepth;
    if (!g3TemporalDispatch(cb,t->inputs,t->inputArgs,t->color,NO)) return NO;
    int found=fg_flow_encode(cb,t->flow,t->color,nil,scene->frame,t->lastFrame,reset);
    if (found<0) return NO;
    params[64]=found;
    params[65]=t->jitterX-scene->jitterX;
    params[66]=t->jitterY-scene->jitterY;
    if (!g3TemporalDispatch(cb,t->vectors,t->motionArgs,t->color,YES)) return NO;
    s.colorTexture=t->color;
    s.depthTexture=t->depth;
    s.motionTexture=t->motion;
    s.outputTexture=output;
    s.motionVectorScaleX=s.motionVectorScaleY=1;
    s.jitterOffsetX=scene->jitterX;
    s.jitterOffsetY=scene->jitterY;
    s.depthReversed=scene->reversed;
    s.preExposure=1;
    s.reset=reset || !found;
    [s encodeToCommandBuffer:cb];
    t->lastColor=color;
    t->lastFrame=scene->frame; t->lastTime=now; t->projection=scene->projection;
    t->jitterX=scene->jitterX; t->jitterY=scene->jitterY;
    t->hadDepth=hasDepth; t->reversed=scene->reversed;
    return YES;
}
