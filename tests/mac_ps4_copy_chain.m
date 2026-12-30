// SPDX-License-Identifier: GPL-2.0-or-later
#import "PS4NativeCopyChain.h"

static BOOL run(id<MTLDevice> device,BOOL chain,unsigned left,unsigned top,unsigned w,unsigned h) {
    enum { W=23,H=15,R=W*4,CopyRow=256 };
    uint8_t input[H*R], output[H*R], clear[H*R];
    for (unsigned i=0;i<sizeof(input);++i) input[i]=(uint8_t)(i*37u+i/13u);
    memset(clear,0x77,sizeof(clear));
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB
        width:W height:H mipmapped:NO];
    d.storageMode=MTLStorageModeShared;
    d.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> from=[device newTextureWithDescriptor:d];
    d.pixelFormat=MTLPixelFormatRGBA8Uint;
    id<MTLTexture> to=[device newTextureWithDescriptor:d];
    id<MTLBuffer> bytes=[device newBufferWithLength:CopyRow*h options:MTLResourceStorageModePrivate];
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTL4CommandQueue> q=[device newMTL4CommandQueue];
    id<MTL4CommandBuffer> cb=[device newCommandBuffer];
    NSError *error=nil;
    id<MTLResidencySet> resident=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"copy chain %d failed at %d (%s)\n",chain,__LINE__,#x); return NO; } } while (0)
    CHECK(from && to && bytes && allocator && q && cb && resident);
    MTLRegion full=MTLRegionMake2D(0,0,W,H),region=MTLRegionMake2D(left,top,w,h);
    [from replaceRegion:full mipmapLevel:0 withBytes:input bytesPerRow:R];
    [to replaceRegion:full mipmapLevel:0 withBytes:clear bytesPerRow:R];
    [resident addAllocation:from]; [resident addAllocation:to]; [resident addAllocation:bytes]; [resident commit];
    [cb beginCommandBufferWithAllocator:allocator];
    [cb useResidencySet:resident];
    id<MTL4ComputeCommandEncoder> e=[cb computeCommandEncoder]; CHECK(e);
    orderedCompute(e);
    g3CopyDisplayFirst(e,from,region,bytes,CopyRow);
    if (chain) g3PS4CopyChainBarrier(e);
    else { [e endEncoding]; e=[cb computeCommandEncoder]; CHECK(e); orderedCompute(e); }
    g3CopyDisplaySecond(e,bytes,CopyRow,region,to);
    [e endEncoding];
    [cb endCommandBuffer];
    dispatch_semaphore_t complete=dispatch_semaphore_create(0);
    __block NSError *failure=nil;
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> f) { failure=f.error; dispatch_semaphore_signal(complete); }];
    const id<MTL4CommandBuffer> list[]={cb};
    [q commit:list count:1 options:options];
    CHECK(!dispatch_semaphore_wait(complete,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)) && !failure);
    [to getBytes:output bytesPerRow:R fromRegion:full mipmapLevel:0];
    for (unsigned y=0;y<H;++y) for (unsigned x=0;x<W;++x) {
        const uint8_t *expected=(x>=left && x<left+w && y>=top && y<top+h) ? input : clear;
        CHECK(!memcmp(output+y*R+x*4,expected+y*R+x*4,4));
    }
#undef CHECK
    return YES;
}

int main(void) {
    @autoreleasepool {
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        if (![device supportsFamily:MTLGPUFamilyMetal4]) return 77;
        for (unsigned mode=0;mode<2;++mode)
            if (!run(device,mode,0,0,23,15) || !run(device,mode,2,3,13,7) || !run(device,mode,22,14,1,1))
                return 1;
        puts("PASS: two- and one-encoder Metal 4 copies reproduce all raw BGRA bytes, preserve untouched padded subregions");
        return 0;
    }
}
