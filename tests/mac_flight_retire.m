// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import "Timeline.h"
#ifndef G3_TIMELINE_ONLY
#import "MetalReplay.h"
#endif
#import "QueueOrder.h"
#include <stdatomic.h>
#include <unistd.h>
#ifndef G3_TIMELINE_ONLY
int runtime_memory_metal_window(uintptr_t a,uint64_t n,uint64_t *p,uint64_t *c) {
    (void)a;(void)n;(void)p;(void)c;return -1;
}
uint64_t runtime_memory_metal_generation(void) {return 2;}
void gow3_ios_post_stop(const char *s) {fprintf(stderr,"stop: %s\n",s); abort();}
@interface G3MetalReplay (Fixture)
- (id<MTLResidencySet>)testRealResidency;
@end
#define CHECK(expr) do {if (!(expr)) {fprintf(stderr,"FAIL %d: %s\n",__LINE__,#expr);return 1;}}while(0)
static _Atomic unsigned ordered;
static int run(BOOL recording) {
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (![d supportsFamily:MTLGPUFamilyMetal4]) return 77;
    id<MTL4CommandQueue> q=[d newMTL4CommandQueue];
    NSError *err=nil;
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:d queue:q error:&err];
    CHECK(r && [r enableRecording]==recording);
    id<MTLSharedEvent> gate=[d newSharedEvent];
    [q waitForEvent:gate value:1];
    id<MTLResidencySet> sets[2]={nil,nil};
    id<MTLBuffer> output=[d newBufferWithLength:16 options:MTLResourceStorageModeShared];
    __weak NSObject *weakTokens[2];
    for (unsigned i=0;i<2;i++) @autoreleasepool {
        CHECK([r begin:&err]);
        sets[i]=[r testRealResidency];
        NSObject *t=[NSObject new];weakTokens[i]=t;
        id<MTLBuffer> src=[d newBufferWithLength:16 options:MTLResourceStorageModeShared];
        ((uint32_t *)src.contents)[0]=0x55aa0000+i;
        [r.residency addAllocation:src];[r.residency addAllocation:output];
        id<MTL4ComputeCommandEncoder> e=[r.commands computeCommandEncoder];orderedCompute(e);
        [e copyFromBuffer:src sourceOffset:0 toBuffer:output destinationOffset:i*4 size:4];[e endEncoding];
        [r encoded:@[src,output,t]];
        __weak NSObject *weak=t;
        [r onCompletion:^BOOL{
            return weak!=nil && ((uint32_t *)output.contents)[i]==0x55aa0000+i && atomic_fetch_add(&ordered,1)==i;
        }];
        CHECK([r submit:NO error:&err]);
    }
    CHECK([r afterGPU:^BOOL{return atomic_fetch_add(&ordered,1)==2;} defer:YES reason:G3Submit error:&err]);
    @autoreleasepool {CHECK(weakTokens[0] && weakTokens[1] && sets[0].allocationCount==2 && sets[1].allocationCount==2 && !atomic_load(&ordered));}
    gate.signaledValue=1;
    // No waitFor/submit/begin or idle sweep: only the queue can retire the payload.
    for (unsigned i=0;i<5000;i++) {
        BOOL done;
        @autoreleasepool {done=atomic_load(&ordered)==3 && !weakTokens[0] && !weakTokens[1];}
        if (done) break;
        usleep(1000);
    }
    CHECK(atomic_load(&ordered)==3 && !weakTokens[0] && !weakTokens[1]);
    CHECK(!sets[0].allocationCount && !sets[1].allocationCount);
    CHECK([r afterGPU:^BOOL{return atomic_fetch_add(&ordered,1)==3;} defer:YES reason:G3Submit error:&err]);
    CHECK(atomic_load(&ordered)==4 && !r.commands);
    printf("PASS mode=%d two ordered flights, pending + late notifications, real residency 2->0, no subsequent submit\n",recording);
    return 0;
}
#endif

#ifdef G3_TIMELINE_ONLY
@interface RetireProbe : NSObject {
@public
    _Atomic unsigned guest[2], retired[2];
}
@end
@implementation RetireProbe
@end

// Gate 2 keeps later GPU work in flight. Except in mode 5, no successful
// feedback is delivered: only the real queue signal may retire a flight.
static int timelineCase(id<MTLDevice> d, unsigned mode) {
    NSError *error=nil;
    G3Timeline *t=[[G3Timeline alloc] initWithDevice:d capacity:4];
    id<MTL4CommandQueue> q=[d newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[d newSharedEvent];
    id<MTLSharedEvent> completion=mode==5 ? [d newSharedEvent] : t.signal;
    id<MTLResidencySet> residency=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTLBuffer> src=[d newBufferWithLength:256 options:MTLResourceStorageModeShared];
    id<MTLBuffer> dst=[d newBufferWithLength:256 options:MTLResourceStorageModeShared];
    id<MTL4CommandAllocator> a[2]={[d newCommandAllocator],[d newCommandAllocator]};
    id<MTL4CommandBuffer> cb[2]={[d newCommandBuffer],[d newCommandBuffer]};
    RetireProbe *p=[RetireProbe new];
    dispatch_semaphore_t entered=dispatch_semaphore_create(0), resume=dispatch_semaphore_create(0);
    __weak NSObject *weak[2];
#define TCHECK(expr) do { if (!(expr)) { gate.signaledValue=2; dispatch_semaphore_signal(resume); \
    fprintf(stderr,"FAIL mode=%u line=%d: %s\n",mode,__LINE__,#expr); return 1; } } while (0)
    TCHECK(t && q && gate && completion && residency && src && dst && a[0] && a[1] && cb[0] && cb[1]);
    ((uint32_t *)src.contents)[0]=0xabc001; ((uint32_t *)src.contents)[1]=0xabc002;
    memset(dst.contents,0,256);
    [residency addAllocation:src]; [residency addAllocation:dst]; [residency commit];
    for (unsigned i=0;i<2;i++) @autoreleasepool {
        [cb[i] beginCommandBufferWithAllocator:a[i]];
        [cb[i] useResidencySet:residency];
        id<MTL4ComputeCommandEncoder> copy=[cb[i] computeCommandEncoder];
        TCHECK(copy); orderedCompute(copy);
        [copy copyFromBuffer:src sourceOffset:i*4 toBuffer:dst destinationOffset:i*4 size:4];
        [copy endEncoding]; [cb[i] endCommandBuffer];
        NSObject *token=[NSObject new]; weak[i]=token;
        NSArray<G3PostAction> *actions=mode ? @[^BOOL{
            atomic_fetch_add(&p->guest[i],1);
            if (mode==3 && !i) {
                dispatch_semaphore_signal(entered);
                dispatch_semaphore_wait(resume,DISPATCH_TIME_FOREVER);
            }
            return mode!=1 || i!=0;
        }] : @[];
        TCHECK([t registerFence:i+1 actions:actions retirement:^{
            unsigned result=token && ((uint32_t *)dst.contents)[i]==0xabc001+i ? 1 : 99;
            atomic_fetch_add(&p->retired[i],result);
        }]);
    }
    // The timeout is only a failsafe; assertions explicitly release both gates.
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,8*NSEC_PER_SEC),dispatch_get_global_queue(QOS_CLASS_DEFAULT,0),^{
        gate.signaledValue=2; dispatch_semaphore_signal(resume);
    });
    [q waitForEvent:gate value:1]; [q commit:&cb[0] count:1]; [q signalEvent:completion value:1];
    [q waitForEvent:gate value:2]; [q commit:&cb[1] count:1]; [q signalEvent:completion value:2];
    TCHECK(weak[0] && weak[1] && !atomic_load(&p->retired[0]) && !atomic_load(&p->retired[1]));
    NSError *failure=[NSError errorWithDomain:@"retirement test" code:1 userInfo:nil];
    if (mode==2 || mode==5) {
        if (mode==2) [t feedback:1 error:failure]; // no proof that GPU finished
        else [t fail:failure];
        TCHECK(t.failed && !atomic_load(&p->retired[0]) && !atomic_load(&p->retired[1]));
    }
    gate.signaledValue=1;
    if (mode==5) {
        // Forward a successful completion only after an independent real GPU
        // marker; Timeline's own signal deliberately remains unsignalled.
        TCHECK([completion waitUntilSignaledValue:1 timeoutMS:2000] && !t.signal.signaledValue);
        [t feedback:1 error:nil];
    }
    if (mode==3) {
        TCHECK(!dispatch_semaphore_wait(entered,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
        [t fail:failure];
        TCHECK(!atomic_load(&p->retired[0]) && !atomic_load(&p->retired[1]));
        dispatch_semaphore_signal(resume);
    }
    for (unsigned n=0;n<2000;n++) {
        if (atomic_load(&p->retired[0]) && ((mode==1 || mode==2 || mode==3 || mode==5) ? t.failed : t.done>=1)) break;
        usleep(1000);
    }
    TCHECK(atomic_load(&p->retired[0])==1 && !atomic_load(&p->retired[1]) && weak[1]);
    TCHECK(((uint32_t *)dst.contents)[0]==0xabc001 && ((uint32_t *)dst.contents)[1]==0);
    TCHECK((mode==1 || mode==2 || mode==3 || mode==5) ? t.failed && t.done==0 : !t.failed && t.done==1);
    TCHECK(atomic_load(&p->guest[0])==(mode==1 || mode==3 || mode==4) && !atomic_load(&p->guest[1]));
    if (mode) [t feedback:1 error:failure]; // late and duplicate errors cannot retire twice
    if (mode==4) TCHECK(t.failed && t.done==1);
    gate.signaledValue=2;
    if (mode==5) {
        TCHECK([completion waitUntilSignaledValue:2 timeoutMS:2000] && !t.signal.signaledValue);
        [t feedback:2 error:nil];
    }
    for (unsigned n=0;n<2000 && !atomic_load(&p->retired[1]);n++) usleep(1000);
    TCHECK(atomic_load(&p->retired[0])==1 && atomic_load(&p->retired[1])==1);
    TCHECK(((uint32_t *)dst.contents)[1]==0xabc002 && !atomic_load(&p->guest[1]));
    [t feedback:1 error:nil]; [t feedback:2 error:nil]; [t feedback:2 error:nil];
    TCHECK(atomic_load(&p->retired[0])==1 && atomic_load(&p->retired[1])==1);
    BOOL released=NO;
    for (unsigned n=0;n<2000;n++) {
        @autoreleasepool { released=!weak[0] && !weak[1]; }
        if (released) break;
        usleep(1000);
    }
    TCHECK(released);
    printf("PASS timeline mode=%u: gated GPU data, one retirement each, failure ordering\n",mode);
#undef TCHECK
    return 0;
}
#endif

int main(int argc,const char **argv) { @autoreleasepool {
#ifdef G3_TIMELINE_ONLY
    (void)argc; (void)argv;
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    if (![device supportsFamily:MTLGPUFamilyMetal4]) return 77;
    for (unsigned mode=0;mode<6;mode++) if (timelineCase(device,mode)) return 1;
    return 0;
#else
    return argc==2 ? run(atoi(argv[1])!=0) : 2;
#endif
} }
