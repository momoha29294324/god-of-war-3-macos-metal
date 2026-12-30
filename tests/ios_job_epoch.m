// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the actual G3Screen.display.flush entry from the linked product.
// Only the shell and artificial workload are replaced; no game input is used.
#import "MetalReplay.h"
#import "Screen.h"
#import <objc/runtime.h>
#include <stdatomic.h>

@interface G3TestReplay : G3MetalReplay
@property(nonatomic) unsigned epochs, synchronousSubmits;
@property(nonatomic) BOOL failNext;
@end
@implementation G3TestReplay
- (void)advanceFrame { [super advanceFrame]; ++_epochs; }
- (BOOL)submit:(BOOL)wait reason:(G3Reason)reason error:(NSError **)error {
    if (_failNext) { _failNext=NO; return NO; }
    if (wait) ++_synchronousSubmits;
    return [super submit:wait reason:reason error:error];
}
// The native alias tests exercise the mapping lookup. No guest VM here.
- (BOOL)waitLabel:(uintptr_t)address error:(NSError **)error {
    (void)error;
    return address==0x1000 && !self.commands;
}
@end

void g3_host_video_closed(void) {}
void g3_host_frame(id<MTLTexture> image,int rendered) { (void)image; (void)rendered; }
void g3_host_presented(double time) { (void)time; }

static id currentAllocator(G3MetalReplay *replay) {
    Ivar field=class_getInstanceVariable(G3MetalReplay.class, "_active");
    if (!field) return nil;
    return [object_getIvar(replay,field) valueForKey:@"allocator"];
}

static BOOL test(id<MTLDevice> device,G3Screen *screen) {
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    NSError *error=nil;
    G3TestReplay *replay=[[G3TestReplay alloc] initWithDevice:device queue:queue error:&error];
    Ivar field=class_getInstanceVariable(G3Screen.class,"_replay");
#define CHECK(x) do { if (!(x)) { gate.signaledValue=1; \
    fprintf(stderr,"Job epoch check at %d failed: %s (%s)\n",__LINE__,#x,\
            error.description.UTF8String ?: ""); return NO; } } while (0)
    CHECK(queue && gate && replay && field);
    object_setIvar(screen,field,replay);
    G3Display display=screen.display;
    CHECK(display.flush && !replay.epochs);
    [queue waitForEvent:gate value:1];

    __block _Atomic unsigned completed=0;
    CHECK([replay begin:&error]);
    id first=currentAllocator(replay);
    CHECK(first && display.flush(display.context,G3_END_PASS));
    CHECK(replay.epochs==0 && currentAllocator(replay)==first);
    [replay onCompletion:^BOOL{ return atomic_fetch_add(&completed,1)==0; }];
    // The terminal WAIT can poll its word with the GPU still blocked.
    // Its following EOP must stay behind the same queue completion.
    CHECK(display.query(display.context,0x1000,G3_WAIT_WORD));
    CHECK(!currentAllocator(replay) && !replay.epochs && !replay.synchronousSubmits);
    __block _Atomic unsigned interrupts=0;
    CHECK([replay afterGPU:^BOOL{
        if (atomic_load(&completed)!=1) return NO;
        ++interrupts;
        return YES;
    } defer:NO reason:G3ReleaseLabel error:&error]);
    CHECK(!atomic_load(&completed) && !atomic_load(&interrupts));
    CHECK(display.flush(display.context,G3_SEAL));
    CHECK(replay.epochs==1 && replay.synchronousSubmits==0);
    CHECK([replay begin:&error]);
    id second=currentAllocator(replay);
    // First allocator is still in GPU use: the next GNM job may not share it.
    CHECK(second && second!=first && !atomic_load(&completed));
    [replay onCompletion:^BOOL{ return atomic_fetch_add(&completed,1)==1; }];
    CHECK(display.flush(display.context,G3_SEAL));
    CHECK(replay.epochs==2 && replay.synchronousSubmits==0 && !atomic_load(&completed));

    // A query is a real completion boundary, including GPU/label ordering.
    CHECK([replay begin:&error]);
    [replay onCompletion:^BOOL{ return atomic_fetch_add(&completed,1)==2; }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{ gate.signaledValue=1; });
    CHECK(display.flush(display.context,G3_QUERY));
    CHECK(atomic_load(&completed)==3 && replay.epochs==3 && replay.synchronousSubmits==1);
    CHECK(atomic_load(&interrupts)==1);

    // Explicit readbacks and guest waits remain synchronous, but are not jobs.
    const int middle[]={G3_READBACK,G3_PREDICATE,G3_WAIT_LABEL,G3_DMA_WAIT};
    for (unsigned i=0;i<sizeof(middle)/sizeof(*middle);++i)
        CHECK(display.flush(display.context,middle[i]));
    CHECK(replay.synchronousSubmits==5 && replay.epochs==3);
    for (unsigned i=0;i<2;++i) {
        replay.failNext=YES;
        CHECK(!display.flush(display.context,i ? G3_QUERY : G3_SEAL));
        CHECK(replay.epochs==3);
    }
#undef CHECK
    return YES;
}

int main(void) {
    @autoreleasepool {
        G3Screen *screen=[G3Screen new];
        if (![screen.device supportsFamily:MTLGPUFamilyMetal4]) return 77;
        if (!test(screen.device,screen)) return 1;
        puts("PASS: real Screen.flush Metal 4 job epochs, allocator separation, ordered feedback and unchanged explicit waits");
        return 0;
    }
}
