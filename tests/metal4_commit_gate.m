// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import "../packaging/ios/MetalSubmit.h"
#include <stdatomic.h>
#include <unistd.h>

#define CHECK(v) do { if (!(v)) { fprintf(stderr,"FAIL line %d: %s\n",__LINE__,#v); return 1; } } while (0)

int main(void) { @autoreleasepool {
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    if (![device supportsFamily:MTLGPUFamilyMetal4]) return 77;
    id<MTL4CommandQueue> q=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    id<MTLSharedEvent> after=[device newSharedEvent];
    id<MTL4CommandAllocator> a=[device newCommandAllocator];
    id<MTL4CommandBuffer> x=[device newCommandBuffer], y=[device newCommandBuffer];
    CHECK(q && gate && after && a && x && y);
    [x beginCommandBufferWithAllocator:a]; [x endCommandBuffer];
    [y beginCommandBufferWithAllocator:a]; [y endCommandBuffer];
    id<MTL4CommandBuffer> list[]={x,y};
    __block unsigned steps=0;
    __block _Atomic unsigned feedback=0;
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> f) {
        atomic_store(&feedback,f.error ? 2 : 1);
    }];
    CHECK(!g3CommitMetal4(q,list,2,options,NO,NULL,^{ ++steps; },^{ ++steps; }));
    CHECK(!steps && !g3_mobile_state().gpuPending);
    CHECK(g3_mobile_set_active(true));
    uint64_t generation=0;
    CHECK(g3CommitMetal4(q,list,2,options,NO,&generation,^{
        ++steps;
        [q waitForEvent:gate value:1];
    },^{
        ++steps;
        [q signalEvent:after value:1];
    }));
    CHECK(steps==2 && generation && g3_mobile_state().gpuPending==1);
    CHECK(g3_mobile_set_active(false)); // must not wait for the real GPU gate
    CHECK(g3_mobile_state().gpuPending==1 && after.signaledValue==0 && !atomic_load(&feedback));
    CHECK(!g3CommitMetal4(q,list,2,[MTL4CommitOptions new],NO,NULL,^{ ++steps; },^{ ++steps; }));
    gate.signaledValue=1;
    for (unsigned i=0;i<3000 && (!after.signaledValue || !atomic_load(&feedback) || g3_mobile_state().gpuPending); ++i)
        usleep(1000);
    CHECK(steps==2 && atomic_load(&feedback)==1 && after.signaledValue==1);
    CHECK(!g3_mobile_state().gpuPending && generation<g3_mobile_state().generation);
    puts("PASS: two real Metal 4 commands / one physical ticket, pause and ordered feedback");
    return 0;
} }
