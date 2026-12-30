// SPDX-License-Identifier: GPL-2.0-or-later
// Fixed 1x depth/stencil workload. Only the optional encoder boundary changes.
#import <Foundation/Foundation.h>
#import "PassPlanner.h"
#import "QueueOrder.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static double submit(id<MTL4CommandQueue> queue,id<MTL4CommandBuffer> cmd) {
    [cmd endCommandBuffer];
    id<MTL4CommandBuffer> batch[]={cmd};
    MTL4CommitOptions *opt=[MTL4CommitOptions new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block double us=0;
    [opt addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        assert(!feedback.error);
        us=1e6*(feedback.GPUEndTime-feedback.GPUStartTime);
        dispatch_semaphore_signal(done);
    }];
    [queue commit:batch count:1 options:opt];
    long rc=dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC));
    assert(!rc && us>0);
    return us;
}

int main(int argc,char **argv) { @autoreleasepool {
    assert(argc==2);
    const NSUInteger w=1280,h=720,row=w*sizeof(float);
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    NSError *error=nil;
    NSURL *url=[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
    id<MTLLibrary> library=[device newLibraryWithURL:url error:&error];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    id<MTLResidencySet> set=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    assert(device && library && compiler && set && queue);
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatDepth32Float_Stencil8
        width:w height:h mipmapped:NO];
    d.storageMode=MTLStorageModePrivate;
    d.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
    id<MTLTexture> depth=[device newTextureWithDescriptor:d];
    id<MTLBuffer> depths=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];
    id<MTLBuffer> stencils=[device newBufferWithLength:w*h options:MTLResourceStorageModeShared];
    assert(depth && depths && stencils);
    [set addAllocation:depth];
    [set addAllocation:depths];
    [set addAllocation:stencils];
    [set commit];

    MTL4LibraryFunctionDescriptor *vs=[MTL4LibraryFunctionDescriptor new];
    vs.library=library;
    vs.name=@"vsDepth";
    MTL4RenderPipelineDescriptor *desc=[MTL4RenderPipelineDescriptor new];
    desc.vertexFunctionDescriptor=vs;
    desc.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
    desc.rasterSampleCount=1;
    id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    MTLDepthStencilDescriptor *ds=[MTLDepthStencilDescriptor new];
    ds.depthCompareFunction=MTLCompareFunctionLess;
    ds.depthWriteEnabled=YES;
    MTLStencilDescriptor *stencil=[MTLStencilDescriptor new];
    stencil.depthStencilPassOperation=MTLStencilOperationReplace;
    ds.frontFaceStencil=ds.backFaceStencil=stencil;
    id<MTLDepthStencilState> state=[device newDepthStencilStateWithDescriptor:ds];
    assert(pipeline && state);

    NSData *originalDepth=nil,*originalStencil=nil;
    // Alternate ABBA and BAAB. Each draw advances Z and writes its own stencil value.
    for(unsigned trial=0;trial<104;++trial) @autoreleasepool {
        BOOL continuous=(trial%4==1 || trial%4==2) ^ ((trial/4)&1);
        unsigned step=continuous ? 256 : 128;
        id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
        id<MTL4CommandBuffer> cmd=[device newCommandBuffer];
        [cmd beginCommandBufferWithAllocator:allocator];
        [cmd useResidencySet:set];
        for(unsigned i=0;i<256;i+=step) {
            MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
            g3LoadDepth(pass,depth,YES,g3ClearValues(1.f,0x12));
            if (i) pass.depthAttachment.loadAction=pass.stencilAttachment.loadAction=MTLLoadActionLoad;
            pass.depthAttachment.storeAction=pass.stencilAttachment.storeAction=MTLStoreActionStore;
            id<MTL4RenderCommandEncoder> e=[cmd renderCommandEncoderWithDescriptor:pass];
            assert(e);
            orderedRender(e);
            [e setRenderPipelineState:pipeline];
            [e setDepthStencilState:state];
            for(unsigned j=i;j<i+step;j++) {
                [e setScissorRect:(MTLScissorRect){(j*97)%1120,(j*37)%630,160,90}];
                [e setStencilReferenceValue:j];
                [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:3*j vertexCount:3];
            }
            [e endEncoding];
        }
        double gpu=submit(queue,cmd);

        // Keep validation readback outside the timed command buffer.
        cmd=[device newCommandBuffer];
        [cmd beginCommandBufferWithAllocator:allocator];
        [cmd useResidencySet:set];
        id<MTL4ComputeCommandEncoder> blit=[cmd computeCommandEncoder];
        orderedCompute(blit);
        [blit copyFromTexture:depth sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0}
            sourceSize:(MTLSize){w,h,1} toBuffer:depths destinationOffset:0 destinationBytesPerRow:row
            destinationBytesPerImage:row*h options:MTLBlitOptionDepthFromDepthStencil];
        [blit copyFromTexture:depth sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0}
            sourceSize:(MTLSize){w,h,1} toBuffer:stencils destinationOffset:0 destinationBytesPerRow:w
            destinationBytesPerImage:w*h options:MTLBlitOptionStencilFromDepthStencil];
        [blit endEncoding];
        submit(queue,cmd);
        if (!trial) {
            const float *z=depths.contents;
            const uint8_t *s=stencils.contents;
            assert(z[0]<1.f && z[w*h-1]==1.f && s[0]==0 && s[w*h-1]==0x12);
            unsigned last=(255*37%630)*w+255*97%1120;
            assert(z[last]<.15f && s[last]==255);
            originalDepth=[NSData dataWithBytes:depths.contents length:row*h];
            originalStencil=[NSData dataWithBytes:stencils.contents length:w*h];
        }
        assert(!memcmp(originalDepth.bytes,depths.contents,row*h));
        assert(!memcmp(originalStencil.bytes,stencils.contents,w*h));
        printf("%u %d %.5f\n",trial,continuous,gpu);
    }
    return 0;
}}
