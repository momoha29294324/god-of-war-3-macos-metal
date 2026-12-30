// SPDX-License-Identifier: GPL-2.0-or-later
// Adapted from tests/test_stencil_plane.mm to exercise the actual Metal 4 pass planner.
#import <Foundation/Foundation.h>
#import "PassPlanner.h"
#import "QueueOrder.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc,char **argv) { @autoreleasepool {
    assert(argc==2);
    const uint32_t projection=0x00200299;
    assert(g3StencilOnly(projection,0,0,NO,NO));
    assert(!g3StencilOnly(projection,0,0,YES,NO));
    assert(g3StencilOnly(projection & ~8u,0,0,YES,NO));
    assert(!g3StencilOnly(projection,0,0,NO,YES));
    assert(!g3StencilOnly(projection,1,0,NO,NO));
    assert(!g3StencilOnly(projection,0,1,NO,NO));
    assert(!g3StencilOnly(projection|2,0,0,NO,NO));
    assert(!g3StencilOnly(projection|4,0,0,NO,NO));
    assert(!g3StencilOnly(projection&~1u,0,0,NO,NO));
    const NSUInteger w=64,h=64,row=256;
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    NSError *error=nil;
    NSURL *url=[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
    id<MTLLibrary> library=[device newLibraryWithURL:url error:&error];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    id<MTLResidencySet> set=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    assert(device && library && compiler && set);
    id<MTLTexture> (^make_texture)(MTLPixelFormat)=^id<MTLTexture>(MTLPixelFormat format) {
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:w height:h mipmapped:NO];
        d.storageMode=MTLStorageModePrivate;
        d.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
        id<MTLTexture> t=[device newTextureWithDescriptor:d];
        assert(t);
        [set addAllocation:t];
        return t;
    };
    id<MTLTexture> depth=make_texture(MTLPixelFormatDepth32Float_Stencil8);
    MTL4LibraryFunctionDescriptor *vs=[MTL4LibraryFunctionDescriptor new], *fs=[MTL4LibraryFunctionDescriptor new];
    vs.library=fs.library=library;
    vs.name=@"vs";
    fs.name=@"fs";
    MTL4RenderPipelineDescriptor *desc=[MTL4RenderPipelineDescriptor new];
    desc.vertexFunctionDescriptor=vs;
    desc.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
    desc.rasterSampleCount=1;
    id<MTLRenderPipelineState> mask_pipeline=[compiler newRenderPipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    assert(mask_pipeline);
    desc.fragmentFunctionDescriptor=fs;
    MTL4RenderPipelineColorAttachmentDescriptor *a=desc.colorAttachments[0];
    a.pixelFormat=MTLPixelFormatRGBA8Unorm;
    a.writeMask=MTLColorWriteMaskBlue;
    a.blendingState=MTL4BlendStateEnabled;
    a.sourceRGBBlendFactor=a.destinationRGBBlendFactor=MTLBlendFactorOne;
    a.rgbBlendOperation=MTLBlendOperationMin;
    id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    assert(pipeline);
    __auto_type ds=[MTLDepthStencilDescriptor new];ds.depthCompareFunction=MTLCompareFunctionAlways;ds.depthWriteEnabled=NO;
    __auto_type stencil=[MTLStencilDescriptor new];stencil.stencilCompareFunction=MTLCompareFunctionAlways;
    stencil.depthStencilPassOperation=MTLStencilOperationReplace;stencil.writeMask=0xff;
    ds.frontFaceStencil=ds.backFaceStencil=stencil;
    __auto_type mask_state=[device newDepthStencilStateWithDescriptor:ds];assert(mask_state);
    stencil=[MTLStencilDescriptor new];stencil.stencilCompareFunction=MTLCompareFunctionEqual;
    stencil.readMask=0x5f;stencil.writeMask=0xff;
    ds.frontFaceStencil=ds.backFaceStencil=stencil;
    __auto_type test_state=[device newDepthStencilStateWithDescriptor:ds];assert(test_state);

    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTL4CommandBuffer> cmd=[device newCommandBuffer];
    [cmd beginCommandBufferWithAllocator:allocator];
    [cmd useResidencySet:set];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    id<MTLTexture> other=make_texture(MTLPixelFormatDepth32Float_Stencil8);
    // The first draw covers half of the texture. All 4096 pixels, including
    // the untouched half, must observe the clear after the projection.
    assert(g3CanFoldDepth(depth,depth,YES,NO,w/2,h));
    assert(!g3CanFoldDepth(depth,other,YES,NO,w/2,h));
    assert(!g3CanFoldDepth(depth,depth,YES,YES,w/2,h));
    assert(!g3CanFoldDepth(depth,depth,NO,NO,w/2,h));
    assert(!g3CanFoldDepth(depth,depth,YES,NO,w+1,h));
    assert(!g3CanFoldDepth(depth,depth,YES,NO,0,h));
    assert(g3CanFoldDepth(depth,depth,NO,NO,w,h));
    assert(g3SealQueryPrefix(0,64,64));
    assert(!g3SealQueryPrefix(0,63,63) && !g3SealQueryPrefix(0,65,64));
    assert(!g3SealQueryPrefix(1,128,128));
    assert(g3KeepShadowRun(511,NO,NO));
    assert(!g3KeepShadowRun(512,NO,NO));
    assert(!g3KeepShadowRun(73,YES,NO));
    assert(!g3KeepShadowRun(73,NO,YES));
    assert(g3KeepQuadRun(255,NO,NO));
    assert(!g3KeepQuadRun(256,NO,NO));
    assert(!g3KeepQuadRun(64,YES,NO));
    assert(!g3KeepQuadRun(64,NO,YES));
    assert(!g3SplitTail(0,128,2,NO));
    assert(!g3SplitTail(128,127,2,NO));
    assert(g3SplitTail(128,128,2,NO)==64);
    assert(g3SplitTail(128,12,1,NO)==32);
    assert(g3SplitTail(128,12,2,YES)==32);
    g3TagScene(depth,(G3PlayExtent){128,96});
    assert(g3CanFoldDepth(depth,depth,NO,NO,128,96));
    assert(!g3CanFoldDepth(depth,depth,NO,YES,128,96));
    assert(!g3CanFoldDepth(depth,depth,NO,NO,w,h));
    assert(g3CanFoldDepth(depth,depth,YES,NO,128,48));
    // A clear followed by a full replacement may drop both stores. The
    // replacement is folded into the masked pass below, including its holes.
    g3LoadDepth(pass,depth,YES,g3ClearValues(.125f,0x77));
    pass.depthAttachment.storeAction=pass.stencilAttachment.storeAction=MTLStoreActionUnknown;
    id<MTL4RenderCommandEncoder> first=[cmd renderCommandEncoderWithDescriptor:pass];
    orderedRender(first);
    g3EndDepth(first,YES,YES,YES);
    [first endEncoding];
    // Compare a standalone clear before an unrelated color fill with a
    // clear folded into the masked draw after the fill. Keep the two
    // results alive to compare every depth and stencil texel.
    id<MTL4RenderCommandEncoder> encoder;
    for (unsigned folded=0;folded<2;++folded) {
        id<MTLTexture> z=folded ? depth : other;
        G3Clear clear=g3ClearValues(.618f,0x12);
        if (!folded) {
            pass=[MTL4RenderPassDescriptor new];
            g3LoadDepth(pass,z,YES,clear);
            encoder=[cmd renderCommandEncoderWithDescriptor:pass];
            orderedRender(encoder);
            [encoder endEncoding];
        }
        pass=[MTL4RenderPassDescriptor new];
        pass.colorAttachments[0].texture=make_texture(MTLPixelFormatRGBA8Unorm);
        pass.colorAttachments[0].loadAction=MTLLoadActionClear;
        pass.colorAttachments[0].clearColor=MTLClearColorMake(.3,.4,.5,.6);
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
        encoder=[cmd renderCommandEncoderWithDescriptor:pass];
        orderedRender(encoder);
        [encoder endEncoding];
        pass=[MTL4RenderPassDescriptor new];
        g3LoadDepth(pass,z,YES,folded ? clear : (G3Clear){0});
        encoder=[cmd renderCommandEncoderWithDescriptor:pass];
        orderedRender(encoder);
        [encoder setRenderPipelineState:mask_pipeline];
        [encoder setDepthStencilState:mask_state];
        [encoder setStencilReferenceValue:0x34];
        [encoder setScissorRect:(MTLScissorRect){0,0,w/2,h}];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        [encoder endEncoding];
    }
    id<MTLBuffer> colors[2];
    for(unsigned i=0;i<2;++i) {
        id<MTLTexture> color=make_texture(MTLPixelFormatRGBA8Unorm);colors[i]=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];
        pass=[MTL4RenderPassDescriptor new];
        pass.colorAttachments[0].texture=color;pass.colorAttachments[0].loadAction=MTLLoadActionClear;
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;pass.colorAttachments[0].clearColor=MTLClearColorMake(.8,.6,.4,.2);

        [set addAllocation:colors[i]];
        g3LoadPlanes(pass,depth,!i,YES,(G3Clear){0});
        assert((pass.depthAttachment.texture!=nil)==!i);
        assert(pass.stencilAttachment.texture==depth);
        if (!i) pass.depthAttachment.storeAction=MTLStoreActionUnknown;
        pass.stencilAttachment.storeAction=MTLStoreActionUnknown;
        encoder=[cmd renderCommandEncoderWithDescriptor:pass];
        orderedRender(encoder);
        [encoder setRenderPipelineState:pipeline];
        [encoder setDepthStencilState:test_state];
        [encoder setStencilReferenceValue:0x12];
        [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
        g3EndDepth(encoder,!i,YES,NO);
        [encoder endEncoding];
        __auto_type blit=[cmd computeCommandEncoder]; orderedCompute(blit);
        [blit copyFromTexture:color sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0} sourceSize:(MTLSize){w,h,1} toBuffer:colors[i] destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:row*h];[blit endEncoding];
    }
    __auto_type depths=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];
    __auto_type stencils=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];__auto_type blit=[cmd computeCommandEncoder]; orderedCompute(blit);
    [blit copyFromTexture:depth sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0} sourceSize:(MTLSize){w,h,1} toBuffer:depths destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:row*h options:MTLBlitOptionDepthFromDepthStencil];
    [blit copyFromTexture:depth sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0} sourceSize:(MTLSize){w,h,1} toBuffer:stencils destinationOffset:0 destinationBytesPerRow:row destinationBytesPerImage:row*h options:MTLBlitOptionStencilFromDepthStencil];[blit endEncoding];

    id<MTLBuffer> originalDepth=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];
    id<MTLBuffer> originalStencil=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];
    blit=[cmd computeCommandEncoder];
    orderedCompute(blit);
    [blit copyFromTexture:other sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0}
               sourceSize:(MTLSize){w,h,1} toBuffer:originalDepth destinationOffset:0
   destinationBytesPerRow:row destinationBytesPerImage:row*h options:MTLBlitOptionDepthFromDepthStencil];
    [blit copyFromTexture:other sourceSlice:0 sourceLevel:0 sourceOrigin:(MTLOrigin){0,0,0}
               sourceSize:(MTLSize){w,h,1} toBuffer:originalStencil destinationOffset:0
   destinationBytesPerRow:row destinationBytesPerImage:row*h options:MTLBlitOptionStencilFromDepthStencil];
    [blit endEncoding];
    [set addAllocation:originalDepth];
    [set addAllocation:originalStencil];
    [set addAllocation:depths];
    [set addAllocation:stencils];
    [set commit];
    [cmd endCommandBuffer];
    id<MTL4CommandBuffer> batch[]={cmd};
    MTL4CommitOptions *opt=[MTL4CommitOptions new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    [opt addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        assert(!feedback.error);
        dispatch_semaphore_signal(done);
    }];
    [queue commit:batch count:1 options:opt];
    assert(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))==0);
    assert(!memcmp(colors[0].contents,colors[1].contents,row*h));
    assert(!memcmp(depths.contents,originalDepth.contents,row*h));
    for (NSUInteger y=0;y<h;++y)
        assert(!memcmp((char *)stencils.contents+y*row,(char *)originalStencil.contents+y*row,w));
    for(NSUInteger y=0;y<h;++y) for(NSUInteger x=0;x<w;++x) {
        const unsigned char *rgba=(const unsigned char*)colors[1].contents+y*row+x*4;
        assert(abs((int)(rgba[0])-204)<=1 && abs((int)(rgba[1])-153)<=1 && abs((int)(rgba[3])-51)<=1);
        assert(abs((int)(rgba[2])-(x<w/2?102:64))<=1);
        assert(((const unsigned char*)stencils.contents)[y*row+x]==(x<w/2?0x34:0x12));
        assert(((const float*)depths.contents)[y*w+x]==.618f);
    }
    puts("PASS: 4096 identical masked MIN pixels; depth and stencil preserved with depth plane omitted");
} }
