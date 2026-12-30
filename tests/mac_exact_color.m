// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "QueueOrder.h"
#import "TextureUsage.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

enum { W=64,H=64 };
static id<MTLTexture> makeColor(id<MTLDevice> d,MTLPixelFormat f,unsigned samples,BOOL oldUsage) {
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:f width:W height:H mipmapped:NO];
    desc.storageMode=MTLStorageModePrivate;
    desc.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
    if (samples>1) { desc.textureType=MTLTextureType2DMultisample; desc.sampleCount=samples; }
    desc.usage=g3TextureUsageForSurface(oldUsage ? G3TextureLegacy : G3TextureExactColor,
                                      [d supportsFamily:MTLGPUFamilyApple5],desc,NO);
    return [d newTextureWithDescriptor:desc];
}
static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> lib,NSString *name) {
    MTL4LibraryFunctionDescriptor *d=[MTL4LibraryFunctionDescriptor new];
    d.library=lib; d.name=name;
    return d;
}

static id<MTLBuffer> render(id<MTLDevice> d,id<MTLLibrary> lib,unsigned samples,BOOL oldUsage) {
    NSError *error=nil;
    id<MTL4Compiler> c=[d newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    id<MTL4CommandQueue> queue=[d newMTL4CommandQueue];
    id<MTL4CommandBuffer> cmd=[d newCommandBuffer];
    id<MTL4CommandAllocator> alloc=[d newCommandAllocator];
    id<MTLResidencySet> set=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTLTexture> stored=makeColor(d,MTLPixelFormatBGRA8Unorm_sRGB,samples,oldUsage);
    id<MTLTexture> linear=[stored newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm];
    id<MTLTexture> resolved=samples>1 ? makeColor(d,MTLPixelFormatBGRA8Unorm,1,oldUsage) : linear;
    id<MTLTexture> swizzled=[resolved newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm
        textureType:MTLTextureType2D levels:NSMakeRange(0,1) slices:NSMakeRange(0,1)
        swizzle:MTLTextureSwizzleChannelsMake(MTLTextureSwizzleBlue,MTLTextureSwizzleGreen,
                                              MTLTextureSwizzleRed,MTLTextureSwizzleAlpha)];
    id<MTLBuffer> output=[d newBufferWithLength:W*H*4*sizeof(float) options:MTLResourceStorageModeShared];
    assert(c && queue && cmd && alloc && set && stored && linear && resolved && swizzled && output);
    assert(!!(stored.usage&MTLTextureUsagePixelFormatView)==!!oldUsage);
    [set addAllocation:stored];
    if (samples>1) [set addAllocation:resolved];
    [set addAllocation:output];
    [set commit];
    [cmd beginCommandBufferWithAllocator:alloc];
    [cmd useResidencySet:set];
    for (unsigned i=0;i<2;i++) {
        id<MTLTexture> dst=i ? linear : stored;
        MTL4RenderPipelineDescriptor *p=[MTL4RenderPipelineDescriptor new];
        p.vertexFunctionDescriptor=function(lib,@"vs");
        p.fragmentFunctionDescriptor=function(lib,@"fs");
        p.rasterSampleCount=samples;
        p.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
        p.colorAttachments[0].pixelFormat=dst.pixelFormat;
        id<MTLRenderPipelineState> ps=[c newRenderPipelineStateWithDescriptor:p compilerTaskOptions:nil error:&error];
        assert(ps);
        MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
        pass.colorAttachments[0].texture=dst;
        pass.colorAttachments[0].loadAction=i ? MTLLoadActionLoad : MTLLoadActionClear;
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
        pass.colorAttachments[0].clearColor=MTLClearColorMake(0.125,0.2,0.5,1);
        id<MTL4RenderCommandEncoder> e=[cmd renderCommandEncoderWithDescriptor:pass];
        orderedRender(e);
        [e setScissorRect:(MTLScissorRect){i ? W/2 : 0,0,W/2,H}];
        [e setRenderPipelineState:ps];
        [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [e endEncoding];
    }
    if (samples>1) {
        MTL4RenderPassDescriptor *p=[MTL4RenderPassDescriptor new];
        p.colorAttachments[0].texture=linear;
        p.colorAttachments[0].resolveTexture=resolved;
        p.colorAttachments[0].loadAction=MTLLoadActionLoad;
        p.colorAttachments[0].storeAction=MTLStoreActionStoreAndMultisampleResolve;
        id<MTL4RenderCommandEncoder> e=[cmd renderCommandEncoderWithDescriptor:p];
        orderedRender(e);
        [e endEncoding];
    }
    MTL4ComputePipelineDescriptor *copy=[MTL4ComputePipelineDescriptor new];
    copy.computeFunctionDescriptor=function(lib,@"readView");
    id<MTLComputePipelineState> cp=[c newComputePipelineStateWithDescriptor:copy compilerTaskOptions:nil error:&error];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=1; layout.maxTextureBindCount=1;
    id<MTL4ArgumentTable> table=[d newArgumentTableWithDescriptor:layout error:&error];
    assert(cp && table);
    [table setAddress:output.gpuAddress atIndex:0];
    [table setTexture:swizzled.gpuResourceID atIndex:0];
    id<MTL4ComputeCommandEncoder> e=[cmd computeCommandEncoder];
    orderedCompute(e);
    [e setComputePipelineState:cp]; [e setArgumentTable:table];
    [e dispatchThreads:MTLSizeMake(W,H,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    [e endEncoding]; [cmd endCommandBuffer];
    MTL4CommitOptions *opt=[MTL4CommitOptions new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    [opt addFeedbackHandler:^(id<MTL4CommitFeedback> f){ assert(!f.error); dispatch_semaphore_signal(done); }];
    id<MTL4CommandBuffer> list[]={cmd};
    [queue commit:list count:1 options:opt];
    assert(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))==0);
    // Capture/retain views and argument table through completion.
    assert(swizzled && linear && table);
    return output;
}

static void testPolicy(void) {
    for (NSUInteger i=0;i<sizeof(g_pfv_srgb)/sizeof(g_pfv_srgb[0]);++i) {
        pfv_pair f=g_pfv_srgb[i];
        assert(!tex_need_pfv(f.a,f.a) && !tex_need_pfv(f.b,f.b));
        assert(!tex_need_pfv(f.a,f.b) && !tex_need_pfv(f.b,f.a));
        assert(pf_srgb_linear(f.b)==f.a);
    }
    assert(tex_need_pfv(MTLPixelFormatRGBA8Unorm,MTLPixelFormatRGBA8Uint));
    assert(tex_need_pfv(MTLPixelFormatRGBA8Unorm,MTLPixelFormatDepth32Float));
    const MTLTextureUsage basic=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
    const MTLTextureUsage full=basic|MTLTextureUsagePixelFormatView;
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                   width:W height:H mipmapped:NO];
    d.usage=full;
    d.storageMode=MTLStorageModePrivate;
    assert(g3TextureUsageForSurface(G3TextureExactColor,YES,d,NO)==basic);
    assert(g3TextureUsageForSurface(G3TextureAdaptive,YES,d,NO)==basic);
    assert(g3TextureUsageForSurface(G3TextureLegacy,YES,d,NO)==full);
    assert(g3TextureUsageForSurface(G3TextureExactColor,NO,d,NO)==full);
    assert(g3TextureUsageForSurface(G3TextureExactColor,YES,d,YES)==full);
    d.textureType=MTLTextureType2DMultisample; d.sampleCount=4;
    assert(g3TextureUsageForSurface(G3TextureAdaptive,YES,d,NO)==full);
    d.textureType=MTLTextureType2D; d.sampleCount=1;
    d.storageMode=MTLStorageModeShared;
    assert(g3TextureUsageForSurface(G3TextureAdaptive,YES,d,NO)==full);
    d.storageMode=MTLStorageModePrivate;
    d.usage|=MTLTextureUsageShaderWrite;
    assert(g3TextureUsageForSurface(G3TextureAdaptive,YES,d,NO)==d.usage);
    const char *reason;
    assert(g3TextureUsageModeFor(NULL,YES,&reason)==G3TextureLegacy && !strcmp(reason,"none"));
    const char *macDefault=g3MacPlayTextureRequest(NULL);
    assert(g3TextureUsageModeFor(macDefault,YES,&reason)==G3TextureExactColor && !strcmp(reason,"none"));
    assert(g3TextureUsageModeFor(macDefault,NO,&reason)==G3TextureLegacy && !strcmp(reason,"requires-Apple5"));
    assert(g3TextureUsageModeFor(g3MacPlayTextureRequest("legacy"),YES,&reason)==G3TextureLegacy && !strcmp(reason,"none"));
    assert(g3TextureUsageModeFor(g3MacPlayTextureRequest("adaptive"),YES,&reason)==G3TextureAdaptive && !strcmp(reason,"none"));
    assert(g3TextureUsageModeFor(g3MacPlayTextureRequest(""),YES,&reason)==G3TextureLegacy && !strcmp(reason,"invalid-mode"));
    assert(g3TextureUsageModeFor("adaptive",NO,&reason)==G3TextureLegacy && !strcmp(reason,"requires-Apple5"));
    assert(g3TextureUsageModeFor("unknown",YES,&reason)==G3TextureLegacy && !strcmp(reason,"invalid-mode"));
    NSUInteger bytes=0;
    assert(g3TextureSurfaceBytes(1280,720,2,&bytes) && bytes==1280*720*8);
    assert(!g3TextureSurfaceBytes(NSUIntegerMax,720,2,&bytes));
}

int main(int argc,const char **argv) { @autoreleasepool {
    assert(argc==2);
    testPolicy();
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (![d supportsFamily:MTLGPUFamilyMetal4] || ![d supportsFamily:MTLGPUFamilyApple5]) return 77;
    id<MTLLibrary> lib=[d newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:NULL];
    assert(lib);
    for (unsigned s=1;s<=2;s++) {
        id<MTLBuffer> a=render(d,lib,s,YES), b=render(d,lib,s,NO);
        assert(!memcmp(a.contents,b.contents,a.length));
        const float *p=b.contents;
        assert(p[0]>p[2] && p[1]>0 && p[3]==1);
    }
    puts("PASS: 8192 identical Metal 4 1x/2x colors after sRGB/load, resolve and swizzled read");
} }
