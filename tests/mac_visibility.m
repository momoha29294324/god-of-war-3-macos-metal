// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "Timeline.h"
#include "Visibility.h"
#include "DrawScissor.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { \
    fprintf(stderr, "FAIL %s:%d: %s\n", __func__, __LINE__, #x); return NO; \
} } while (0)

@interface VisOwner : NSObject { @public G3Visibility state; }
@end
@implementation VisOwner
@end

static uint64_t guest[64];
static unsigned calls, failAt;
static int guestWrite(uintptr_t address, const void *bytes, uint64_t size) {
    ++calls;
    if (failAt && calls == failAt) return 0;
    uintptr_t base=(uintptr_t)guest;
    if (address<base || address-base>sizeof(guest) || size>sizeof(guest)-(address-base)) return 0;
    memcpy((void *)address,bytes,(size_t)size);
    return 1;
}
static void resetGuest(void) {
    for (unsigned i=0;i<64;i++) guest[i]=UINT64_C(0x123456789abcdef0);
    calls=failAt=0;
}
static BOOL physicalRanges(void) {
    G3VisibilitySpans s={0};
    g3VisTrack(&s,4096);
    g3VisTrack(&s,8192);
    CHECK(g3VisOverlapsRange(&s,4096-127,128) && !g3VisOverlapsRange(&s,4096-128,128));
    CHECK(g3VisOverlapsRange(&s,4096+119,128) && !g3VisOverlapsRange(&s,4096+120,128));
    CHECK(!g3VisOverlapsRange(&s,6144,128));
    CHECK(!g3VisOverlapsRange(&s,4092,4) && g3VisOverlapsRange(&s,4096,4));
    CHECK(g3VisOverlapsRange(&s,4212,4) && !g3VisOverlapsRange(&s,4216,4));
    // Paired begin/end writes through VA aliases share physical offsets.
    g3VisTrack(&s,4104);
    CHECK(s.n==2 && g3VisOverlapsRange(&s,4223,128) && !g3VisOverlapsRange(&s,4224,128));
    for (unsigned i=0;i<32;i++) g3VisTrack(&s,16384+256*i);
    CHECK(s.overflow && g3VisOverlapsRange(&s,6144,128));
    s=(G3VisibilitySpans){0};
    CHECK(!g3VisOverlapsRange(&s,0,128));
    g3VisTrack(&s,UINT64_MAX-119);
    CHECK(s.overflow && g3VisOverlapsRange(&s,0,128));
    return YES;
}
static BOOL checkUntouchedPartners(unsigned base) {
    for (unsigned i=0;i<8;i++) CHECK(guest[base+i*2+1]==UINT64_C(0x123456789abcdef0));
    return YES;
}

// Out-of-order/duplicate feedback must run the actions in PM4 order once.
// Two overlapping queries prove the snapshots use a running count rather than
// storing a single mutable per-query pointer into a stack-allocated job.
static BOOL orderedSnapshots(id<MTLDevice> device) {
    resetGuest();
    G3Timeline *timeline=[[G3Timeline alloc] initWithDevice:device];
    VisOwner *owner=[VisOwner new];
    CHECK(timeline && owner);
    uintptr_t a=(uintptr_t)&guest[0], b=(uintptr_t)&guest[16];
    CHECK([timeline registerFence:1 actions:@[^BOOL{
        uint64_t values[]={10};
        return g3VisibilityEvent(&owner->state,a,8,guestWrite) &&
               g3VisibilityAdd(&owner->state,values,1);
    }]]);
    CHECK(([timeline registerFence:2 actions:@[^BOOL{
        uint64_t values[]={7,4};
        return g3VisibilityEvent(&owner->state,b,8,guestWrite) &&
               g3VisibilityAdd(&owner->state,values,2);
    }]]));
    CHECK([timeline registerFence:3 actions:@[^BOOL{
        uint64_t values[]={8};
        return g3VisibilityEvent(&owner->state,a+8,8,guestWrite) &&
               g3VisibilityAdd(&owner->state,values,1);
    }]]);
    CHECK([timeline registerFence:4 actions:@[^BOOL{
        return g3VisibilityEvent(&owner->state,b+8,8,guestWrite);
    }]]);
    [timeline feedback:4 error:nil];
    [timeline feedback:3 error:nil];
    [timeline feedback:3 error:nil];
    [timeline feedback:2 error:nil];
    CHECK(timeline.done==0 && calls==0);
    [timeline feedback:1 error:nil];
    const uint64_t valid=UINT64_C(1)<<63;
    CHECK(timeline.done==4 && calls==32 && owner->state.total==29);
    CHECK(guest[0]==valid && guest[1]==(valid|21));
    CHECK(guest[16]==(valid|10) && guest[17]==(valid|29));
    for (unsigned i=1;i<8;i++) {
        CHECK(guest[i*2]==valid && guest[i*2+1]==valid);
        CHECK(guest[16+i*2]==valid && guest[17+i*2]==valid);
    }
    [timeline feedback:1 error:nil];
    [timeline feedback:4 error:nil];
    CHECK(calls==32 && owner->state.total==29);
    return YES;
}

static BOOL boundsAndFailure(id<MTLDevice> device) {
    resetGuest();
    G3Visibility v={0};
    CHECK(!g3VisibilityAdd(NULL,NULL,0) && !g3VisibilityAdd(&v,NULL,1));
    CHECK(g3VisibilityAdd(&v,NULL,0));
    CHECK(!g3VisibilityEventValid(0,8));
    CHECK(!g3VisibilityEventValid((uintptr_t)guest+1,8));
    CHECK(!g3VisibilityEventValid((uintptr_t)guest,0));
    CHECK(!g3VisibilityEventValid((uintptr_t)guest,17));
    CHECK(!g3VisibilityEventValid(UINTPTR_MAX-7,1));
    CHECK(!g3VisibilityEvent(&v,(uintptr_t)guest,8,NULL));
    CHECK(calls==0);
    uint64_t values[]={UINT64_MAX,3};
    CHECK(g3VisibilityAdd(&v,values,2) && v.total==2);
    CHECK(g3VisibilityEvent(&v,(uintptr_t)guest,8,guestWrite));
    CHECK(guest[0]==((UINT64_C(1)<<63)|2) && checkUntouchedPartners(0));

    resetGuest();
    failAt=3;
    G3Timeline *timeline=[[G3Timeline alloc] initWithDevice:device];
    VisOwner *owner=[VisOwner new];
    __block BOOL after=NO;
    CHECK(([timeline registerFence:1 actions:@[
        ^BOOL{ return g3VisibilityEvent(&owner->state,(uintptr_t)guest,8,guestWrite); },
        ^BOOL{ after=YES; return YES; }
    ]]));
    [timeline feedback:1 error:nil];
    CHECK(timeline.failed && timeline.done==0 && !after && calls==3);
    CHECK(guest[0]==(UINT64_C(1)<<63) && guest[2]==(UINT64_C(1)<<63));
    CHECK(guest[4]==UINT64_C(0x123456789abcdef0) && checkUntouchedPartners(0));
    [timeline feedback:1 error:nil];
    CHECK(calls==3 && !after);
    return YES;
}

// Multiple events may refer to disjoint portions of one render-pass buffer.
// Retiring a pass's remaining tail must not count the earlier portions twice.
static BOOL passIntervals(id<MTLDevice> device) {
    resetGuest();
    G3Timeline *timeline=[[G3Timeline alloc] initWithDevice:device];
    VisOwner *owner=[VisOwner new];
    uint64_t values[]={3,5,7,11};
    NSData *samples=[NSData dataWithBytes:values length:sizeof(values)];
    const uint64_t *slots=samples.bytes;
    uintptr_t a=(uintptr_t)&guest[0],b=(uintptr_t)&guest[16];
    CHECK([timeline registerFence:1 actions:@[^BOOL{
        (void)samples;
        return g3VisibilityEvent(&owner->state,a,8,guestWrite) &&
               g3VisibilityAdd(&owner->state,slots,2) &&
               g3VisibilityEvent(&owner->state,a+8,8,guestWrite) &&
               g3VisibilityEvent(&owner->state,b,8,guestWrite) &&
               g3VisibilityAdd(&owner->state,slots+2,2) &&
               g3VisibilityEvent(&owner->state,b+8,8,guestWrite);
    }]]);
    [timeline feedback:1 error:nil];
    const uint64_t valid=UINT64_C(1)<<63;
    CHECK(timeline.done==1 && owner->state.total==26 && calls==32);
    CHECK(guest[0]==valid && guest[1]==(valid|8));
    CHECK(guest[16]==(valid|8) && guest[17]==(valid|26));
    return YES;
}

// The queue owns the state and sample storage through its action even when
// the submit worker's local scope ends; both are released after retirement.
static BOOL ownedUntilRetired(id<MTLDevice> device) {
    G3Timeline *timeline=[[G3Timeline alloc] initWithDevice:device];
    __weak VisOwner *weakOwner=nil;
    __weak NSData *weakSamples=nil;
    __block uint64_t result=0;
    @autoreleasepool {
        VisOwner *owner=[VisOwner new];
        uint64_t numbers[]={3,9};
        NSData *samples=[[NSData alloc] initWithBytes:numbers length:sizeof(numbers)];
        weakOwner=owner;
        weakSamples=samples;
        CHECK([timeline registerFence:1 actions:@[^BOOL{
            if (!g3VisibilityAdd(&owner->state,samples.bytes,samples.length/sizeof(uint64_t))) return NO;
            result=owner->state.total;
            return YES;
        }]]);
    }
    CHECK(weakOwner && weakSamples && result==0);
    [timeline feedback:1 error:nil];
    CHECK(timeline.done==1 && result==12);
    CHECK(!weakOwner && !weakSamples);
    return YES;
}

static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> lib, NSString *name) {
    MTL4LibraryFunctionDescriptor *f=[MTL4LibraryFunctionDescriptor new];
    f.library=lib; f.name=name; return f;
}

// Metal 4 really renders two draws: a full-screen triangle and an off-screen
// triangle, into distinct counting slots. A separate GPU gate proves none of
// the snapshots or sums run before the render has actually completed.
static BOOL realGpu(id<MTLDevice> device,NSString *path) {
    resetGuest();
    NSError *error=nil;
    id<MTLLibrary> lib=[device newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    MTL4RenderPipelineDescriptor *pd=[MTL4RenderPipelineDescriptor new];
    pd.vertexFunctionDescriptor=function(lib,@"vis_vertex");
    pd.fragmentFunctionDescriptor=function(lib,@"vis_fragment");
    pd.rasterSampleCount=1;
    pd.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA8Unorm;
    id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:pd compilerTaskOptions:nil error:&error];
    if (!pipeline) fprintf(stderr,"Metal 4 pipeline: %s\n",error.description.UTF8String);
    CHECK(lib && compiler && pipeline);
    MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm width:64 height:64 mipmapped:NO];
    td.storageMode=MTLStorageModePrivate;
    td.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> color=[device newTextureWithDescriptor:td];
    id<MTLBuffer> buffer=[device newBufferWithLength:48 options:MTLResourceStorageModeShared];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTL4CommandBuffer> commands=[device newCommandBuffer];
    id<MTLResidencySet> residency=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    G3Timeline *timeline=[[G3Timeline alloc] initWithDevice:device];
    VisOwner *owner=[VisOwner new];
    CHECK(color && buffer && queue && gate && allocator && commands && residency && timeline && owner);
    memset(buffer.contents,0,buffer.length);
    [residency addAllocation:color];
    [residency addAllocation:buffer];
    [residency commit];
    [commands beginCommandBufferWithAllocator:allocator];
    [commands useResidencySet:residency];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.visibilityResultBuffer=buffer;
    pass.colorAttachments[0].texture=color;
    pass.colorAttachments[0].loadAction=MTLLoadActionClear;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    id<MTL4RenderCommandEncoder> enc=[commands renderCommandEncoderWithDescriptor:pass];
    CHECK(enc);
    [enc setRenderPipelineState:pipeline];
    [enc setViewport:(MTLViewport){0,0,64,64,0,1}];
    [enc setVisibilityResultMode:MTLVisibilityResultModeCounting offset:0];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [enc setVisibilityResultMode:MTLVisibilityResultModeCounting offset:8];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:3 vertexCount:3];
    // One ZPASS interval with two visible draws and one clipped draw.
    [enc setVisibilityResultMode:MTLVisibilityResultModeCounting offset:16];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:3 vertexCount:3];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    // Full-screen triangle, three independent guest clips, then a disjoint
    // clip and a reset on the same encoder. No draw may be dropped.
    uint32_t c[0x400]={0};
    g3ResetDrawScissors(c);
    c[0xc]=2u<<16|4;
    c[0x81]=0x80000000u|8;
    c[0x82]=60u<<16|50;
    c[0x90]=12u<<16;
    c[0x91]=48u<<16|62;
    c[0x94]=0x80000000u|6;
    c[0x95]=58u<<16|40;
    CHECK(g3ScissorRegisters(0x7f,0x81) && g3ScissorRegisters(0x82,0x83));
    CHECK(g3ScissorRegisters(0x90,0x91) && g3ScissorRegisters(0x95,0x96));
    CHECK(!g3ScissorRegisters(0x83,0x90) && !g3ScissorRegisters(0x92,0x94));
    c[0x80]=5;
    CHECK(g3DrawScissor(c,64,64).top==2);
    c[0x80]=0;
    for (unsigned i=0;i<3;i++) {
        if (i==1) c[0x94]=0x80000000u|55;
        if (i==2) g3ResetDrawScissors(c);
        G3Scissor r=g3DrawScissor(c,64,64);
        [enc setScissorRect:(MTLScissorRect){r.left,r.top,r.right-r.left,r.bottom-r.top}];
        [enc setVisibilityResultMode:MTLVisibilityResultModeCounting offset:(3+i)*8];
        [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    }
    [enc endEncoding];
    [commands endCommandBuffer];
    uintptr_t address=(uintptr_t)guest;
    CHECK([timeline registerFence:1 actions:@[^BOOL{
        return g3VisibilityEvent(&owner->state,address,8,guestWrite) &&
               g3VisibilityAdd(&owner->state,buffer.contents,2) &&
               g3VisibilityEvent(&owner->state,address+8,8,guestWrite);
    }]]);
    [queue waitForEvent:gate value:1];
    id<MTL4CommandBuffer> batch[]={commands};
    [queue commit:batch count:1];
    [queue signalEvent:timeline.signal value:1];
    CHECK(![timeline early:1] && calls==0);
    CHECK(![timeline wait:1 timeoutMS:20 error:&error] && calls==0);
    gate.signaledValue=1;
    CHECK([timeline.signal waitUntilSignaledValue:1 timeoutMS:5000]);
    CHECK([timeline early:1] && timeline.done==1);
    uint64_t *samples=buffer.contents;
    CHECK(samples[0]>0 && samples[1]==0 && owner->state.total==samples[0]);
    CHECK(samples[2]==2*samples[0]+samples[1]);
    CHECK(samples[3]==32*36 && samples[4]==0 && samples[5]==60*62);
    CHECK(guest[0]==(UINT64_C(1)<<63) && guest[1]==((UINT64_C(1)<<63)|samples[0]));
    CHECK(calls==16);
    [timeline feedback:1 error:nil];
    CHECK(calls==16);
    return YES;
}

int main(int argc,const char **argv) {
    @autoreleasepool {
        if (argc!=2) return 2;
        if (@available(macOS 26.0,*)) {
            id<MTLDevice> device=MTLCreateSystemDefaultDevice();
            if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
                fprintf(stderr,"Metal 4 device unavailable\n"); return 77;
            }
            if (!physicalRanges() || !orderedSnapshots(device) || !boundsAndFailure(device) || !passIntervals(device) ||
                !ownedUntilRetired(device) || !realGpu(device,@(argv[1]))) return 1;
            puts("PASS: Metal 4 visibility snapshots");
            return 0;
        }
        return 77;
    }
}
