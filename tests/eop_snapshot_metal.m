// SPDX-License-Identifier: GPL-2.0-or-later
#import <Metal/Metal.h>
#import "MetalSubmit.h"
#include "EopWriter.h"
#import "EopSnapshots.inc"
#define MUST(v) do { if (!(v)) { fprintf(stderr,"snapshot proof failed line %d: %s\n",__LINE__,#v); return 1; } } while (0)
static BOOL transfer(id<MTLDevice>d,id<MTL4CommandQueue>q,id<MTLTexture>a,id<MTLTexture>b) {
    NSError *err=nil;
    id<MTL4CommandAllocator> alloc=[d newCommandAllocator];
    id<MTL4CommandBuffer> cmd=[d newCommandBuffer];
    id<MTLResidencySet> refs=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&err];
    if (!alloc || !cmd || !refs) return NO;
    [refs addAllocation:a]; [refs addAllocation:b]; [refs commit];
    [cmd beginCommandBufferWithAllocator:alloc]; [cmd useResidencySet:refs];
    id<MTL4ComputeCommandEncoder> blit=[cmd computeCommandEncoder];
    if (!blit) return NO;
    [blit copyFromTexture:a toTexture:b]; [blit endEncoding]; [cmd endCommandBuffer];
    dispatch_semaphore_t done=dispatch_semaphore_create(0); __block NSError *failure;
    MTL4CommitOptions *o=[MTL4CommitOptions new];
    [o addFeedbackHandler:^(id<MTL4CommitFeedback> f) { (void)alloc; (void)cmd; (void)refs; failure=f.error; dispatch_semaphore_signal(done); }];
    const id<MTL4CommandBuffer> buffers[]={cmd};
    return g3CommitMetal4(q,buffers,1,o,YES,NULL,nil,nil) &&
        !dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)) && !failure;
}
int main(void) { @autoreleasepool {
    id<MTLDevice>d=MTLCreateSystemDefaultDevice(); if (![d supportsFamily:MTLGPUFamilyMetal4]) return 77;
    id<MTL4CommandQueue>q=[d newMTL4CommandQueue];
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB width:4 height:4 mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    id<MTLTexture> source=[d newTextureWithDescriptor:desc], readback=[d newTextureWithDescriptor:desc];
    MUST(q && source && readback);
    MTLRegion region=MTLRegionMake2D(0,0,4,4);
    uint32_t original[16],next[16],result[16];
    for (unsigned i=0;i<16;i++) { original[i]=0xff011000+i; next[i]=~original[i]; }
    [source replaceRegion:region mipmapLevel:0 withBytes:original bytesPerRow:16];
    G3EopSnapshots *pool=[G3EopSnapshots new]; G3ObservedWriter w={.job=82,.storage=4,.write=13,.slot=0};
    G3EopSnapshot *e=[pool reserve:w source:source]; MUST(e);
    w=e->writer; MUST(![pool claim:w]);
    MUST(transfer(d,q,source,e->image));
    [pool complete:e key:w.snapshot ok:YES];
    G3ObservedWriter wrong=w; wrong.write++; MUST(![pool claim:wrong]);
    G3EopSnapshot *lease=[pool claim:w]; MUST(lease==e && ![pool claim:w]);
    [source replaceRegion:region mipmapLevel:0 withBytes:next bytesPerRow:16];
    G3EopSnapshot *busy[3];
    for (unsigned i=0;i<3;i++) { busy[i]=[pool reserve:w source:source]; MUST(busy[i] && busy[i]!=lease); }
    MUST(![pool reserve:w source:source]); // No recycling a still-pinned copy.
    [pool releaseRead:lease key:w.snapshot+1 ok:YES]; MUST(![pool reserve:w source:source]);
    MUST(transfer(d,q,lease->image,readback));
    [readback getBytes:result bytesPerRow:16 fromRegion:region mipmapLevel:0]; MUST(!memcmp(result,original,sizeof(result)));
    [pool releaseRead:lease key:w.snapshot ok:YES];
    G3EopSnapshot *fresh=[pool reserve:w source:source]; MUST(fresh && fresh->writer.snapshot!=w.snapshot);
    [pool complete:fresh key:fresh->writer.snapshot ok:NO]; MUST(![pool claim:fresh->writer] && ![pool claim:w]);
    puts("PASS immutable EOP pixels after original overwrite, generation, saturation, failed completion and lease reuse");
    return 0;
} }
