// SPDX-License-Identifier: GPL-2.0-or-later
// Compare real Metal 4 replay with synchronous and deferred encoding.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "MetalReplay.h"
#import "QueueOrder.h"
#import "PredicateDraw.h"
#include "MeshPredicate.h"
#include "ReplayTiming.h"
#import "MobilePlayDefaults.h"
#import "Timeline.h"
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdbool.h>
#include <unistd.h>

extern bool g3TestPublished(uint64_t *buffers,uint64_t *held);
extern unsigned g3TestLargestChunk(void);

@interface G3MetalReplay (RecordFixture)
- (id<MTLResidencySet>)testRealResidency;
- (BOOL)trimWindowsTo:(uint64_t)limit;
- (void)testEncoderBlock:(dispatch_block_t)block;
@end

enum { Pixels=64, DrawsPerSegment=16, Segments=Pixels/DrawsPerSegment,
       Dispatches=2053, Stride=256, RenderSlots=5 };
static _Atomic unsigned gStops, gTimedOut, gCompleted[2];
static id<MTLSharedEvent> gGate, gTailGate;
static dispatch_source_t gWatchdog;
static int queryFD=-1;
enum { WindowBase=0x10000000, WindowSize=4<<20, WindowCount=17 };

// A single synthetic page for the immutable texture cache; no game memory.
int runtime_memory_metal_window(uintptr_t address,uint64_t size,uint64_t *physical,uint64_t *capacity) {
    if (address>=WindowBase && address<WindowBase+WindowCount*WindowSize && size==1024) {
        *physical=address-WindowBase;
        *capacity=WindowCount*WindowSize;
        return queryFD;
    }
    if (address==0x100000 && size==4096) { *physical=4096; *capacity=32768; return 0; }
    if ((address==0x200000 || address==0x200080 || address==0x200008 || address==0x200088) && (size==120 || size==128 || size==1024)) {
        *physical=16384+address-0x200000; *capacity=32768;
        return queryFD;
    }
    return -1;
}
static uint64_t mapping=2;
uint64_t runtime_memory_metal_generation(void) { return mapping; }
void gow3_ios_post_stop(const char *reason) {
    atomic_fetch_add(&gStops,1);
    fprintf(stderr,"Unexpected replay stop: %s\n",reason ?: "(no reason)");
}

static void releaseGate(void) {
    if (gGate) gGate.signaledValue=1;
    if (gTailGate) gTailGate.signaledValue=1;
    if (gWatchdog) dispatch_source_cancel(gWatchdog);
}
#define CHECK(x) do { if (!(x)) { \
    releaseGate(); fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#x); return NO; \
} } while (0)

@interface G3RecordCase : NSObject
@property(nonatomic,strong) G3MetalReplay *replay;
@property(nonatomic,strong) id<MTL4CommandQueue> queue;
@property(nonatomic,strong) id<MTLBuffer> inputs, output;
@property(nonatomic,strong) id<MTLTexture> image, untouched, duplicate;
@property(nonatomic) uint32_t seed;
@end
@implementation G3RecordCase
@end

static uint32_t valueFor(uint32_t seed,unsigned slot,unsigned pixel) {
    return seed ^ (0x10000000u*(slot+1)) ^ (0x01010101u*(pixel+1)) ^ (0x11111u*slot);
}
static NSUInteger renderOffset(unsigned slot,unsigned pixel) {
    return ((NSUInteger)slot*Pixels+pixel)*Stride;
}
static NSUInteger computeOffset(unsigned index) {
    return ((NSUInteger)RenderSlots*Pixels+index)*Stride;
}

static G3RecordCase *makeCase(id<MTLDevice> device,uint32_t seed,BOOL expectRecording) {
    NSError *error=nil;
    G3RecordCase *c=[G3RecordCase new];
    c.seed=seed;
    c.queue=[device newMTL4CommandQueue];
    c.replay=[[G3MetalReplay alloc] initWithDevice:device queue:c.queue error:&error];
    if (!c.queue || !c.replay) {
        fprintf(stderr,"Replay allocation: %s\n",error.description.UTF8String ?: "unknown error");
        return nil;
    }
    BOOL enabled=[c.replay enableRecording];
    if (enabled!=expectRecording) {
        fprintf(stderr,"enableRecording returned %d; expected %d\n",enabled,expectRecording);
        return nil;
    }
    NSUInteger inputSize=((NSUInteger)RenderSlots*Pixels+Dispatches)*Stride;
    c.inputs=[device newBufferWithLength:inputSize options:MTLResourceStorageModeShared];
    c.output=[device newBufferWithLength:(NSUInteger)Dispatches*Stride options:MTLResourceStorageModeShared];
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Uint
                                                                              width:Pixels height:1 mipmapped:NO];
    d.storageMode=MTLStorageModeShared;
    d.usage=MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    c.image=[device newTextureWithDescriptor:d];
    c.untouched=[device newTextureWithDescriptor:d];
    c.duplicate=[device newTextureWithDescriptor:d];
    if (!c.duplicate) return nil;
    if (!c.inputs.contents || !c.output.contents || !c.image || !c.untouched) return nil;
    memset(c.inputs.contents,0x31,c.inputs.length);
    memset(c.output.contents,0xcd,c.output.length);
    for (unsigned slot=0;slot<RenderSlots;slot++) for (unsigned p=0;p<Pixels;p++) {
        uint32_t v=valueFor(seed,slot,p);
        memcpy((uint8_t *)c.inputs.contents+renderOffset(slot,p),&v,sizeof(v));
    }
    for (unsigned i=0;i<Dispatches;i++) {
        uint32_t v=i;
        memcpy((uint8_t *)c.inputs.contents+computeOffset(i),&v,sizeof(v));
    }
    uint8_t initial[Pixels*16],guard[Pixels*16];
    memset(initial,0xcc,sizeof(initial));
    memset(guard,0x5a,sizeof(guard));
    MTLRegion region=MTLRegionMake2D(0,0,Pixels,1);
    [c.image replaceRegion:region mipmapLevel:0 withBytes:initial bytesPerRow:sizeof(initial)];
    [c.untouched replaceRegion:region mipmapLevel:0 withBytes:guard bytesPerRow:sizeof(guard)];
    return c;
}

static BOOL beginCase(G3RecordCase *c) {
    NSError *error=nil;
    CHECK([c.replay begin:&error]);
    CHECK(c.replay.commands && c.replay.residency && c.replay.vertex && c.replay.fragment);
    CHECK(c.replay.vertex!=c.replay.fragment);
    [c.replay.residency addAllocation:c.inputs];
    [c.replay.residency addAllocation:c.inputs];
    [c.replay.residency removeAllocation:c.inputs];
    [c.replay.residency addAllocation:c.inputs];
    [c.replay.residency commit];
    CHECK([[c.replay testRealResidency] containsAllocation:c.inputs]);
    [c.replay.residency removeAllocation:c.inputs];
    [c.replay.residency commit];
    CHECK(![[c.replay testRealResidency] containsAllocation:c.inputs]);
    [c.replay.residency addAllocation:c.inputs];
    [c.replay.residency addAllocation:c.output];
    [c.replay.residency addAllocation:c.image];
    [c.replay.residency addAllocation:c.untouched];
    [c.replay.residency addAllocation:c.duplicate];
    return YES;
}

static BOOL prepareRender(G3RecordCase *c,id<MTL4RenderCommandEncoder> encoder,
                          id<MTLRenderPipelineState> pipeline) {
    CHECK(encoder);
    g3OrderDraw(encoder,YES);
    [encoder setRenderPipelineState:pipeline];
    [encoder setArgumentTable:c.replay.vertex atStages:MTLRenderStageVertex];
    [encoder setArgumentTable:c.replay.fragment atStages:MTLRenderStageFragment];
    [encoder setViewport:(MTLViewport){0,0,Pixels,1,0,1}];
    return YES;
}

static void oneDraw(G3RecordCase *c,id<MTL4RenderCommandEncoder> encoder,unsigned pixel) {
    MTLGPUAddress base=c.inputs.gpuAddress;
    id<MTL4ArgumentTable> vertex=c.replay.vertex,fragment=c.replay.fragment;
    [vertex setAddress:base+renderOffset(0,pixel) atIndex:0];
    [vertex setAddress:base+renderOffset(1,pixel) atIndex:3];
    [fragment setAddress:base+renderOffset(2,pixel) atIndex:0];
    [fragment setAddress:base+renderOffset(3,pixel) atIndex:3];
    [fragment setAddress:base+renderOffset(4,pixel) atIndex:25];
    [encoder setScissorRect:(MTLScissorRect){pixel,0,1,1}];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
}

static BOOL prepareCompute(G3RecordCase *c,id<MTL4ComputeCommandEncoder> encoder,
                           id<MTLComputePipelineState> pipeline) {
    CHECK(encoder);
    orderedCompute(encoder);
    // One mixed run spans the compact record boundary. Standalone and
    // packed paths must see the identical final texture and address.
    for (unsigned i=0;i<4;i++) {
        [c.replay.fragment setAddress:c.inputs.gpuAddress atIndex:0];
        [c.replay.fragment setTexture:(i==3 ? c.duplicate : c.image).gpuResourceID atIndex:0];
    }
    [encoder setComputePipelineState:pipeline];
    [encoder setArgumentTable:c.replay.fragment];
    return YES;
}

static void oneDispatch(G3RecordCase *c,id<MTL4ComputeCommandEncoder> encoder,unsigned i) {
    [c.replay.fragment setAddress:c.inputs.gpuAddress+computeOffset(i) atIndex:0];
    [c.replay.fragment setAddress:c.output.gpuAddress+(NSUInteger)i*Stride atIndex:1];
    if (i&1) [encoder dispatchThreads:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];
    else [encoder dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(1,1,1)];
}

static BOOL readCase(G3RecordCase *c,NSMutableData *snapshot) {
    uint32_t pixels[Pixels][4];
    uint8_t guard[Pixels*16],expectedGuard[Pixels*16];
    MTLRegion region=MTLRegionMake2D(0,0,Pixels,1);
    [c.image getBytes:pixels bytesPerRow:sizeof(pixels) fromRegion:region mipmapLevel:0];
    [c.untouched getBytes:guard bytesPerRow:sizeof(guard) fromRegion:region mipmapLevel:0];
    memset(expectedGuard,0x5a,sizeof(expectedGuard));
    CHECK(!memcmp(guard,expectedGuard,sizeof(guard)));
    for (unsigned p=0;p<Pixels;p++) {
        uint32_t want[]={valueFor(c.seed,0,p)^valueFor(c.seed,1,p),valueFor(c.seed,2,p),
                         valueFor(c.seed,3,p),valueFor(c.seed,4,p)};
        if (memcmp(pixels[p],want,sizeof(want))) {
            fprintf(stderr,"render seed=%08x pixel=%u got=%08x/%08x/%08x/%08x expected=%08x/%08x/%08x/%08x\n",
                    c.seed,p,pixels[p][0],pixels[p][1],pixels[p][2],pixels[p][3],
                    want[0],want[1],want[2],want[3]);
            return NO;
        }
    }
    for (unsigned i=0;i<Dispatches;i++) {
        unsigned p=i%Pixels;
        uint32_t v[]={pixels[p][0]^i,pixels[p][1]^(i*3u),pixels[p][2]^~i,pixels[p][3]^0x5a5a5a5au};
        uint8_t expected[Stride];
        memset(expected,0xcd,sizeof(expected));
        memcpy(expected,v,sizeof(v));
        if (memcmp((const uint8_t *)c.output.contents+(NSUInteger)i*Stride,expected,sizeof(expected))) {
            fprintf(stderr,"compute mismatch seed=%08x dispatch=%u\n",c.seed,i);
            return NO;
        }
    }
    uint32_t duplicate[Pixels][4];
    [c.duplicate getBytes:duplicate bytesPerRow:sizeof(duplicate) fromRegion:region mipmapLevel:0];
    CHECK(memcmp(pixels,duplicate,sizeof(pixels))==0);
    [snapshot appendBytes:duplicate length:sizeof(duplicate)];
    [snapshot appendBytes:pixels length:sizeof(pixels)];
    [snapshot appendBytes:guard length:sizeof(guard)];
    [snapshot appendBytes:c.output.contents length:c.output.length];
    return YES;
}

// Exercise the actual cache -> flight -> recorder -> GPU optimization path.
static BOOL checkCachedMaterial(G3RecordCase *c,id<MTLDevice> device,NSMutableData *snapshot) {
    NSError *error=nil;
    CHECK([c.replay begin:&error]);
    NSData *key=[@"synthetic material" dataUsingEncoding:NSUTF8StringEncoding];
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
        width:8 height:8 mipmapped:YES];
    d.textureType=MTLTextureType2DArray;
    d.arrayLength=2; d.storageMode=MTLStorageModeShared; d.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> tex=[device newTextureWithDescriptor:d];
    CHECK(tex && tex.mipmapLevelCount==4);
    uint32_t words[64],result[64];
    for (unsigned layer=0;layer<2;layer++) for (unsigned mip=0;mip<4;mip++) {
        unsigned side=8>>mip;
        for (unsigned k=0;k<side*side;k++) words[k]=c.seed^(layer<<24)^(mip<<16)^k;
        [tex replaceRegion:MTLRegionMake2D(0,0,side,side) mipmapLevel:mip slice:layer
                 withBytes:words bytesPerRow:side*4 bytesPerImage:side*side*4];
    }
    CHECK([c.replay cacheSampled:tex key:key address:0x100000 bytes:4096 generation:runtime_memory_metal_generation()]);
    CHECK([c.replay sampled:key]==tex && [c.replay submit:YES error:&error]);
    for (unsigned layer=0;layer<2;layer++) for (unsigned mip=0;mip<4;mip++) {
        unsigned side=8>>mip;
        [tex getBytes:result bytesPerRow:side*4 bytesPerImage:side*side*4
            fromRegion:MTLRegionMake2D(0,0,side,side) mipmapLevel:mip slice:layer];
        for (unsigned k=0;k<side*side;k++) CHECK(result[k]==(c.seed^(layer<<24)^(mip<<16)^k));
        [snapshot appendBytes:result length:side*side*4];
    }
    return YES;
}

static BOOL published(uint64_t expected,BOOL merged) {
    uint64_t buffers=0,held=0;
    uint64_t until=dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC);
    while (!g3TestPublished(&buffers,&held) && dispatch_time(DISPATCH_TIME_NOW,0)<until)
        [NSThread sleepForTimeInterval:0.001];
    return buffers==expected && (held>0)==merged;
}

static BOOL checkReplayTiming(void) {
    G3ReplayTiming t={0};
    // Out-of-order callbacks, a contained interval and a bridge between
    // two ranges. The final intervals are [1,6], [8,9] and [12,14].
    g3ReplayInterval(&t,12,14,false);
    g3ReplayInterval(&t,1,3,false);
    g3ReplayInterval(&t,8,9,false);
    g3ReplayInterval(&t,4,6,true);
    g3ReplayInterval(&t,2,4,false);
    g3ReplayInterval(&t,2,3,false);
    G3ReplayStats s=g3TakeReplayTiming(&t);
    CHECK(s.samples==6 && !s.invalid && !s.overflow && s.totalNS==10000000000ull);
    CHECK(s.covered==8 && s.gaps==5 && s.longestGap==3 && s.afterQuery==2);
    CHECK(s.unknown==s.gaps);
    // Bridge and reorder feedback. Preserve the left edge's timestamps and
    // the right edge's seal. Clip already-overlapped work to the previous end.
    g3ReplayCommit(&t,12,14,false,false,(G3ReplayStages){6,8,11,{0}});
    g3ReplayCommit(&t,9,10,true,false,(G3ReplayStages){3,5,7,{0}});
    g3ReplayCommit(&t,10,13,false,false,(G3ReplayStages){7,8,9,{0}});
    g3ReplayCommit(&t,1,2,false,true,(G3ReplayStages){0});
    g3ReplayCommit(&t,18,20,false,false,(G3ReplayStages){11,15,17,{0}});
    s=g3TakeReplayTiming(&t);
    CHECK(s.covered==8 && s.gaps==11 && s.afterPresent==7 && s.afterQuery==0);
    CHECK(s.producer==1 && s.recorder==3 && s.preCommit==4 && s.queued==3 && s.unknown==0);
    CHECK(s.noJob==1 && s.postPresentProducer==1);
    // Sleep overlaps two gaps and an intervening GPU interval. Never add
    // it to the producer phases, or count the part hidden by the GPU.
    g3ReplaySleep(&t,1,4);
    g3ReplaySleep(&t,3,10); // overlapping observation rejected
    g3ReplaySleep(&t,9,22);
    g3ReplaySleep(&t,NAN,100);
    g3ReplayCommit(&t,24,25,false,false,(G3ReplayStages){21,22,23,{3,5,6,7,12,18,1,3}});
    g3ReplayCommit(&t,1,2,false,true,(G3ReplayStages){0});
    g3ReplayCommit(&t,14,16,false,false,(G3ReplayStages){11,12,13,{3,5,6,7,8,10,1,5}});
    s=g3TakeReplayTiming(&t);
    CHECK(s.producer==14 && s.beforeJob==1 && s.boundary==2 && s.snapshot==1 && s.dispatch==1);
    CHECK(s.worker==5 && s.flipWait==4 && s.noJob==0);
    CHECK(s.pacedProducer==9 && s.postPresentProducer==9 && s.priorFlip==3);
    // Delayed feedback across a reporting boundary can still overlap sleep.
    g3ReplayInterval(&t,18,19,false);
    g3ReplayCommit(&t,25,26,false,false,(G3ReplayStages){23,24,25,{4,3,6,7,0,0,0,0}});
    s=g3TakeReplayTiming(&t);
    CHECK(s.pacedProducer==3 && s.noJob==4 && s.worker==0);
    // An ambiguous start or a clock inversion cannot be attributed.
    g3ReplayInterval(&t,1,2,false);
    g3ReplayCommit(&t,6,7,false,false,(G3ReplayStages){3,4,5,{0}});
    g3ReplayCommit(&t,6,8,false,false,(G3ReplayStages){3,4,5,{0}});
    g3ReplayCommit(&t,9,10,false,false,(G3ReplayStages){6,7,11,{0}});
    s=g3TakeReplayTiming(&t);
    CHECK(s.unknown==5 && s.gaps==5 && s.producer==0 && s.queued==0);
    g3ReplayInterval(&t,1,2,false);
    g3ReplayInterval(&t,3,2,false);
    g3ReplayInterval(&t,0,1,false);
    g3ReplayInterval(&t,1,INFINITY,false);
    s=g3TakeReplayTiming(&t);
    CHECK(s.invalid==3 && s.samples==1 && s.covered<0 && s.gaps<0 && s.afterQuery<0);
    for (unsigned i=0;i<=G3ReplaySpanLimit;++i) g3ReplayInterval(&t,2*i+1,2*i+2,false);
    s=g3TakeReplayTiming(&t);
    CHECK(s.samples==G3ReplaySpanLimit+1 && s.overflow && s.covered<0);
    g3ReplayInterval(&t,4,5,false);
    s=g3TakeReplayTiming(&t);
    CHECK(s.covered==1 && s.gaps==0 && !s.invalid && !s.overflow);
    return YES;
}

static BOOL drawBatch(G3RecordCase *c,id<MTLRenderPipelineState> render,unsigned draws) {
    G3MetalReplay *r=c.replay;
    [r.residency addAllocation:c.inputs];
    [r.residency addAllocation:c.image];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=c.image;
    pass.colorAttachments[0].loadAction=MTLLoadActionLoad;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    id<MTL4RenderCommandEncoder> e=[r.commands renderCommandEncoderWithDescriptor:pass];
    CHECK(prepareRender(c,e,render));
    for (unsigned j=0;j<draws;j++) oneDraw(c,e,j%Pixels);
    [e endEncoding];
    [r encoded:@[c.image,c.inputs,render]];
    [r breakPass:G3Target draws:draws];
    return YES;
}

static BOOL checkTransferOverlap(G3RecordCase *c,id<MTLDevice> device,id<MTLRenderPipelineState> render,
                                 id<MTLComputePipelineState> compute,BOOL ahead) {
    G3MetalReplay *r=c.replay;
    NSError *error=nil;
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(gate);
    __block _Atomic unsigned posted=0;
    uint32_t expected[4];
    memcpy(expected,c.output.contents,sizeof(expected));
    for (unsigned attempt=1;attempt<=2;attempt++) {
        [r advanceFrame];
        CHECK([r begin:&error] && drawBatch(c,render,2) && [r submit:YES error:&error]);
        [c.queue waitForEvent:gate value:attempt];
        CHECK([r begin:&error] && drawBatch(c,render,96));
        [r.residency addAllocation:c.duplicate];
        [r.residency addAllocation:c.output];
        memset(c.output.contents,0,sizeof(expected));
        id<MTL4ComputeCommandEncoder> encoder=[r.commands computeCommandEncoder];
        CHECK(prepareCompute(c,encoder,compute));
        oneDispatch(c,encoder,0);
        [encoder endEncoding];
        [r encoded:@[c.inputs,c.output,c.duplicate,compute]];
        [r onCompletion:^BOOL{ ++posted; return YES; }];
        __block BOOL prepared=NO;
        // Only CPU preparation can open the gate. Even a rejected layout
        // must wait for the GPU writer before allowing scratch reuse.
        BOOL ok=[r submitTransferPreparing:^BOOL{
            prepared=!r.commands && posted==attempt-1 && gate.signaledValue==attempt-1;
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC),
                           dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
                gate.signaledValue=attempt;
            });
            return attempt==1;
        } error:&error];
        CHECK(prepared && ok==(attempt==1) && !error && posted==attempt);
        CHECK(!memcmp(expected,c.output.contents,sizeof(expected)));
        [r advanceFrame];
        // Only the second terminal in the job was a slow transfer. Hold
        // the first on the GPU to exercise the one-in-flight admission.
        id<MTLSharedEvent> busy=[device newSharedEvent];
        CHECK(busy);
        [c.queue waitForEvent:busy value:1];
        CHECK([r begin:&error] && drawBatch(c,render,32));
        id<MTL4CommandBuffer> before=r.commands;
        CHECK([r cutAfterEncoder] && r.commands==before && [r submit:NO error:&error]);
        CHECK([r begin:&error] && drawBatch(c,render,32));
        before=r.commands;
        uint64_t epoch=r.uploadEpoch;
        CHECK([r cutAfterEncoder] && (r.commands!=before)==(ahead && ok) && r.uploadEpoch==epoch);
        busy.signaledValue=1;
        CHECK(drawBatch(c,render,8) && [r submit:YES error:&error]);
        // Without a fresh slow readback the prediction must expire.
        [r advanceFrame];
        CHECK([r begin:&error] && drawBatch(c,render,32));
        before=r.commands;
        CHECK([r cutAfterEncoder] && r.commands==before && [r submit:YES error:&error]);
    }
    return YES;
}

static BOOL checkScanoutWrites(G3RecordCase *c,id<MTLRenderPipelineState> render) {
    G3MetalReplay *r=c.replay;
    NSError *error=nil;
    __block unsigned copies=0;
    __weak G3MetalReplay *weak=r;
    r.encodeScanout=^BOOL(id<MTLTexture> source,id<MTLTexture> output,NSError **failure) {
        (void)failure;
        G3MetalReplay *replay=weak;
        id<MTL4ComputeCommandEncoder> e=[replay.commands computeCommandEncoder];
        if (!e) return NO;
        orderedCompute(e);
        [replay.residency addAllocation:source];
        [replay.residency addAllocation:output];
        [e copyFromTexture:source toTexture:output];
        [e endEncoding];
        [replay encoded:@[source,output]];
        ++copies;
        return YES;
    };
    // Keep the intermediate image for an explicit guest read. A later
    // write to the same allocation must still reach the output on submit.
    CHECK([r begin:&error]);
    for (unsigned i=0;i<3;i++) {
        MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
        pass.colorAttachments[0].texture=c.image;
        pass.colorAttachments[0].loadAction=MTLLoadActionClear;
        pass.colorAttachments[0].clearColor=MTLClearColorMake(i,1,2,3);
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
        [r.residency addAllocation:c.image];
        id<MTL4RenderCommandEncoder> e=[r.commands renderCommandEncoderWithDescriptor:pass];
        CHECK(e);
        g3OrderDraw(e,NO);
        [e endEncoding];
        [r encoded:@[c.image]];
        CHECK([r deferScanoutFrom:c.image into:c.duplicate error:&error]);
        if (i==1) {
            CHECK(copies==0 && [r flushScanout:&error] && copies==1);
            CHECK([r deferScanoutFrom:c.duplicate into:c.untouched error:&error]);
        }
    }
    CHECK(copies==2 && [r submit:YES error:&error] && copies==3);
    uint32_t pixels[Pixels][4];
    for (unsigned i=1;i<=2;i++) {
        id<MTLTexture> t=i==1 ? c.untouched : c.duplicate;
        [t getBytes:pixels bytesPerRow:sizeof(pixels) fromRegion:MTLRegionMake2D(0,0,Pixels,1) mipmapLevel:0];
        const uint32_t expected[]={i,1,2,3};
        for (unsigned j=0;j<Pixels;j++) CHECK(!memcmp(pixels[j],expected,sizeof(expected)));
    }
    // A physical segment must also carry its pending resize. Rebinding
    // only the destination or only the source preserves both requests.
    CHECK([r begin:&error] && drawBatch(c,render,224));
    CHECK([r deferScanoutFrom:c.image into:c.duplicate error:&error]);
    CHECK([r deferScanoutFrom:c.image into:c.untouched error:&error] && copies==4);
    CHECK([r deferScanoutFrom:c.duplicate into:c.untouched error:&error] && copies==5);
    CHECK([r cutAfterEncoder] && copies==6);
    CHECK([r submit:YES error:&error] && copies==6);
    r.encodeScanout=nil;
    return YES;
}

// Stall the recorder before the slot commit. The CP can prepare its next
// pass, but a job boundary (even an empty one) must join the enqueue. A
// separate GPU gate proves the join does not depend on fence completion.
static BOOL checkVideoHandoff(G3RecordCase *c,id<MTLDevice> device,id<MTLRenderPipelineState> render) {
    G3MetalReplay *r=c.replay;
    NSError *error=nil;
    __block _Atomic unsigned posted=0;
    for (unsigned successor=0;successor<2;successor++) {
        [r advanceFrame];
        id<MTLSharedEvent> gate=[device newSharedEvent];
        CHECK(gate);
        [c.queue waitForEvent:gate value:1];
        dispatch_semaphore_t entered=dispatch_semaphore_create(0);
        dispatch_semaphore_t release=dispatch_semaphore_create(0);
        __block _Atomic bool resumed=false, expired=false;
        CHECK([r begin:&error] && drawBatch(c,render,2));
        [r testEncoderBlock:^{
            dispatch_semaphore_signal(entered);
            if (dispatch_semaphore_wait(release,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)))
                expired=true;
            resumed=true;
        }];
        [r onCompletion:^BOOL{ ++posted; return YES; }];
        CHECK([r submitVideoSlot:1 error:&error]);
        CHECK(!dispatch_semaphore_wait(entered,dispatch_time(DISPATCH_TIME_NOW,NSEC_PER_SEC)));
        if (successor) {
            CHECK([r begin:&error] && drawBatch(c,render,3));
            [r onCompletion:^BOOL{ ++posted; return YES; }];
        }
        CHECK(!expired && !resumed);
        CHECK(![r videoSlotEnqueued:1] && [r videoSlotEnqueued:2] && ![r videoSlotEnqueued:16]);
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC),
                       dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
            dispatch_semaphore_signal(release);
        });
        CHECK([r submit:NO error:&error] && resumed && !expired && posted==successor);
        CHECK([r videoSlotEnqueued:1]);
        gate.signaledValue=1;
        CHECK([r submit:YES error:&error] && posted==1+2*successor);
    }
    return YES;
}

static BOOL checkMovieWriters(G3RecordCase *c,id<MTLDevice> device,id<MTLRenderPipelineState> render) {
    G3MetalReplay *r=c.replay;
    NSError *error=nil;
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(gate);
    __block _Atomic unsigned posted=0;
    [r advanceFrame];
    [c.queue waitForEvent:gate value:1];
    CHECK([r begin:&error] && drawBatch(c,render,6));
    [r markMovie];
    [r onCompletion:^BOOL{ ++posted; return YES; }];
    CHECK([r submitVideoSlot:2 error:&error]);

    // A different slot can be submitted while the first write is gated.
    // It must not become the dependency of the composite for slot 2.
    [c.queue waitForEvent:gate value:2];
    CHECK([r begin:&error]);
    [r onCompletion:^BOOL{ ++posted; return YES; }];
    CHECK([r submitVideoSlot:1 error:&error] && posted==0);
    CHECK([r begin:&error] && drawBatch(c,render,1));
    [r onCompletion:^BOOL{ ++posted; return YES; }];
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,30*NSEC_PER_MSEC),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{ gate.signaledValue=1; });
    CHECK([r submitVideoSlot:2 error:&error] && posted==1);

    // No movie in the following job. Even consecutive writers to the
    // same slot must still enqueue asynchronously behind the second gate.
    [r advanceFrame];
    for (unsigned i=0;i<2;i++) {
        CHECK([r begin:&error] && drawBatch(c,render,1));
        [r onCompletion:^BOOL{ ++posted; return YES; }];
        CHECK([r submitVideoSlot:2 error:&error] && posted==1);
    }
    gate.signaledValue=2;
    CHECK([r submit:YES error:&error] && posted==5);
    return YES;
}

static BOOL checkQueryLead(G3RecordCase *c,id<MTLDevice> device,id<MTLRenderPipelineState> render,BOOL ahead) {
    NSError *error=nil;
    G3MetalReplay *r=c.replay;
    FILE *file=tmpfile();
    CHECK(file && !ftruncate(fileno(file),32768));
    queryFD=fileno(file);
    id<MTLBuffer> counts=[device newBufferWithLength:8 options:MTLResourceStorageModeShared];
    CHECK(counts);
    *(uint64_t *)counts.contents=13;
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(gate);

    // Real producer wait in one job. The next job has an earlier terminal
    // and a pending ZPASS behind a second gate, both already committed.
    [c.queue waitForEvent:gate value:1];
    CHECK([r begin:&error] && [r visibility:counts from:0 count:1 event:0x200000]);
    CHECK([r sealVisibility:&error]);
    CHECK(drawBatch(c,render,672));
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,30*NSEC_PER_MSEC),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{ gate.signaledValue=1; });
    BOOL seal=YES;
    CHECK([r waitPredicate:0x200000 needsSeal:&seal error:&error] && !seal);
    CHECK([r submit:YES error:&error]);
    [r advanceFrame];
    [c.queue waitForEvent:gate value:2];
    CHECK([r begin:&error] && [r submit:NO reason:G3Present error:&error]);
    CHECK([r begin:&error] && [r visibility:counts from:0 count:1 event:0x200080]);
    // In the default mode, hold the encode thread *before* its commit.
    // The CP must still be able to close this query and prepare the next
    // two batches without reusing the open Metal allocator on this thread.
    dispatch_semaphore_t release=dispatch_semaphore_create(0);
    __block _Atomic bool stalled=false;
    if (ahead) [r testEncoderBlock:^{
        if (dispatch_semaphore_wait(release,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)))
            stalled=true;
    }];
    id<MTLResidencySet> prefix=[r testRealResidency];
    [r.residency addAllocation:c.output];
    uint64_t upload=r.uploadEpoch;
    CHECK(upload && [r sealVisibility:&error] && [r pendingVisibility:0x200080]);
    CHECK(r.uploadEpoch && r.uploadEpoch!=upload);
    upload=r.uploadEpoch;
    __block _Atomic unsigned posted=0;
    [r onCompletion:^BOOL{ ++posted; return YES; }];
    id<MTLResidencySet> successor=[r testRealResidency];
    CHECK(prefix!=successor);
    // The prior 672 draws put the threshold at 448. One 224-draw
    // batch is too early and a third batch must stay behind the lead.
    for (unsigned i=0;i<3;++i) {
        id<MTL4CommandBuffer> before=r.commands;
        CHECK(drawBatch(c,render,224));
        CHECK(![r splitThreshold:224 splits:0]);
        CHECK([r cutAfterEncoder]);
        CHECK((r.commands!=before)==(ahead && i==1));
        CHECK(r.uploadEpoch==upload);
    }
    if (ahead) {
        CHECK(![prefix containsAllocation:c.output] && ![successor containsAllocation:c.inputs]);
        // Force the producer vector to grow while the cut still waits on
        // the worker. Only the terminal buffer should see these additions.
        for (unsigned i=0;i<300;i++) {
            id<MTLBuffer> b=[device newBufferWithLength:16 options:MTLResourceStorageModeShared];
            CHECK(b);
            [r.residency addAllocation:b];
        }
    }
    dispatch_semaphore_signal(release);
    CHECK(!stalled);
    uint64_t word=0;
    CHECK(pread(queryFD,&word,8,16384+128)==8 && !word && !posted);
    if (ahead) {
        // Both submissions must reach Metal before the GPU gate opens.
        uint64_t buffers,held;
        uint64_t until=dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC);
        while (!g3TestPublished(&buffers,&held) && dispatch_time(DISPATCH_TIME_NOW,0)<until)
            [NSThread sleepForTimeInterval:0.001];
        CHECK(g3TestPublished(&buffers,&held));
        CHECK([prefix containsAllocation:c.output] && [successor containsAllocation:c.inputs]);
        CHECK(successor.allocationCount<300);
    }
    gate.signaledValue=2;
    CHECK([r waitPredicate:0x200080 needsSeal:&seal error:&error] && !seal);
    CHECK(pread(queryFD,&word,8,16384+128)==8 && word==((1ull<<63)|26) && !posted);
    CHECK([r submit:YES error:&error] && posted==1);
    CHECK(!prefix.allocationCount && !successor.allocationCount);
    // The next fixture uses a different backing file for the same physical
    // offsets. Production keeps one pool file for the entire replay.
    CHECK([r reclaimIdleWindows]==32768);
    queryFD=-1;
    fclose(file);
    return YES;
}

// A 68 MiB working set crosses the 64 MiB pressure limit. Dropping
// a live mapping cannot free its memory and creates duplicates on reuse.
static BOOL checkWindowPressure(id<MTLDevice> device) {
    FILE *file=tmpfile();
    CHECK(file && !ftruncate(fileno(file),WindowCount*WindowSize));
    queryFD=fileno(file);
    NSError *error=nil;
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:[device newMTL4CommandQueue] error:&error];
    CHECK(r && ![r reclaimIdleWindows] && [r begin:&error]);
    G3Range first[WindowCount];
    for (unsigned pass=0;pass<3;pass++) for (unsigned i=0;i<WindowCount;i++) {
        G3Range v=[r guestRange:WindowBase+i*WindowSize bytes:1024];
        CHECK(v.contents);
        if (!pass) first[i]=v;
        else CHECK(v.contents==first[i].contents && v.gpuAddress==first[i].gpuAddress);
    }
    CHECK(![r reclaimIdleWindows]);
    CHECK([r submit:YES error:&error]);
    CHECK([r trimWindowsTo:64u<<20]);
    CHECK([r reclaimIdleWindows]==(64u<<20));
    queryFD=-1;
    fclose(file);
    return YES;
}

// Keep the producer blocked until *after* submitting the consumer. Both
// visibility slots and both indexed draws run on the actual Metal queue.
static BOOL checkMeshPredicate(G3RecordCase *c,id<MTLDevice> device,id<MTLRenderPipelineState> render,
                               id<MTLComputePipelineState> kernel) {
    uint32_t packets[]={0xc0042701,3,1,0,3,0,0xc0012000,0,0};
    CHECK(g3IndexedPredicateRun(packets,9) && !g3IndexedPredicateRun(packets,8));
    packets[0]=0xc0042700;
    CHECK(!g3IndexedPredicateRun(packets,9));
    packets[0]=0xc0042d01;
    CHECK(!g3IndexedPredicateRun(packets,9));
    NSError *error=nil;
    G3MetalReplay *r=c.replay;
    FILE *file=tmpfile();
    CHECK(file && !ftruncate(fileno(file),32768));
    queryFD=fileno(file);
    r.gpuPredicates=YES;
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(gate && kernel);
    [c.queue waitForEvent:gate value:1];
    CHECK([r begin:&error]);
    G3Range guest=[r guestRange:0x200000 bytes:1024];
    CHECK(guest.contents);
    CHECK(![r reclaimIdleWindows]);
    unsigned slots[2]={0};
    id<MTLBuffer> snapshot=nil;
    for (unsigned consumer=0;consumer<2;consumer++) {
        [r.residency addAllocation:c.inputs];
        [r.residency addAllocation:c.image];
        unsigned base=0;
        id<MTLBuffer> counts=[r visibilityBufferFrom:&base];
        CHECK(counts && (base+2)*8<=counts.length);
        G3Range args={0},ib={0};
        if (consumer) {
            CHECK(g3BeginPredicateDraws(r,device,kernel,snapshot,&args,&error));
            ib=[r allocate:8];
            CHECK(ib.contents);
            uint16_t indices[]={0,1,2};
            memcpy(ib.contents,indices,sizeof(indices));
        }
        MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
        pass.colorAttachments[0].texture=c.image;
        pass.colorAttachments[0].loadAction=MTLLoadActionClear;
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
        pass.visibilityResultBuffer=counts;
        id<MTL4RenderCommandEncoder> enc=[r.commands renderCommandEncoderWithDescriptor:pass];
        CHECK(prepareRender(c,enc,render));
        oneDraw(c,enc,2);
        for (unsigned i=0;i<2;i++) {
            [enc setVisibilityResultMode:MTLVisibilityResultModeCounting offset:(base+i)*8];
            if (consumer) {
                [enc drawIndexedPrimitives:MTLPrimitiveTypeTriangle indexType:MTLIndexTypeUInt16
                    indexBuffer:ib.gpuAddress indexBufferLength:8 indirectBuffer:g3AppendPredicate(args,slots[i],3,1,0,0)];
            } else {
                [enc setScissorRect:(MTLScissorRect){0,0,1-i,1}];
                [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
            }
        }
        [enc endEncoding];
        [r encoded:@[counts,c.image,c.inputs,render]];
        CHECK([r consumeVisibility:2]);
        if (!consumer) {
            for (unsigned i=0;i<2;i++) {
                CHECK([r visibility:nil from:0 count:0 event:0x200000+128*i]);
                CHECK([r visibility:counts from:base+i count:1 event:0x200008+128*i]);
            }
            CHECK(![r meshPredicate:0x200000 slot:slots]);
            CHECK([r sealVisibility:&error]);
            mapping=4;
            CHECK(![r meshPredicate:0x200000 slot:slots]);
            mapping=2;
            snapshot=[r meshPredicate:0x200000 slot:slots];
            CHECK(snapshot==counts && snapshot==[r meshPredicate:0x200080 slot:slots+1]);
            CHECK(slots[0]==base && slots[1]==base+1);
        } else {
            CHECK([r submit:NO error:&error] && !gate.signaledValue);
            gate.signaledValue=1;
            CHECK([r submit:YES error:&error]);
            uint64_t *result=(uint64_t *)counts.contents+base;
            CHECK(result[0]==1 && result[1]==0);
            const uint64_t *words=guest.contents;
            CHECK((words[0]&words[1]&(1ull<<63)) && words[1]-words[0]==1);
            for (unsigned i=2;i<16;i++) CHECK(words[i]==(1ull<<63));
            CHECK(![r meshPredicate:0x200000 slot:slots]);
        }
    }
    // The producer is retired, but the CP may still reference its slots.
    unsigned base=0;
    CHECK([r begin:&error] && [r visibilityBufferFrom:&base]!=snapshot);
    CHECK([r reclaimIdleWindows]==32768);
    CHECK(![r reclaimIdleWindows]);
    G3Range remapped=[r guestRange:0x200000 bytes:1024];
    CHECK(remapped.contents && (*(uint64_t *)remapped.contents&(1ull<<63)));
    CHECK(![r reclaimIdleWindows]);
    CHECK([r submit:YES error:&error]);
    [r advanceFrame];
    CHECK([r begin:&error] && [r visibilityBufferFrom:&base]==snapshot);
    CHECK([r submit:YES error:&error]);
    r.gpuPredicates=NO;
    queryFD=-1;
    fclose(file);
    return YES;
}

static BOOL exercise(id<MTLDevice> device,id<MTLRenderPipelineState> render,
                     id<MTLRenderPipelineState> sample,
                     id<MTLComputePipelineState> compute,BOOL recording,BOOL merge,
                     NSString *outputPath,id<MTLComputePipelineState> predicate) {
    CHECK(checkReplayTiming());
    NSError *error=nil;
    G3RecordCase *a=makeCase(device,0x12340000u,recording);
    // The original recorder admits one producer. A second independent replay
    // must stay synchronous and must not disturb the first replay's records.
    G3RecordCase *b=makeCase(device,0x98760000u,NO);
    gGate=[device newSharedEvent];
    gTailGate=[device newSharedEvent];
    id<MTLSharedEvent> markerA=[device newSharedEvent],markerB=[device newSharedEvent];
    dispatch_semaphore_t completionA=dispatch_semaphore_create(0);
    dispatch_semaphore_t completionB=dispatch_semaphore_create(0);
    CHECK(a && b && gGate && gTailGate && markerA && markerB && completionA && completionB && render && compute);
    gWatchdog=dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER,0,0,
                                      dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0));
    CHECK(gWatchdog);
    dispatch_source_set_timer(gWatchdog,dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_SEC),
                              DISPATCH_TIME_FOREVER,0);
    dispatch_source_set_event_handler(gWatchdog,^{
        atomic_store(&gTimedOut,1);
        gGate.signaledValue=1;
        gTailGate.signaledValue=1;
    });
    dispatch_resume(gWatchdog);
    [a.queue waitForEvent:gGate value:1];
    [b.queue waitForEvent:gGate value:1];
    CHECK(beginCase(a) && beginCase(b));
    if (recording) {
        // One record reaches the encoder during a PSO stall, even before
        // a pass boundary. An empty second publication is harmless.
        dispatch_semaphore_t tail=dispatch_semaphore_create(0);
        [a.replay testEncoderBlock:^{ dispatch_semaphore_signal(tail); }];
        [a.replay publishBeforePipelineWait];
        [a.replay publishBeforePipelineWait];
        CHECK(!dispatch_semaphore_wait(tail,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
        CHECK(published(0,NO) && !gGate.signaledValue);

        // A closed group below the usual 512-record watermark can reach
        // the CPU worker without committing any work ahead of the gate.
        dispatch_semaphore_t started=dispatch_semaphore_create(0);
        for (unsigned i=0;i<191;++i) [a.replay testEncoderBlock:^{}];
        [a.replay testEncoderBlock:^{ dispatch_semaphore_signal(started); }];
        [a.replay encoded:@[]];
        CHECK(!dispatch_semaphore_wait(started,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
        CHECK(published(0,NO) && !gGate.signaledValue);
    }

    // Reuse the descriptor across both queues and mutate it after creation.
    // Every pass after the first loads pixels produced by earlier segments.
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    [a.replay onCompletion:^BOOL{
        atomic_fetch_add(&gCompleted[0],1);
        dispatch_semaphore_signal(completionA);
        return YES;
    }];
    // Repeat identical writes to exercise large batches with the same image.
    BOOL large=!getenv("DM_NVN_CUT");
    BOOL ahead=large && !getenv("DM_NVN_CUT_BUSY");
    enum { AheadDraws=224 };
    _Static_assert(AheadDraws%(2*DrawsPerSegment)==0,"exercise the exact handoff threshold");
    unsigned rendered=0;
    for (unsigned segment=0;segment<Segments;segment++) {
        // A busy queue must retain the count across two 112-draw passes.
        // Neither pass alone qualifies for the 224-draw handoff.
        unsigned repeats=large ? AheadDraws/DrawsPerSegment : 1;
        if (large && (segment==1 || segment==2)) repeats/=2;
        rendered+=DrawsPerSegment*repeats;
        pass.colorAttachments[0].texture=a.image;
        pass.colorAttachments[0].loadAction=segment ? MTLLoadActionLoad : MTLLoadActionClear;
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
        pass.colorAttachments[0].clearColor=MTLClearColorMake(0,0,0,0);
        id<MTL4RenderCommandEncoder> ar=[a.replay.commands renderCommandEncoderWithDescriptor:pass];
        pass.colorAttachments[0].texture=b.image;
        id<MTL4RenderCommandEncoder> br=[b.replay.commands renderCommandEncoderWithDescriptor:pass];
        pass.colorAttachments[0].texture=a.untouched;
        pass.colorAttachments[0].clearColor=MTLClearColorMake(1,0,1,1);
        CHECK(prepareRender(a,ar,render) && prepareRender(b,br,render));
        unsigned first=segment*DrawsPerSegment;
        for (unsigned j=0;j<repeats;j++)
            for (unsigned p=first;p<first+DrawsPerSegment;p++) { oneDraw(a,ar,p); oneDraw(b,br,p); }
        [ar endEncoding];
        [br endEncoding];
        [a.replay encoded:@[a.inputs,a.image,a.untouched,a.replay.vertex,a.replay.fragment,render]];
        [b.replay encoded:@[b.inputs,b.image,b.untouched,b.replay.vertex,b.replay.fragment,render]];

        // The gate holds the first commit in flight. A default large batch
        // may follow it exactly once, even if more draws accumulate.
        id<MTL4CommandBuffer> before=a.replay.commands;
        [a.replay breakPass:G3Target draws:DrawsPerSegment*repeats];
        CHECK([a.replay cutAfterEncoder]);
        BOOL expectCut=segment==0 || (recording && merge) || (ahead && segment==2);
        CHECK((a.replay.commands!=before)==expectCut);
        if (large && segment==0) {
            CHECK(published(1,NO));
            CHECK(![a.replay splitThreshold:AheadDraws-1 splits:0]);
            CHECK([a.replay splitThreshold:AheadDraws splits:0]==(ahead ? 128u : 0u));
            CHECK(![a.replay splitThreshold:AheadDraws splits:2]);
        }
        if (ahead && segment==2) {
            CHECK(published(2,NO));
            CHECK(![a.replay splitThreshold:AheadDraws splits:0]);
        }
        CHECK(!atomic_load(&gCompleted[0]));
    }
    if (recording) {
        // Neither the GPU nor the producer can advance. The encoder worker
        // must deliver even its last held segment without a submit or drain.
        CHECK(published(merge ? Segments : ahead ? 2 : 1,merge));
        CHECK(!gGate.signaledValue && !atomic_load(&gCompleted[0]));
    }
    for (G3RecordCase *c in @[a,b]) {
        // The first draw reads only buffers. Later vertex invocations read
        // the prior attachment, including writes across recorder segments.
        pass.colorAttachments[0].texture=c.duplicate;
        pass.colorAttachments[0].loadAction=MTLLoadActionDontCare;
        id<MTL4RenderCommandEncoder> reader=[c.replay.commands renderCommandEncoderWithDescriptor:pass];
        CHECK(prepareRender(c,reader,render));
        oneDraw(c,reader,0);
        [reader setRenderPipelineState:sample];
        [c.replay.vertex setTexture:c.image.gpuResourceID atIndex:0];
        BOOL ordered=NO;
        for (unsigned p=1;p<Pixels;p++) {
            g3OrderVertexImages(reader,&ordered);
            [c.replay.vertex setAddress:c.inputs.gpuAddress+renderOffset(2,p) atIndex:1];
            oneDraw(c,reader,p);
        }
        CHECK(ordered);
        [reader endEncoding];
        [c.replay encoded:@[c.inputs,c.image,c.duplicate,c.replay.vertex,c.replay.fragment,render,sample]];
        id<MTL4ComputeCommandEncoder> copy=[c.replay.commands computeCommandEncoder];
        CHECK(copy);
        orderedCompute(copy);
        [copy copyFromTexture:c.duplicate toTexture:c.image];
        [copy endEncoding];
        [c.replay encoded:@[c.image,c.duplicate]];
    }
    id<MTL4ComputeCommandEncoder> ac=[a.replay.commands computeCommandEncoder];
    id<MTL4ComputeCommandEncoder> bc=[b.replay.commands computeCommandEncoder];
    CHECK(prepareCompute(a,ac,compute) && prepareCompute(b,bc,compute));
    // Three or more records per dispatch guarantee multiple full chunk
    // boundaries, with both queues interleaved and each table rewritten.
    for (unsigned i=0;i<Dispatches;i++) { oneDispatch(a,ac,i); oneDispatch(b,bc,i); }
    [ac endEncoding];
    [bc endEncoding];
    [a.replay encoded:@[a.inputs,a.output,a.duplicate,a.replay.fragment,compute]];
    [b.replay encoded:@[b.inputs,b.output,b.duplicate,b.replay.fragment,compute]];
    [b.replay onCompletion:^BOOL{
        atomic_fetch_add(&gCompleted[1],1);
        dispatch_semaphore_signal(completionB);
        return YES;
    }];
    CHECK([a.replay submit:NO error:&error]);
    CHECK([b.replay submit:NO error:&error]);
    CHECK(!a.replay.commands && !b.replay.commands);
    CHECK(!atomic_load(&gCompleted[0]) && !atomic_load(&gCompleted[1]));
    CHECK(((const uint8_t *)a.output.contents)[0]==0xcd && ((const uint8_t *)b.output.contents)[0]==0xcd);
    CHECK(!atomic_load(&gTimedOut));
    // Markers and a second gate come after submit returns. Any late segment
    // or completion signal is stuck behind the second gate, exposing a submit
    // that returned before its work entered the queue.
    [a.queue signalEvent:markerA value:1];
    [b.queue signalEvent:markerB value:1];
    [a.queue waitForEvent:gTailGate value:1];
    [b.queue waitForEvent:gTailGate value:1];
    gGate.signaledValue=1;
    CHECK(dispatch_semaphore_wait(completionA,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))==0);
    CHECK(dispatch_semaphore_wait(completionB,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))==0);
    // The markers themselves must have passed while the tail gates are shut.
    uint64_t deadline=dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC);
    while ((!markerA.signaledValue || !markerB.signaledValue) && dispatch_time(DISPATCH_TIME_NOW,0)<deadline)
        [NSThread sleepForTimeInterval:0.001];
    CHECK(markerA.signaledValue==1 && markerB.signaledValue==1);
    CHECK(atomic_load(&gCompleted[0])==1 && atomic_load(&gCompleted[1])==1);
    CHECK(!atomic_load(&gTimedOut) && !atomic_load(&gStops));
    NSMutableData *snapshot=[NSMutableData data];
    CHECK(readCase(a,snapshot) && readCase(b,snapshot));

    CHECK(!atomic_load(&gTimedOut));
    gTailGate.signaledValue=1;
    CHECK([a.replay submit:YES error:&error] && [b.replay submit:YES error:&error]);
    CHECK(atomic_load(&gCompleted[0])==1 && atomic_load(&gCompleted[1])==1);
    CHECK(checkCachedMaterial(a,device,snapshot) && checkCachedMaterial(b,device,snapshot));
    for (unsigned i=0;i<60;++i) [a.replay profileFrame];
    if (recording) CHECK(g3TestLargestChunk()==768);
    if (large && recording && !merge) CHECK(checkTransferOverlap(a,device,render,compute,ahead));
    if (large && recording && !merge) CHECK(checkQueryLead(a,device,render,ahead));
    if (ahead && recording && !merge) CHECK(checkVideoHandoff(a,device,render));
    CHECK(checkMovieWriters(a,device,render));
    CHECK(checkScanoutWrites(a,render));
    CHECK(checkMeshPredicate(a,device,render,predicate));
    CHECK(checkWindowPressure(device));
    CHECK([snapshot writeToFile:outputPath atomically:YES]);
    releaseGate();
    printf("PASS: Metal 4 record mode=%d merge=%d, 2 replays, %u draws and %u dispatches each, %lu bytes\n",
           recording,merge,rendered+Pixels,Dispatches,(unsigned long)snapshot.length);
    return YES;
}

int main(int argc,const char **argv) {
    @autoreleasepool {
        if (argc!=5 || (strcmp(argv[3],"0") && strcmp(argv[3],"1")) ||
            (strcmp(argv[4],"0") && strcmp(argv[4],"1"))) return 2;
        // Install the actual phone defaults before the vendor policy's first read.
        if (!g3InstallMobilePlayDefaults() || g3FlightCapacity(4ull<<30)!=6 ||
            g3FlightCapacity(12ull<<30)!=G3PostCount) return 1;
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
            fprintf(stderr,"A Metal 4 device is required\n"); return 77;
        }
        NSError *error=nil;
        id<MTLLibrary> library=[device newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:&error];
        id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
        MTL4LibraryFunctionDescriptor *vertex=[MTL4LibraryFunctionDescriptor new];
        MTL4LibraryFunctionDescriptor *fragment=[MTL4LibraryFunctionDescriptor new];
        MTL4LibraryFunctionDescriptor *kernel=[MTL4LibraryFunctionDescriptor new];
        vertex.library=fragment.library=kernel.library=library;
        vertex.name=@"record_vertex"; fragment.name=@"record_fragment"; kernel.name=@"record_compute";
        MTL4RenderPipelineDescriptor *rd=[MTL4RenderPipelineDescriptor new];
        rd.vertexFunctionDescriptor=vertex; rd.fragmentFunctionDescriptor=fragment;
        rd.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle; rd.rasterSampleCount=1;
        rd.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA32Uint;
        id<MTLRenderPipelineState> rp=[compiler newRenderPipelineStateWithDescriptor:rd compilerTaskOptions:nil error:&error];
        vertex.name=@"read_attachment";
        rd.vertexFunctionDescriptor=vertex;
        id<MTLRenderPipelineState> sample=[compiler newRenderPipelineStateWithDescriptor:rd compilerTaskOptions:nil error:&error];
        MTL4ComputePipelineDescriptor *cd=[MTL4ComputePipelineDescriptor new];
        cd.computeFunctionDescriptor=kernel;
        id<MTLComputePipelineState> cp=[compiler newComputePipelineStateWithDescriptor:cd compilerTaskOptions:nil error:&error];
        kernel.name=@"g3_predicate_indexed";
        cd.computeFunctionDescriptor=kernel;
        id<MTLComputePipelineState> predicate=[compiler newComputePipelineStateWithDescriptor:cd compilerTaskOptions:nil error:&error];
        if (!library || !compiler || !rp || !sample || !cp || !predicate) {
            fprintf(stderr,"Metal 4 pipeline: %s\n",error.description.UTF8String ?: "unknown error");
            return 1;
        }
        return exercise(device,rp,sample,cp,argv[3][0]=='1',argv[4][0]=='1',@(argv[2]),predicate) ? 0 : 1;
    }
}
