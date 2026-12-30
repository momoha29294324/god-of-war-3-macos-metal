// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import "QueueOrder.h"
#import "DepthResolve.h"
#include <stdio.h>

#define NEED(x) do { if (!(x)) { fprintf(stderr,"depth fixture line %u: %s\n",__LINE__,#x); return NO; } } while (0)

static BOOL depthCase(id<MTLDevice> dev,id<MTLLibrary> library,unsigned samples) {
    NSError *error=nil;
    id<MTL4Compiler> compiler=[dev newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    MTL4ComputePipelineDescriptor *p=[MTL4ComputePipelineDescriptor new];
    MTL4LibraryFunctionDescriptor *fd=[MTL4LibraryFunctionDescriptor new];
    fd.library=library; fd.name=samples==1 ? @"g3_read_depth_single" : @"g3_read_depth";
    p.computeFunctionDescriptor=fd;
    id<MTLComputePipelineState> cs=[compiler newComputePipelineStateWithDescriptor:p compilerTaskOptions:nil error:&error];
    if (!cs) NSLog(@"%@",error);
    NEED(cs);
    fd.name=samples==1 ? @"g3_depth_only_single" : @"g3_depth_only_msaa";
    p.computeFunctionDescriptor=fd;
    id<MTLComputePipelineState> only=[compiler newComputePipelineStateWithDescriptor:p compilerTaskOptions:nil error:&error];
    NEED(only);
    MTLTextureDescriptor *z=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatDepth32Float_Stencil8
                                                                             width:4 height:4 mipmapped:NO];
    z.sampleCount=samples; z.textureType=samples==1 ? MTLTextureType2D : MTLTextureType2DMultisample;
    z.storageMode=MTLStorageModePrivate;
    z.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
    id<MTLTexture> source=[dev newTextureWithDescriptor:z];
    id<MTLTexture> stencil=[source newTextureViewWithPixelFormat:MTLPixelFormatX32_Stencil8];
    MTLTextureDescriptor *out=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatR32Float
                                                                               width:4 height:4 mipmapped:NO];
    out.storageMode=MTLStorageModeShared;
    out.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
    id<MTLTexture> depthOut=[dev newTextureWithDescriptor:out];
    id<MTLTexture> onlyOut=[dev newTextureWithDescriptor:out];
    out.pixelFormat=MTLPixelFormatR8Unorm;
    id<MTLTexture> maskOut=[dev newTextureWithDescriptor:out];
    id<MTL4CommandQueue> q=[dev newMTL4CommandQueue];
    id<MTL4CommandBuffer> cmd=[dev newCommandBuffer];
    id<MTL4CommandAllocator> alloc=[dev newCommandAllocator];
    id<MTLResidencySet> resources=[dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    MTL4ArgumentTableDescriptor *tableDesc=[MTL4ArgumentTableDescriptor new];
    tableDesc.maxTextureBindCount=4;
    id<MTL4ArgumentTable> args=[dev newArgumentTableWithDescriptor:tableDesc error:&error];
    tableDesc.maxTextureBindCount=2;
    id<MTL4ArgumentTable> onlyArgs=[dev newArgumentTableWithDescriptor:tableDesc error:&error];
    NEED(onlyArgs && onlyOut);
    [resources addAllocation:onlyOut];
    NEED(source && stencil && depthOut && maskOut && q && cmd && alloc && resources && args);
    NEED(source.sampleCount==samples && stencil.sampleCount==samples);
    G3DepthResolve cache={source,YES};
    NEED(g3DepthResolved(&cache,source,YES) && g3DepthResolved(&cache,source,NO));
    NEED(!g3DepthResolved(&cache,stencil,NO) && !g3DepthResolved(&cache,depthOut,NO));
    g3DepthWritten(&cache,depthOut,NO);
    NEED(g3DepthResolved(&cache,source,YES));
    g3DepthWritten(&cache,stencil,YES);
    NEED(g3DepthResolved(&cache,source,NO) && !g3DepthResolved(&cache,source,YES));
    g3DepthWritten(&cache,source,NO);
    NEED(!g3DepthResolved(&cache,source,NO));
    [resources addAllocation:source]; [resources addAllocation:depthOut]; [resources addAllocation:maskOut];
    [resources commit];
    [cmd beginCommandBufferWithAllocator:alloc]; [cmd useResidencySet:resources];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.depthAttachment.texture=pass.stencilAttachment.texture=source;
    pass.depthAttachment.loadAction=pass.stencilAttachment.loadAction=MTLLoadActionClear;
    pass.depthAttachment.storeAction=pass.stencilAttachment.storeAction=MTLStoreActionStore;
    pass.depthAttachment.clearDepth=0.625;
    pass.stencilAttachment.clearStencil=91;
    id<MTL4RenderCommandEncoder> clear=[cmd renderCommandEncoderWithDescriptor:pass];
    NEED(clear); orderedRender(clear); [clear endEncoding];
    [args setTexture:source.gpuResourceID atIndex:0]; [args setTexture:stencil.gpuResourceID atIndex:1];
    [args setTexture:depthOut.gpuResourceID atIndex:2]; [args setTexture:maskOut.gpuResourceID atIndex:3];
    id<MTL4ComputeCommandEncoder> encoder=[cmd computeCommandEncoder];
    NEED(encoder); orderedCompute(encoder);
    [encoder setComputePipelineState:cs]; [encoder setArgumentTable:args];
    [encoder dispatchThreads:MTLSizeMake(4,4,1) threadsPerThreadgroup:MTLSizeMake(4,4,1)];
    [encoder endEncoding];
    [onlyArgs setTexture:source.gpuResourceID atIndex:0];
    [onlyArgs setTexture:onlyOut.gpuResourceID atIndex:1];
    encoder=[cmd computeCommandEncoder];
    NEED(encoder); orderedCompute(encoder);
    [encoder setComputePipelineState:only]; [encoder setArgumentTable:onlyArgs];
    [encoder dispatchThreads:MTLSizeMake(4,4,1) threadsPerThreadgroup:MTLSizeMake(4,4,1)];
    [encoder endEncoding]; [cmd endCommandBuffer];
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block NSError *failure=nil;
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> fb){ failure=fb.error; dispatch_semaphore_signal(done); }];
    const id<MTL4CommandBuffer> batch[]={cmd}; [q commit:batch count:1 options:options];
    NEED(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    if (failure) NSLog(@"%@",failure);
    NEED(!failure);
    float depths[16]; uint8_t masks[16];
    [depthOut getBytes:depths bytesPerRow:4*sizeof(float) fromRegion:MTLRegionMake2D(0,0,4,4) mipmapLevel:0];
    [maskOut getBytes:masks bytesPerRow:4 fromRegion:MTLRegionMake2D(0,0,4,4) mipmapLevel:0];
    float resolved[16];
    [onlyOut getBytes:resolved bytesPerRow:4*sizeof(float) fromRegion:MTLRegionMake2D(0,0,4,4) mipmapLevel:0];
    NEED(!memcmp(depths,resolved,sizeof(depths)));
    for (unsigned i=0;i<16;i++) NEED(depths[i]==0.625f && masks[i]==91);
    printf("PASS real %ux depth/stencil 16 pixels (0.625, 91)\n",samples);
    return YES;
}

int main(int argc,const char **argv) { @autoreleasepool {
    if (argc!=2) return 2;
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (![d supportsFamily:MTLGPUFamilyMetal4]) return 77;
    NSError *error=nil;
    id<MTLLibrary> lib=[d newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:&error];
    if (!lib) { NSLog(@"%@",error); return 3; }
    return depthCase(d,lib,1) && depthCase(d,lib,2) ? 0 : 1;
} }
