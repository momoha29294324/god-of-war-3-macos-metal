// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import "QueueOrder.h"
#include <assert.h>
#include <stdio.h>

int main(int argc,char **argv) { @autoreleasepool {
    assert(argc==2);
    id<MTLDevice> dev=MTLCreateSystemDefaultDevice();
    NSURL *url=[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
    id<MTLLibrary> lib=[dev newLibraryWithURL:url error:NULL];
    id<MTL4Compiler> compiler=[dev newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:NULL];
    id<MTLResidencySet> set=[dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    id<MTL4CommandQueue> queue=[dev newMTL4CommandQueue];
    id<MTL4CommandAllocator> allocator=[dev newCommandAllocator];
    id<MTL4CommandBuffer> cmd=[dev newCommandBuffer];
    [cmd beginCommandBufferWithAllocator:allocator];
    [cmd useResidencySet:set];
    enum { W=256, H=128, N=W*H };
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB
                                                        width:W height:H mipmapped:NO];
    d.usage=MTLTextureUsagePixelFormatView|MTLTextureUsageRenderTarget;
    d.storageMode=MTLStorageModeShared;
    id<MTLTexture> base=[dev newTextureWithDescriptor:d];
    id<MTLTexture> color=[base newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm];
    d.textureType=MTLTextureType3D;
    d.width=d.height=d.depth=32;
    d.pixelFormat=MTLPixelFormatRGBA8Unorm;
    d.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> lut=[dev newTextureWithDescriptor:d];
    assert(lut && color);
    [set addAllocation:base];
    [set addAllocation:lut];
    // Use different functions of each channel to detect both BGR swaps.
    static uint8_t pixels[N][4],table[N][4];
    for (unsigned i=0;i<N;++i) {
        for (unsigned j=0;j<3;++j) {
            unsigned value=(i>>(5*j))&31;
            pixels[i][j]=(value*255+15)/31;
            table[i][j]=(value*7+11*j);
        }
        pixels[i][3]=i;
    }
    MTLRegion full=MTLRegionMake2D(0,0,W,H);
    [base replaceRegion:full mipmapLevel:0 withBytes:pixels bytesPerRow:4*W];
    [lut replaceRegion:MTLRegionMake3D(0,0,0,32,32,32) mipmapLevel:0 slice:0
             withBytes:table bytesPerRow:128 bytesPerImage:4096];
    MTLSamplerDescriptor *sd=[MTLSamplerDescriptor new];
    sd.supportArgumentBuffers=YES;
    __attribute__((objc_precise_lifetime)) id<MTLSamplerState> point=[dev newSamplerStateWithDescriptor:sd];
    MTL4LibraryFunctionDescriptor *vs=[MTL4LibraryFunctionDescriptor new],*fs=[MTL4LibraryFunctionDescriptor new];
    vs.library=fs.library=lib;
    vs.name=@"vs";
    fs.name=@"g3_grade_fetch";
    MTL4RenderPipelineDescriptor *p=[MTL4RenderPipelineDescriptor new];
    p.vertexFunctionDescriptor=vs;
    p.fragmentFunctionDescriptor=fs;
    p.colorAttachments[0].pixelFormat=color.pixelFormat;
    p.colorAttachments[0].writeMask=MTLColorWriteMaskRed|MTLColorWriteMaskGreen|MTLColorWriteMaskBlue;
    p.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
    id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:p compilerTaskOptions:nil error:NULL];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount=layout.maxSamplerStateBindCount=2;
    id<MTL4ArgumentTable> args=[dev newArgumentTableWithDescriptor:layout error:NULL];
    assert(pipeline && args && point);
    [args setTexture:lut.gpuResourceID atIndex:1];
    [args setSamplerState:point.gpuResourceID atIndex:1];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=color;
    pass.colorAttachments[0].loadAction=MTLLoadActionLoad;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    id<MTL4RenderCommandEncoder> enc=[cmd renderCommandEncoderWithDescriptor:pass];
    g3OrderDraw(enc,NO);
    [enc setRenderPipelineState:pipeline];
    [enc setArgumentTable:args atStages:MTLRenderStageFragment];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [enc endEncoding];
    [set commit];
    [cmd endCommandBuffer];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        assert(!feedback.error);
        dispatch_semaphore_signal(done);
    }];
    id<MTL4CommandBuffer> batch[]={cmd};
    [queue commit:batch count:1 options:options];
    assert(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    [base getBytes:pixels bytesPerRow:4*W fromRegion:full mipmapLevel:0];
    for (unsigned i=0;i<N;++i)
        assert(!memcmp(pixels[i],table[i],3) && pixels[i][3]==(uint8_t)i);
    puts("PASS: 32768 colors, unorm attachment and preserved alpha");
} }
