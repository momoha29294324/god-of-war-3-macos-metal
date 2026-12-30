// SPDX-License-Identifier: GPL-2.0-or-later
#import <Metal/Metal.h>
#import "MetalSubmit.h"
#include "VideoOutProducer.h"

static BOOL run(id<MTLDevice> device,BOOL cross,BOOL readerFirst) {
    enum { Width=4, Height=4, Row=256, Size=Row*Height };
    id<MTL4CommandQueue> writer=[device newMTL4CommandQueue];
    id<MTL4CommandQueue> reader=cross ? [device newMTL4CommandQueue] : writer;
    id<MTLSharedEvent> begin=[device newSharedEvent], ready=[device newSharedEvent], releaseRead=[device newSharedEvent];
#define CHECK(x) do { if (!(x)) { begin.signaledValue=1; releaseRead.signaledValue=1; \
    fprintf(stderr,"VideoOut GPU bridge %s:%d: %s\n",cross?"cross":"same",__LINE__,#x); return NO; } } while (0)
    CHECK(writer && reader && begin && ready && releaseRead);
    NSError *error=nil;
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
        width:Width height:Height mipmapped:NO];
    d.storageMode=MTLStorageModePrivate;
    d.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
    id<MTLTexture> image=[device newTextureWithDescriptor:d];
    id<MTLBuffer> pixels=[device newBufferWithLength:Size options:MTLResourceStorageModeShared];
    id<MTL4CommandAllocator> wa=[device newCommandAllocator],ra=[device newCommandAllocator];
    id<MTL4CommandBuffer> wc=[device newCommandBuffer],rc=[device newCommandBuffer];
    id<MTLResidencySet> wset=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTLResidencySet> rset=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    CHECK(image && pixels && wa && ra && wc && rc && wset && rset);
    memset(pixels.contents,0,pixels.length);
    [wset addAllocation:image]; [wset commit];
    [rset addAllocation:image]; [rset addAllocation:pixels]; [rset commit];

    const uint64_t writerID=1,readerID=cross?2:1,eventID=3;
    G3VideoProducer p={0};
    // Stable internal identities substitute for object addresses. The ObjC
    // objects stay pinned by this fixture until real GPU feedback.
    CHECK(g3VideoRegister(&p.order,0,1));
    uint64_t gen=p.order.slots[0].generation;
    G3VideoExpectation expected;
    G3VideoVersion write,unused;
    G3VideoRead lease;
    G3VideoDependency wait;
    CHECK(g3VideoJobAccept(&p)==1 && g3VideoExpect(&p,1,0,gen,&expected) && g3VideoJobBegin(&p,1));

    CHECK(g3VideoProducerWrite(&p,1,0,gen,&write));
    [wc beginCommandBufferWithAllocator:wa];
    [wc useResidencySet:wset];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=image;
    pass.colorAttachments[0].loadAction=MTLLoadActionClear;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    pass.colorAttachments[0].clearColor=MTLClearColorMake(1,0,1,1);
    id<MTL4RenderCommandEncoder> render=[wc renderCommandEncoderWithDescriptor:pass];
    CHECK(render!=nil);
    [render endEncoding];
    [wc endCommandBuffer];
    CHECK(g3VideoProducerSeal(&p,1,write));
    CHECK(!g3VideoAcquireExpected(&p,expected,readerID,&wait,&lease));

    dispatch_semaphore_t wrote=dispatch_semaphore_create(0),read=dispatch_semaphore_create(0);
    __block NSError *writeError=nil,*readError=nil;
    MTL4CommitOptions *wo=[MTL4CommitOptions new];
    [wo addFeedbackHandler:^(id<MTL4CommitFeedback> f) { writeError=f.error; dispatch_semaphore_signal(wrote); }];
    const id<MTL4CommandBuffer> writers[]={wc};
    CHECK(g3CommitMetal4(writer,writers,1,wo,YES,NULL,^{ [writer waitForEvent:begin value:1]; },^{
        [writer signalEvent:ready value:1];
    }));
    CHECK(g3VideoProducerEnqueued(&p,1,write,(G3VideoDependency){writerID,eventID,1}));
    CHECK(g3VideoJobEnd(&p,1) && g3VideoAcquireExpected(&p,expected,readerID,&wait,&lease));
    if (cross) CHECK(wait.queue==writerID && wait.event==eventID && wait.value==1);
    else CHECK(!wait.queue && !wait.event && !wait.value);

    [rc beginCommandBufferWithAllocator:ra];
    [rc useResidencySet:rset];
    id<MTL4ComputeCommandEncoder> copy=[rc computeCommandEncoder];
    CHECK(copy!=nil);
    [copy copyFromTexture:image sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
        sourceSize:MTLSizeMake(Width,Height,1) toBuffer:pixels destinationOffset:0
        destinationBytesPerRow:Row destinationBytesPerImage:Size];
    [copy endEncoding];
    [rc endCommandBuffer];
    MTL4CommitOptions *ro=[MTL4CommitOptions new];
    [ro addFeedbackHandler:^(id<MTL4CommitFeedback> f) { readError=f.error; dispatch_semaphore_signal(read); }];
    const id<MTL4CommandBuffer> readers[]={rc};
    CHECK(g3CommitMetal4(reader,readers,1,ro,YES,NULL,^{
        if (wait.event) [reader waitForEvent:ready value:wait.value];
        [reader waitForEvent:releaseRead value:1];
    },nil));

    if (readerFirst) {
        // Isolate the producer event: the reader's own hold is now open,
        // and its queue could otherwise read the unproduced texture.
        releaseRead.signaledValue=1;
        CHECK(dispatch_semaphore_wait(read,dispatch_time(DISPATCH_TIME_NOW,25*NSEC_PER_MSEC)));
        CHECK(!*(const uint32_t *)pixels.contents);
    }
    CHECK(dispatch_semaphore_wait(wrote,dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC)));
    begin.signaledValue=1;
    // A later wait on this very queue can defer its earlier feedback
    // callback. Prove producer progress by the explicit GPU event instead.
    for (unsigned poll=0;poll<200 && !ready.signaledValue;++poll)
        [NSThread sleepForTimeInterval:0.01];
    CHECK(ready.signaledValue==1);
    if (!readerFirst) {
        CHECK(dispatch_semaphore_wait(read,dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC)));
        CHECK(!*(const uint32_t *)pixels.contents);
    }
    CHECK(g3VideoJobAccept(&p)==2 && g3VideoJobBegin(&p,2));
    CHECK(!g3VideoProducerWrite(&p,2,0,gen,&unused) && !g3VideoRegister(&p.order,0,2));
    releaseRead.signaledValue=1;
    CHECK(!dispatch_semaphore_wait(wrote,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)) && !writeError);
    CHECK(!dispatch_semaphore_wait(read,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)) && !readError);
    for (unsigned y=0;y<Height;++y)
        for (unsigned x=0;x<Width;++x) {
            const uint8_t expectedPixel[4]={255,0,255,255};
            CHECK(!memcmp((const uint8_t *)pixels.contents+y*Row+x*4,expectedPixel,4));
        }
    CHECK(g3VideoRelease(&p.order,lease) && !g3VideoRelease(&p.order,lease));
    CHECK(g3VideoProducerWrite(&p,2,0,gen,&unused));
    CHECK(!g3VideoAcquireExpected(&p,expected,readerID,&wait,&lease));
    puts(readerFirst?"PASS consumer-first gate only unblocks on writer event":
         cross?"PASS cross-queue event and actual pixel bytes":"PASS same-queue order and actual pixel bytes");
#undef CHECK
    return YES;
}

int main(void) {
    @autoreleasepool {
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        if (![device supportsFamily:MTLGPUFamilyMetal4]) return 77;
        return run(device,NO,NO) && run(device,YES,NO) && run(device,YES,YES) ? 0 : 1;
    }
}
