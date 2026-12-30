// SPDX-License-Identifier: GPL-2.0-or-later
// Standalone Metal 4 tests. The only guest memory is an anonymous test file.
#import "QueueOrder.h"
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "MetalReplay.h"
#import "Timeline.h"
@interface G3MetalReplay (RetirementTest)
- (BOOL)waitFor:(uint64_t)fence error:(NSError **)error;
@end
#include "Dma.h"
#include "SubmitValidation.h"
#include "GnmRegisters.h"
#if TARGET_OS_OSX
#include "Bootstrap.h"
#include "PassLookahead.h"
#include "PostArguments.h"
#endif

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "FAIL %s:%d: %s\n", __func__, __LINE__, #expr); \
        return NO; \
    } \
} while (0)

enum { MiB = 1024 * 1024, ViewBytes = 8 * MiB, BackingBytes = 16 * MiB };
static int backingFD = -1;
static uint8_t *viewA, *viewB;
static uint64_t viewBOffset, generation = 2;
static _Atomic unsigned stopCalls;

// Both guest VAs really are shared mappings of the same temporary file.
int runtime_memory_metal_window(uintptr_t address, uint64_t size,
                                uint64_t *physical, uint64_t *capacity) {
    uint64_t offset;
    if (!size) return -1;
    if (address >= (uintptr_t)viewA && address - (uintptr_t)viewA < ViewBytes)
        offset = address - (uintptr_t)viewA;
    else if (address >= (uintptr_t)viewB && address - (uintptr_t)viewB < ViewBytes)
        offset = address - (uintptr_t)viewB + viewBOffset;
    else return -1;
    if (offset > BackingBytes || size > BackingBytes - offset) return -1;
    if (address >= (uintptr_t)viewA && address - (uintptr_t)viewA < ViewBytes) {
        if (size > ViewBytes - (address - (uintptr_t)viewA)) return -1;
    } else if (size > ViewBytes - (address - (uintptr_t)viewB)) return -1;
    *physical = offset;
    *capacity = BackingBytes;
    return backingFD;
}

uint64_t runtime_memory_metal_generation(void) { return generation; }
void gow3_ios_post_stop(const char *reason) {
    atomic_fetch_add(&stopCalls, 1);
    fprintf(stderr, "Unexpected replay stop: %s\n", reason ?: "(no reason)");
}

static BOOL makeBacking(void) {
    char path[PATH_MAX];
    const char *tmp=getenv("TMPDIR");
    CHECK(tmp && snprintf(path,sizeof(path),"%s/g3-timeline-memory-XXXXXX",tmp)<(int)sizeof(path));
    backingFD = mkstemp(path);
    CHECK(backingFD >= 0);
    CHECK(unlink(path) == 0);
    CHECK(ftruncate(backingFD, BackingBytes) == 0);
    viewA = mmap(NULL, ViewBytes, PROT_READ | PROT_WRITE, MAP_SHARED, backingFD, 0);
    viewB = mmap(NULL, ViewBytes, PROT_READ | PROT_WRITE, MAP_SHARED, backingFD, 0);
    CHECK(viewA != MAP_FAILED && viewB != MAP_FAILED && viewA != viewB);
    viewA[71] = 0x9d;
    CHECK(viewB[71] == 0x9d);
    return YES;
}

static BOOL remapB(uint64_t offset) {
    void *mapped = mmap(viewB, ViewBytes, PROT_READ | PROT_WRITE,
                        MAP_SHARED | MAP_FIXED, backingFD, (off_t)offset);
    CHECK(mapped == viewB);
    viewBOffset = offset;
    generation += 2;
    return YES;
}

static BOOL timelineReordering(id<MTLDevice> device) {
    G3Timeline *t = [[G3Timeline alloc] initWithDevice:device];
    CHECK(t && t.signal && t.done == 0);
    NSMutableArray<NSNumber *> *order = [NSMutableArray array];
    const uint64_t capacity = G3PostCount;
    CHECK(capacity > 1);
    for (uint64_t n = 1; n <= capacity; ++n) {
        uint64_t sequence = n;
        CHECK([t registerFence:n actions:@[^BOOL{ [order addObject:@(sequence)]; return YES; }]]);
    }
    CHECK(![t registerFence:capacity + 1 actions:@[]]); // ring is still full
    CHECK(![t registerFence:capacity actions:@[]]);
    for (uint64_t n = capacity; n > 1; --n) [t feedback:n error:nil];
    [t feedback:capacity error:nil];
    [t feedback:capacity + 1 error:nil]; // never registered
    CHECK(t.done == 0 && order.count == 0 && ![t early:1]);
    [t feedback:1 error:nil];
    CHECK(t.done == capacity && order.count == capacity);
    for (uint64_t n = 0; n < capacity; ++n) CHECK(order[n].unsignedLongLongValue == n + 1);

    // The next sequence reuses the same ring entry as sequence 1.
    CHECK([t registerFence:capacity + 1 actions:@[^BOOL{ [order addObject:@(capacity + 1)]; return YES; }]]);
    [t feedback:1 error:nil];
    [t feedback:capacity error:nil];
    CHECK(t.done == capacity && order.count == capacity && ![t early:capacity + 1]);
    [t feedback:capacity + 1 error:nil];
    [t feedback:capacity + 1 error:nil];
    CHECK(t.done == capacity + 1 && order.count == capacity + 1 &&
          order.lastObject.unsignedLongLongValue == capacity + 1);
    CHECK(![t appendAction:^BOOL{ return NO; } toFence:capacity + 1]);
    CHECK([t registerFence:capacity + 2 actions:@[^BOOL{ [order addObject:@(capacity + 2)]; return YES; }]]);
    CHECK([t appendAction:^BOOL{ [order addObject:@(capacity + 3)]; return YES; } toFence:capacity + 2]);
    CHECK([t appendAction:^BOOL{ [order addObject:@(capacity + 4)]; return YES; } toFence:capacity + 2]);
    [t feedback:capacity + 2 error:nil];
    [t feedback:capacity + 2 error:nil];
    CHECK(t.done == capacity + 2 && order.count == capacity + 4 &&
          order[capacity + 1].unsignedLongLongValue == capacity + 2 &&
          order[capacity + 2].unsignedLongLongValue == capacity + 3 &&
          order[capacity + 3].unsignedLongLongValue == capacity + 4);
    return YES;
}

static BOOL timelineQueueEvent(id<MTLDevice> device) {
    G3Timeline *t = [[G3Timeline alloc] initWithDevice:device];
    id<MTL4CommandQueue> queue = [device newMTL4CommandQueue];
    id<MTLSharedEvent> gate = [device newSharedEvent];
    id<MTL4CommandAllocator> allocator = [device newCommandAllocator];
    id<MTL4CommandBuffer> commands = [device newCommandBuffer];
    NSError *error = nil;
    id<MTLResidencySet> set = [device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTLBuffer> src = [device newBufferWithLength:4096 options:MTLResourceStorageModeShared];
    id<MTLBuffer> dst = [device newBufferWithLength:4096 options:MTLResourceStorageModeShared];
    CHECK(t && queue && gate && allocator && commands && set && src && dst);
    for (unsigned i = 0; i < 4096; ++i) ((uint8_t *)src.contents)[i] = (uint8_t)(i * 37 + 9);
    memset(dst.contents, 0, 4096);
    [set addAllocation:src];
    [set addAllocation:dst];
    [set commit];
    [commands beginCommandBufferWithAllocator:allocator];
    [commands useResidencySet:set];
    id<MTL4ComputeCommandEncoder> copy = [commands computeCommandEncoder];
    CHECK(copy);
    [copy copyFromBuffer:src sourceOffset:0 toBuffer:dst destinationOffset:0 size:4096];
    [copy endEncoding];
    [commands endCommandBuffer];

    _Atomic unsigned called = 0, correct = 0;
    _Atomic unsigned *calledPtr = &called, *correctPtr = &correct;
    CHECK([t registerFence:1 actions:@[^BOOL{
        atomic_fetch_add(calledPtr, 1);
        if (!memcmp(src.contents, dst.contents, 4096)) atomic_store(correctPtr, 1);
        return YES;
    }]]);
    // The gate is a separate event controlled by the test. The timeline's
    // event is signaled only by the real queue, after its real GPU copy.
    [queue waitForEvent:gate value:1];
    id<MTL4CommandBuffer> batch[] = {commands};
    [queue commit:batch count:1];
    [queue signalEvent:t.signal value:1];
    CHECK(![t early:1] && t.done == 0 && atomic_load(&called) == 0);
    uint64_t start = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    CHECK(![t wait:1 timeoutMS:30 error:&error]);
    uint64_t elapsed = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) - start;
    CHECK(error && elapsed >= 10 * 1000000ull && elapsed < 2000 * 1000000ull);
    CHECK(t.done == 0 && atomic_load(&called) == 0);
    gate.signaledValue = 1;
    CHECK([t.signal waitUntilSignaledValue:1 timeoutMS:5000]);
    CHECK([t early:1] && t.done == 1);
    CHECK(atomic_load(&called) == 1 && atomic_load(&correct) == 1);
    [t feedback:1 error:nil];
    CHECK(atomic_load(&called) == 1);
    return YES;
}

static BOOL timelineErrors(id<MTLDevice> device) {
    G3Timeline *t = [[G3Timeline alloc] initWithDevice:device];
    id<MTL4CommandQueue> queue = [device newMTL4CommandQueue];
    _Atomic unsigned called = 0;
    _Atomic unsigned *count = &called;
    CHECK(t && queue);
    CHECK([t registerFence:1 actions:@[^BOOL{ atomic_fetch_add(count, 1); return YES; }]]);
    NSError *timeout = nil;
    uint64_t start = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    CHECK(![t wait:1 timeoutMS:0 error:&timeout]);
    CHECK(timeout && clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) - start < 1000 * 1000000ull);

    // Even a genuinely signaled event cannot override an already-reported
    // submission error. This does not simulate a GPU execution fault.
    [queue signalEvent:t.signal value:1];
    CHECK([t.signal waitUntilSignaledValue:1 timeoutMS:5000]);
    NSError *failure = [NSError errorWithDomain:@"G3TestFeedback" code:42 userInfo:nil];
    [t feedback:1 error:failure];
    NSError *observed = nil;
    CHECK(![t wait:1 timeoutMS:100 error:&observed]);
    CHECK([observed.domain isEqualToString:failure.domain] && observed.code == failure.code);
    CHECK(t.done == 0 && ![t early:1] && atomic_load(&called) == 0);
    CHECK(![t registerFence:2 actions:@[]]);

    // Failed writeback cannot signal an interrupt or complete a later fence.
    G3Timeline *write=[[G3Timeline alloc] initWithDevice:device];
    CHECK(([write registerFence:1 actions:@[^BOOL{ return NO; },
                                          ^BOOL{ atomic_fetch_add(count,1); return YES; }]]));
    CHECK([write registerFence:2 actions:@[^BOOL{ atomic_fetch_add(count,1); return YES; }]]);
    [write feedback:2 error:nil];
    [write feedback:1 error:nil];
    CHECK(write.failed && write.done==0 && ![write wait:1 timeoutMS:5 error:&observed]);
    CHECK(observed.code==2 && atomic_load(count)==0 && ![write registerFence:3 actions:@[]]);
    [write feedback:1 error:nil];
    CHECK(atomic_load(count)==0);

    // A delayed error cannot undo a write already published by the GPU
    // event. It must poison the queue, wake callers and never run it twice.
    G3Timeline *late=[[G3Timeline alloc] initWithDevice:device];
    CHECK([late registerFence:1 actions:@[^BOOL{ atomic_fetch_add(count,1); return YES; }]]);
    [queue signalEvent:late.signal value:1];
    CHECK([late.signal waitUntilSignaledValue:1 timeoutMS:5000]);
    CHECK([late early:1] && atomic_load(count)==1);
    [late feedback:1 error:failure];
    CHECK(![late early:1] && ![late wait:1 timeoutMS:10 error:&observed]);
    CHECK(observed==failure && atomic_load(count)==1 && ![late registerFence:2 actions:@[]]);
    return YES;
}

static BOOL timelineRaces(id<MTLDevice> device) {
    G3Timeline *t = [[G3Timeline alloc] initWithDevice:device];
    id<MTL4CommandQueue> queue = [device newMTL4CommandQueue];
    CHECK(t && queue);
    _Atomic unsigned called = 0;
    _Atomic unsigned *count = &called;
    dispatch_queue_t workers = dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0);
    for (uint64_t sequence = 1; sequence <= 64; ++sequence) {
        CHECK([t registerFence:sequence actions:@[^BOOL{ atomic_fetch_add(count, 1); return YES; }]]);
        [queue signalEvent:t.signal value:sequence];
        CHECK([t.signal waitUntilSignaledValue:sequence timeoutMS:5000]);
        dispatch_group_t group = dispatch_group_create();
        for (unsigned worker = 0; worker < 8; ++worker) {
            dispatch_group_async(group, workers, ^{
                if (worker & 1) [t feedback:sequence error:nil];
                else (void)[t early:sequence];
            });
        }
        CHECK(!dispatch_group_wait(group, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
        CHECK(t.done == sequence && atomic_load(&called) == sequence);
    }

    // A published fence must never get ahead of its last completion write.
    G3Timeline *slow = [[G3Timeline alloc] initWithDevice:device];
    dispatch_semaphore_t entered = dispatch_semaphore_create(0);
    dispatch_semaphore_t release = dispatch_semaphore_create(0);
    dispatch_semaphore_t waited = dispatch_semaphore_create(0);
    dispatch_semaphore_t feedbackDone = dispatch_semaphore_create(0);
    __block BOOL waitOK = NO;
    _Atomic unsigned finished = 0;
    _Atomic unsigned *finishedPtr = &finished;
    CHECK([slow registerFence:1 actions:@[^BOOL{
        dispatch_semaphore_signal(entered);
        if (!dispatch_semaphore_wait(release, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)))
            atomic_store(finishedPtr, 1);
        return YES;
    }]]);
    dispatch_async(workers, ^{ [slow feedback:1 error:nil]; dispatch_semaphore_signal(feedbackDone); });
    CHECK(!dispatch_semaphore_wait(entered, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    NSError *blocked=nil;
    CHECK(![slow wait:1 timeoutMS:20 error:&blocked] && blocked.code==1);
    CHECK(!slow.failed && atomic_load(&finished)==0);
    dispatch_async(workers, ^{ waitOK = [slow wait:1 timeoutMS:2000 error:nil]; dispatch_semaphore_signal(waited); });
    CHECK(dispatch_semaphore_wait(waited, dispatch_time(DISPATCH_TIME_NOW, 30 * NSEC_PER_MSEC)) != 0);
    CHECK(slow.done == 0 && atomic_load(&finished) == 0);
    dispatch_semaphore_signal(release);
    CHECK(!dispatch_semaphore_wait(feedbackDone, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    CHECK(!dispatch_semaphore_wait(waited, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    CHECK(waitOK && slow.done == 1 && atomic_load(&finished) == 1);
    return YES;
}

static id<MTLComputePipelineState> makePipeline(id<MTLDevice> device, NSString *path) {
    NSError *error = nil;
    id<MTLLibrary> library = [device newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];
    id<MTL4Compiler> compiler = [device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    MTL4LibraryFunctionDescriptor *function = [MTL4LibraryFunctionDescriptor new];
    function.library = library;
    function.name = @"timeline_copy";
    MTL4ComputePipelineDescriptor *desc = [MTL4ComputePipelineDescriptor new];
    desc.computeFunctionDescriptor = function;
    id<MTLComputePipelineState> pipeline = [compiler newComputePipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    if (!library || !compiler || !pipeline) fprintf(stderr, "Metal 4 pipeline: %s\n", error.description.UTF8String);
    return pipeline;
}

static BOOL encodeCopy(G3MetalReplay *replay, id<MTLDevice> device,
                       id<MTLComputePipelineState> pipeline, MTLGPUAddress src,
                       MTLGPUAddress dst, NSUInteger bytes) {
    NSError *error = nil;
    MTL4ArgumentTableDescriptor *layout = [MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount = 2;
    id<MTL4ArgumentTable> table = [device newArgumentTableWithDescriptor:layout error:&error];
    CHECK(table && src && dst && bytes && !(bytes & 3));
    [table setAddress:src atIndex:0];
    [table setAddress:dst atIndex:1];
    id<MTL4ComputeCommandEncoder> encoder = [replay.commands computeCommandEncoder];
    CHECK(encoder);
    orderedCompute(encoder);
    [encoder setComputePipelineState:pipeline];
    [encoder setArgumentTable:table];
    [encoder dispatchThreads:MTLSizeMake(bytes / 4, 1, 1) threadsPerThreadgroup:MTLSizeMake(64, 1, 1)];
    [encoder endEncoding];
    [replay encoded:@[table, pipeline]];
    return YES;
}

static BOOL replayAliases(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    NSError *error = nil;
    G3MetalReplay *r = [[G3MetalReplay alloc] initWithDevice:device queue:[device newMTL4CommandQueue] error:&error];
    CHECK(r && [r begin:&error]);
    CHECK(![r guestRange:(uintptr_t)viewA + 1 bytes:2048].gpuAddress);
    CHECK(![r guestRange:(uintptr_t)viewA + ViewBytes - 512 bytes:2048].gpuAddress);
    CHECK(![r allocate:0].gpuAddress);
    CHECK(![r allocate:33 * MiB].gpuAddress);

    // The first Metal window crosses a 4 MiB boundary. The second window
    // starts there, so the same physical bytes can have two GPU addresses.
    // Force replacement of a short mapped window before its flight retires.
    G3Range small = [r guestRange:(uintptr_t)viewA bytes:2048];
    CHECK(small.gpuAddress && small.contents);
    G3Range first = [r guestRange:(uintptr_t)viewA + 4 * MiB - 1024 bytes:3072];
    G3Range reused = [r guestRange:(uintptr_t)viewB bytes:2048];
    CHECK(first.gpuAddress && reused.gpuAddress == first.gpuAddress - (4 * MiB - 1024));
    // The wider mapping replaced the cache entry. Its CPU and GPU bases
    // must agree at every offset, including requests through another VA.
    G3Range slice = [r guestRange:(uintptr_t)viewB + 4 * MiB - 512 bytes:1536];
    CHECK(slice.contents == (uint8_t *)first.contents + 512);
    CHECK(slice.gpuAddress == first.gpuAddress + 512 && slice.length == 1536);
    CHECK((uint8_t *)reused.contents + 4 * MiB - 1024 == first.contents);
    CHECK(small.gpuAddress != reused.gpuAddress);
    memset(small.contents, 0x37, 2048);
    CHECK(!memcmp(small.contents, reused.contents, 2048));
    G3Range second = [r guestRange:(uintptr_t)viewB + 4 * MiB bytes:2048];
    G3Range source = [r allocate:2048];
    G3Range result = [r allocate:2048];
    CHECK(first.gpuAddress && second.gpuAddress && source.gpuAddress && result.gpuAddress);
    CHECK(first.length == 3072 && second.length == 2048);
    for (unsigned i = 0; i < 2048 / 4; ++i) ((uint32_t *)source.contents)[i] = 0x8b010000u ^ (i * 101u);
    memset(result.contents, 0, 2048);
    memset(viewA + 4 * MiB, 0, 2048);
    CHECK(encodeCopy(r, device, pipeline, source.gpuAddress, first.gpuAddress + 1024, 2048));
    CHECK(encodeCopy(r, device, pipeline, second.gpuAddress, result.gpuAddress, 2048));
    dispatch_semaphore_t finished = dispatch_semaphore_create(0);
    _Atomic unsigned calls = 0, correct = 0;
    _Atomic unsigned *callsPtr = &calls, *correctPtr = &correct;
    [r onCompletion:^BOOL{
        atomic_fetch_add(callsPtr, 1);
        if (!memcmp(source.contents, result.contents, 2048) &&
            !memcmp(source.contents, viewB + 4 * MiB, 2048)) atomic_store(correctPtr, 1);
        dispatch_semaphore_signal(finished);
        return YES;
    }];
    CHECK([r submit:NO error:&error]);
    // Do not begin, submit, retire, or otherwise poke the replay after this.
    CHECK(!dispatch_semaphore_wait(finished, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    CHECK(atomic_load(&calls) == 1 && atomic_load(&correct) == 1);
    printf("GPU alias: %s Metal addresses, shared backing verified\n",
           first.gpuAddress + 1024 == second.gpuAddress ? "same" : "distinct");

    // The register writer receives already validated PM4 spans. Exercise
    // every length including misaligned pairs and the last word of a run.
    uint32_t packet[1025],registers[1026];
    for (unsigned i=0;i<1025;i++) packet[i]=0x80000000u+i;
    for (unsigned n=1;n<=1024;n++) {
        memset(registers,0,sizeof(registers));
        CHECK(!g3WriteRegisters(registers+1,packet+1,n,0));
        CHECK(!memcmp(registers+1,packet+1,n*4));
        CHECK(!g3WriteRegisters(registers+1,packet+1,n,0x51));
        registers[n]^=0x10;
        CHECK(g3WriteRegisters(registers+1,packet+1,n,0x51)==0x51);
        CHECK(!memcmp(registers+1,packet+1,n*4) && !registers[0] && !registers[n+1]);
    }

    // Original driver bounds each DCB separately. The opening battle
    // submits 71 and 72 DCBs together, and later frames can be larger.
    const uint32_t *dcbs[128];
    uint32_t sizes[128];
    for (unsigned i=0;i<128;i++) { dcbs[i]=(const uint32_t *)viewA; sizes[i]=4; }
    CHECK(!g3ValidateSubmit(0,NULL,NULL,NULL,NULL));
    CHECK(!g3ValidateSubmit(71,dcbs,sizes,NULL,NULL));
    CHECK(!g3ValidateSubmit(72,dcbs,sizes,NULL,NULL));
    CHECK(!g3ValidateSubmit(128,dcbs,sizes,NULL,NULL));
    sizes[71]=0x400000;
    CHECK(g3ValidateSubmit(72,dcbs,sizes,NULL,NULL));
    CHECK(!g3ValidateSubmit(71,dcbs,sizes,NULL,NULL));
    CHECK(g3ValidateSubmit(71,dcbs,sizes,NULL,sizes));

    // Exercise the original CP copy/fill against genuinely aliased VA
    // ranges and check invalidation through the other physical view.
    uintptr_t a=(uintptr_t)viewA+131072,b=(uintptr_t)viewB+131076;
    CHECK([r track:@"dma" kind:G3ImageRange address:a bytes:32]);
    CHECK([r track:@"after" kind:G3ImageRange address:a+32 bytes:32]);
    CHECK([r track:@"private" kind:G3TargetRange address:a+64 bytes:32]);
    CHECK(![r backingCurrent:b+60 bytes:8] && [r backingCurrent:b bytes:8]);
    uint32_t p[]={2u<<29,0xaabbccdd,0,(uint32_t)b,(uint32_t)(b>>32),8};
    G3Dma dma;
    CHECK(g3DecodeDma(p,6,&dma) && dma.fill && dma.destination==b && dma.size==8);
    g3ApplyDma(&dma,(void *)b,NULL);
    [r wrote:b bytes:dma.size];
    CHECK(![r valid:@"dma"] && [r valid:@"after"]);
    // Writes in tile order via one alias must leave gaps valid in another.
    CHECK([r track:@"first-tile" kind:G3ImageRange address:a+128 bytes:16]);
    CHECK([r track:@"tile-gap" kind:G3ImageRange address:a+144 bytes:16]);
    CHECK([r track:@"last-tile" kind:G3ImageRange address:a+160 bytes:16]);
    CHECK([r track:@"whole" kind:G3ImageRange address:a+128 bytes:48]);
    uint32_t runs[]={156,16,124,16};
    const uint64_t tiledAt[]={b-(uintptr_t)viewB+156,b-(uintptr_t)viewB+124};
    [r wroteRuns:runs count:2 physical:tiledAt];
    CHECK(![r valid:@"first-tile"] && ![r valid:@"last-tile"]);
    CHECK([r valid:@"tile-gap"] && ![r valid:@"whole"] && [r valid:@"after"]);
    CHECK([r track:@"clipped" kind:G3ImageRange address:a+132 bytes:12]);
    CHECK([r track:@"partial" kind:G3ImageRange address:a+162 bytes:8]);
    CHECK([r track:@"covered" kind:G3ImageRange address:a+128 bytes:48]);
    const uint32_t pixels32[]={156,124,168};
    [r wrotePixels32:pixels32 count:3 physicalBase:b-(uintptr_t)viewB];
    CHECK([r valid:@"tile-gap"] && [r valid:@"clipped"] && [r valid:@"after"]);
    CHECK(![r valid:@"partial"] && ![r valid:@"covered"]);
    // Cache only a texture uploaded from the still-current mapping; a
    // rejected replacement cannot roll the existing map ownership back.
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                          width:2 height:2 mipmapped:NO];
    id<MTLTexture> uploaded=[device newTextureWithDescriptor:d];
    NSData *cacheKey=[NSData dataWithBytes:"sampled-alias" length:13];
    CHECK(uploaded);
    CHECK([r cacheSampled:uploaded key:cacheKey address:a+128 bytes:16 generation:generation]);
    BOOL tracked=NO;
    CHECK([r sampled:cacheKey requiredWidth:0 wasTracked:&tracked]==uploaded && tracked);
    CHECK(![r cacheSampled:uploaded key:cacheKey address:a+128 bytes:16 generation:generation+2]);
    CHECK([r sampled:cacheKey]==uploaded);
    [r wrote:b+128 bytes:4]; // another VA, same physical sample backing
    CHECK(![r sampled:cacheKey requiredWidth:0 wasTracked:&tracked] && tracked);
    // The descriptor table can be rebuilt while its texture is still live.
    // Replace and forget through a different object with identical bytes.
    NSMutableData *equalKey=[cacheKey mutableCopy];
    id<MTLTexture> replacement=[device newTextureWithDescriptor:d];
    CHECK(replacement && replacement!=uploaded);
    CHECK([r cacheSampled:replacement key:equalKey address:a+128 bytes:16 generation:generation]);
    CHECK([r sampled:cacheKey requiredWidth:0 wasTracked:&tracked]==replacement && tracked);
    CHECK([r sampled:equalKey]==replacement);
    ((uint8_t *)equalKey.mutableBytes)[0]^=1;
    CHECK(![r sampled:equalKey requiredWidth:0 wasTracked:&tracked] && !tracked);
    CHECK([r sampled:cacheKey]==replacement);
    CHECK([r cacheSampled:uploaded key:cacheKey address:a+128 bytes:16 generation:generation]);
    CHECK([r sampled:cacheKey]==uploaded);
    CHECK([r sampled:cacheKey]==uploaded);
    [r forget:[cacheKey mutableCopy]];
    CHECK(![r sampled:cacheKey requiredWidth:0 wasTracked:&tracked] && !tracked);
    [r forget:@"first-tile"]; [r forget:@"last-tile"]; [r forget:@"whole"];
    [r forget:@"tile-gap"];
    CHECK(*(uint32_t *)(a+4)==p[1] && *(uint32_t *)(a+8)==p[1]);
    p[0]=0; p[1]=(uint32_t)a; p[2]=(uint32_t)(a>>32); p[5]=24;
    CHECK(g3DecodeDma(p,6,&dma) && !dma.fill && dma.source==a);
    uint8_t snapshot[24]; memcpy(snapshot,(const void *)a,sizeof snapshot);
    g3ApplyDma(&dma,(void *)b,snapshot);
    CHECK(!memcmp((const void *)(a+4),snapshot,sizeof snapshot));
    CHECK(!g3DecodeDma(p,5,&dma));
    p[0]=1u<<29;
    CHECK(!g3DecodeDma(p,6,&dma));
    [r forget:@"dma"]; [r forget:@"after"]; [r forget:@"private"];

    // Registered images must be invalidated by writes through another VA,
    // but not by a write immediately after their half-open physical range.
    CHECK([r track:@"image" kind:G3ImageRange address:(uintptr_t)viewA + 8192 bytes:4096]);
    CHECK([r valid:@"image"]);
    CHECK([r overlap:(uintptr_t)viewA + 8192 with:(uintptr_t)viewB + 8192 bytes:4096]);
    CHECK(![r overlap:(uintptr_t)viewA + 8192 with:(uintptr_t)viewB + 12288 bytes:4096]);
    [r wrote:(uintptr_t)viewB + 12288 bytes:1024];
    CHECK([r valid:@"image"]);
    [r wrote:(uintptr_t)viewB + 11264 bytes:1024];
    CHECK(![r valid:@"image"]);
    CHECK([r track:@"image" kind:G3ImageRange address:(uintptr_t)viewB + 8192 bytes:4096]);
    generation += 2;
    CHECK([r valid:@"image"]); // an unrelated mapping change
    CHECK(remapB(4 * MiB));
    CHECK(![r valid:@"image"]); // same VA now resolves to different physical bytes
    CHECK(remapB(0));
    [r forget:@"image"];
    CHECK(![r valid:@"image"]);

    // Issue the accepted prefix through viewB's original mapping, then
    // switch that VA before reporting to Replay. An invalidation looked
    // up through viewB's new mapping alone would miss viewA's old alias.
    CHECK([r track:@"old-write-alias" kind:G3ImageRange address:(uintptr_t)viewA+8192 bytes:16]);
    CHECK([r registerTextureTarget:(uintptr_t)viewA+65536 bytes:256 owner:nil]);
    CHECK([r registerTextureTarget:(uintptr_t)viewA+4*MiB+8192 bytes:256 owner:nil]);
    uint64_t completedAt=8192;
    uint32_t prefix[]={8192,16};
    CHECK(remapB(4 * MiB));
    [r wroteRuns:prefix count:1 physical:&completedAt];
    CHECK([r valid:@((uintptr_t)viewA+65536)]);
    CHECK([r valid:@((uintptr_t)viewA+4*MiB+8192)]);
    CHECK(![r valid:@"old-write-alias"]);
    [r forget:@"old-write-alias"];
    CHECK(remapB(0));
    puts("GPU batched writeback: ordered alias gaps and remapped accepted prefix verified");
    return YES;
}

#if TARGET_OS_OSX
static BOOL replayUploadPages(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    NSError *error = nil;
    __attribute__((objc_precise_lifetime)) G3MetalReplay *r =
        [[G3MetalReplay alloc] initWithDevice:device queue:[device newMTL4CommandQueue] error:&error];
    CHECK([r begin:&error]);
    G3Range start = [r allocate:1];
    G3Range body = [r allocate:4 * MiB - 3 * 256];
    G3Range end = [r allocate:257];
    G3Range next = [r allocate:512];
    CHECK(start.contents && body.contents && end.contents && next.contents);
    CHECK(start.length == 256 && end.length == 512 && next.length == 512);
    CHECK(body.gpuAddress == start.gpuAddress + 256 && body.contents == (uint8_t *)start.contents + 256);
    CHECK(end.gpuAddress == start.gpuAddress + 4 * MiB - 512);
    CHECK(end.contents == (uint8_t *)start.contents + 4 * MiB - 512);
    memset(start.contents, 0x15, start.length);
    memset(end.contents, 0x72, end.length);
    memset(next.contents, 0, next.length);
    CHECK(encodeCopy(r, device, pipeline, end.gpuAddress, next.gpuAddress, end.length));
    CHECK([r submit:YES error:&error]);
    CHECK(*(uint8_t *)start.contents == 0x15 && !memcmp(end.contents, next.contents, end.length));
    return YES;
}

static BOOL replayBoundWindows(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    NSError *error = nil;
    G3MetalReplay *r = [[G3MetalReplay alloc] initWithDevice:device queue:[device newMTL4CommandQueue] error:&error];
    const NSUInteger offset = 128 * 1024, bytes = 2048;
    for (unsigned i = 0; i < 2; ++i) {
        CHECK([r begin:&error]);
        G3Range a = [r guestRange:(uintptr_t)viewA + offset bytes:bytes];
        G3Range b = [r guestRange:(uintptr_t)viewB + offset bytes:bytes];
        CHECK(a.contents && a.gpuAddress && b.contents == a.contents && b.gpuAddress == a.gpuAddress);
        CHECK(remapB(4 * MiB));
        G3Range moved = [r guestRange:(uintptr_t)viewB + offset bytes:bytes];
        CHECK(remapB(0));
        G3Range back = [r guestRange:(uintptr_t)viewB + offset bytes:bytes];
        CHECK(moved.contents && moved.gpuAddress && moved.gpuAddress != a.gpuAddress);
        CHECK(back.contents == a.contents && back.gpuAddress == a.gpuAddress);
        // The second flight must register both windows again, even if the
        // physical mappings and their Metal addresses have stayed the same.
        [r.residency commit];
        CHECK(r.residency.allocationCount == 2);
        memset(viewA + offset, 0x91 + i, bytes);
        memset(viewA + 4 * MiB + offset, 0, bytes);
        CHECK(encodeCopy(r, device, pipeline, back.gpuAddress, moved.gpuAddress, bytes));
        CHECK([r submit:YES error:&error]);
        CHECK(!memcmp(viewA + offset, viewA + 4 * MiB + offset, bytes));
    }
    puts("GPU windows verified across remaps and successive flights");
    return YES;
}

@interface G3PredicateResult : NSObject {
@public
    dispatch_semaphore_t entered, done;
    BOOL ok, seal;
    NSError *error;
}
@end
@implementation G3PredicateResult
@end

// A bad implementation must not hang the test behind a closed GPU gate.
// The replay has only one producer: no other replay call runs until this
// asynchronous predicate has returned.
static BOOL checkPredicate(G3MetalReplay *r, uintptr_t address, id<MTLSharedEvent> gate,
                           BOOL expectBlocked, BOOL expectedSeal, uint64_t *word,
                           uint64_t before, uint64_t after) {
    G3PredicateResult *result=[G3PredicateResult new];
    result->entered=dispatch_semaphore_create(0);
    result->done=dispatch_semaphore_create(0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        @autoreleasepool {
            NSError *failure=nil;
            BOOL seal=NO;
            dispatch_semaphore_signal(result->entered);
            result->ok=[r waitPredicate:address needsSeal:&seal error:&failure];
            result->seal=seal;
            result->error=failure;
            dispatch_semaphore_signal(result->done);
        }
    });
    if (dispatch_semaphore_wait(result->entered,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))) {
        gate.signaledValue=1;
        fprintf(stderr,"FAIL %s: predicate worker did not start\n",__func__);
        return NO;
    }
    long pending=dispatch_semaphore_wait(result->done,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC));
    BOOL blocked=pending!=0;
    BOOL unchanged=!word || __atomic_load_n(word,__ATOMIC_ACQUIRE)==before;
    if (expectBlocked || blocked) gate.signaledValue=1;
    if (blocked) pending=dispatch_semaphore_wait(result->done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC));
    if (pending) {
        fprintf(stderr,"FAIL %s: predicate did not finish after opening the gate\n",__func__);
        return NO;
    }
    if (blocked!=expectBlocked || !result->ok || result->error ||
        result->seal!=expectedSeal || !unchanged ||
        (expectBlocked && word && __atomic_load_n(word,__ATOMIC_ACQUIRE)!=after)) {
        fprintf(stderr,"FAIL %s: blocked=%d expected=%d seal=%d expected=%d error=%s\n",
                __func__,blocked,expectBlocked,result->seal,expectedSeal,
                result->error.description.UTF8String ?: "(none)");
        return NO;
    }
    return YES;
}

static BOOL predicateOrder(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    id<MTLBuffer> src=[device newBufferWithLength:256 options:MTLResourceStorageModeShared];
    id<MTLBuffer> slots=[device newBufferWithLength:256 options:MTLResourceStorageModeShared];
    id<MTLBuffer> out=[device newBufferWithLength:256 options:MTLResourceStorageModeShared];
    CHECK(queue && gate && r && src && slots && out);
    const uintptr_t offset=0x20000;
    uintptr_t query=(uintptr_t)viewB+offset, label=(uintptr_t)viewA+offset+64;
    uint64_t *counter=(uint64_t *)(viewA+offset), *word=(uint64_t *)label;
    uint64_t *unrelated=(uint64_t *)(viewA+offset+512);
    memset(counter,0,128);
    memset(src.contents,0,256);
    memset(slots.contents,0,256);
    memset(out.contents,0,256);
    *(uint64_t *)src.contents=23;
    __atomic_store_n(unrelated,0,__ATOMIC_RELEASE);
    CHECK([r begin:&error]);
    [r.residency addAllocation:src];
    [r.residency addAllocation:slots];
    CHECK(encodeCopy(r,device,pipeline,src.gpuAddress,slots.gpuAddress,256));
    CHECK([r visibility:slots from:0 count:1 event:query]);
    CHECK([r submit:YES error:&error]);
    CHECK(__atomic_load_n(counter,__ATOMIC_ACQUIRE)==((1ull<<63)|23));

    [queue waitForEvent:gate value:1];
#define PREDICATE_CHECK(expr) do { \
    if (!(expr)) { \
        gate.signaledValue=3; \
        fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); \
        return NO; \
    } \
} while (0)
    PREDICATE_CHECK([r begin:&error]);
    G3Range data=[r allocate:256];
    PREDICATE_CHECK(data.contents && data.gpuAddress);
    memset(data.contents,0x6b,256);
    [r.residency addAllocation:out];
    PREDICATE_CHECK(encodeCopy(r,device,pipeline,data.gpuAddress,out.gpuAddress,256));
    [r onCompletion:^BOOL{ __atomic_store_n(unrelated,1,__ATOMIC_RELEASE); return YES; }];
    PREDICATE_CHECK([r submit:NO error:&error] && [r begin:&error]);
    id<MTL4CommandBuffer> active=r.commands;
    PREDICATE_CHECK(active && !__atomic_load_n(unrelated,__ATOMIC_ACQUIRE));

    // Disjoint physical ZPASS ranges in the open flight surround the old
    // query. A real alias still requires a seal, but the gap does not.
    PREDICATE_CHECK([r visibility:nil from:0 count:0 event:query-256]);
    PREDICATE_CHECK([r visibility:nil from:0 count:0 event:query+1024]);
    PREDICATE_CHECK(checkPredicate(r,(uintptr_t)counter-256,gate,NO,YES,NULL,0,0));
    // The old ZPASS is ready even though a newer unrelated submission is
    // blocked and another command buffer is open. Do not seal that buffer.
    PREDICATE_CHECK(checkPredicate(r,(uintptr_t)counter,gate,NO,NO,NULL,0,0));
    PREDICATE_CHECK(r.commands==active && !__atomic_load_n(unrelated,__ATOMIC_ACQUIRE));
    PREDICATE_CHECK(__atomic_load_n(counter,__ATOMIC_ACQUIRE)==((1ull<<63)|23));

    const uint64_t before=__atomic_load_n(word,__ATOMIC_ACQUIRE), value=0x123456789abcdef0ull;
    PREDICATE_CHECK([r afterGPU:^BOOL(uint64_t *physical){
        uint64_t cap;
        if (runtime_memory_metal_window(label,8,physical,&cap)<0) return NO;
        __atomic_store_n(word,value,__ATOMIC_RELEASE);
        return YES;
    } defer:YES reason:G3ReleaseLabel write:label bytes:8 error:&error]);
    // This write overlaps via the other VA. It is still in the active
    // buffer, so the caller must seal it before trying to wait.
    PREDICATE_CHECK(checkPredicate(r,query,gate,NO,YES,NULL,0,0));
    PREDICATE_CHECK(checkPredicate(r,(uintptr_t)viewB+offset+256,gate,NO,NO,NULL,0,0));
    PREDICATE_CHECK(r.commands==active && __atomic_load_n(word,__ATOMIC_ACQUIRE)==before);
    PREDICATE_CHECK(![r waitLabel:(uintptr_t)word error:&error]);
    PREDICATE_CHECK([r submit:NO error:&error]);
    // The adjacent word does not depend on this eight-byte write.
    PREDICATE_CHECK([r waitLabel:(uintptr_t)word-4 error:&error]);
    PREDICATE_CHECK([r waitLabel:(uintptr_t)word+8 error:&error]);
    PREDICATE_CHECK(!__atomic_load_n(unrelated,__ATOMIC_ACQUIRE));
    PREDICATE_CHECK(checkPredicate(r,(uintptr_t)viewB+offset+256,gate,NO,NO,NULL,0,0));
    PREDICATE_CHECK(checkPredicate(r,query,gate,YES,NO,word,before,value));
    PREDICATE_CHECK([r submit:YES error:&error]);
    PREDICATE_CHECK(__atomic_load_n(unrelated,__ATOMIC_ACQUIRE)==1);
    for (unsigned i=0;i<256;i++) PREDICATE_CHECK(((uint8_t *)out.contents)[i]==0x6b);
    // Wait on the high word through the other mapping. A second, blocked
    // submission must neither hide this producer nor join its wait.
    [queue waitForEvent:gate value:2];
    PREDICATE_CHECK([r begin:&error]);
    PREDICATE_CHECK([r afterGPU:^BOOL(uint64_t *physical){
        uint64_t cap;
        if (runtime_memory_metal_window(label,8,physical,&cap)<0) return NO;
        __atomic_store_n(word,~value,__ATOMIC_RELEASE);
        return YES;
    } defer:YES reason:G3ReleaseLabel write:label bytes:8 error:&error]);
    PREDICATE_CHECK([r submit:NO error:&error]);
    [queue waitForEvent:gate value:3];
    PREDICATE_CHECK([r begin:&error]);
    [r onCompletion:^BOOL{ __atomic_store_n(unrelated,2,__ATOMIC_RELEASE); return YES; }];
    PREDICATE_CHECK([r submit:NO error:&error]);
    PREDICATE_CHECK(__atomic_load_n(word,__ATOMIC_ACQUIRE)==value);
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{ gate.signaledValue=2; });
    PREDICATE_CHECK([r waitLabel:query+68 error:&error]);
    PREDICATE_CHECK(__atomic_load_n(word,__ATOMIC_ACQUIRE)==~value);
    PREDICATE_CHECK(__atomic_load_n(unrelated,__ATOMIC_ACQUIRE)==1);
    gate.signaledValue=3;
    PREDICATE_CHECK([r submit:YES error:&error] && __atomic_load_n(unrelated,__ATOMIC_ACQUIRE)==2);
#undef PREDICATE_CHECK
    puts("GPU predicate: completed ZPASS, unrelated work, active seal and aliased later label verified");
    return YES;
}

static BOOL predicateRemap(id<MTLDevice> device) {
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    dispatch_semaphore_t actionDone=dispatch_semaphore_create(0);
    BOOL remapped=NO, scheduled=NO;
    CHECK(queue && gate && r && actionDone);
    const uintptr_t offset=0x40000, dest=(uintptr_t)viewB+offset;
    uint64_t *old=(uint64_t *)(viewA+offset), *moved=(uint64_t *)(viewA+4*MiB+offset);
    const uint64_t value=0x9876543210abcdefull;
    __atomic_store_n(old,0,__ATOMIC_RELEASE);
    __atomic_store_n(moved,0,__ATOMIC_RELEASE);
    [queue waitForEvent:gate value:1];
#define REMAP_CHECK(expr) do { \
    if (!(expr)) { \
        gate.signaledValue=1; \
        if (scheduled) (void)dispatch_semaphore_wait(actionDone,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)); \
        if (remapped) (void)remapB(0); \
        fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); \
        return NO; \
    } \
} while (0)
    REMAP_CHECK([r begin:&error]);
    REMAP_CHECK([r afterGPU:^BOOL(uint64_t *physical){
        uint64_t cap;
        if (runtime_memory_metal_window(dest,8,physical,&cap)<0) return NO;
        __atomic_store_n((uint64_t *)dest,value,__ATOMIC_RELEASE);
        dispatch_semaphore_signal(actionDone);
        return YES;
    } defer:NO reason:G3ReleaseLabel write:dest bytes:8 error:&error]);
    scheduled=YES;
    // The new physical page is a definite miss until the VA is remapped.
    REMAP_CHECK(checkPredicate(r,(uintptr_t)moved,gate,NO,NO,NULL,0,0));
    REMAP_CHECK(remapB(4*MiB));
    remapped=YES;
    REMAP_CHECK(checkPredicate(r,(uintptr_t)moved,gate,YES,NO,moved,0,value));
    REMAP_CHECK([r submit:YES error:&error]);
    REMAP_CHECK(__atomic_load_n(old,__ATOMIC_ACQUIRE)==0);
    REMAP_CHECK(remapB(0));
    remapped=NO;
#undef REMAP_CHECK
    puts("GPU predicate: VA remap waits conservatively; unchanged non-overlap stays fast");
    return YES;
}

@interface G3VisibilityWatchdog : NSObject {
@public
    _Atomic unsigned fired;
}
@end
@implementation G3VisibilityWatchdog
@end

// Distinguish delayed Metal feedback from our own completion handling.
static BOOL feedbackDoubleGate(id<MTLDevice> device) {
    NSError *error=nil;
    G3Timeline *timeline=[[G3Timeline alloc] initWithDevice:device];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent], marker=[device newSharedEvent];
    id<MTLResidencySet> resident=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    id<MTLBuffer> src=[device newBufferWithLength:256 options:MTLResourceStorageModeShared];
    id<MTLBuffer> dst=[device newBufferWithLength:512 options:MTLResourceStorageModeShared];
    id<MTL4CommandAllocator> allocators[]={ [device newCommandAllocator],[device newCommandAllocator] };
    id<MTL4CommandBuffer> commands[]={ [device newCommandBuffer],[device newCommandBuffer] };
    G3VisibilityWatchdog *feedback=[G3VisibilityWatchdog new], *posts=[G3VisibilityWatchdog new];
    dispatch_semaphore_t received1=dispatch_semaphore_create(0), received2=dispatch_semaphore_create(0);
    CHECK(timeline && queue && gate && marker && resident && src && dst && allocators[0] && allocators[1] && commands[0] && commands[1]);
    memset(src.contents,0x4d,256); memset(dst.contents,0,512);
    [resident addAllocation:src]; [resident addAllocation:dst]; [resident commit];
    for (unsigned i=0;i<2;i++) {
        [commands[i] beginCommandBufferWithAllocator:allocators[i]];
        [commands[i] useResidencySet:resident];
        id<MTL4ComputeCommandEncoder> copy=[commands[i] computeCommandEncoder];
        CHECK(copy);
        [copy copyFromBuffer:src sourceOffset:0 toBuffer:dst destinationOffset:256*i size:256];
        [copy endEncoding]; [commands[i] endCommandBuffer];
    }
    CHECK([timeline registerFence:1 actions:@[^BOOL{ atomic_fetch_add(&posts->fired,1); return YES; }]]);
    CHECK([timeline registerFence:2 actions:@[]]);
    MTL4CommitOptions *one=[MTL4CommitOptions new], *two=[MTL4CommitOptions new];
    [one addFeedbackHandler:^(id<MTL4CommitFeedback> result) {
        atomic_fetch_add(&feedback->fired,1); [timeline feedback:1 error:result.error];
        dispatch_semaphore_signal(received1);
    }];
    [two addFeedbackHandler:^(id<MTL4CommitFeedback> result) {
        [timeline feedback:2 error:result.error]; dispatch_semaphore_signal(received2);
    }];
    [queue waitForEvent:gate value:1]; [queue commit:&commands[0] count:1 options:one];
    [queue signalEvent:timeline.signal value:1]; [queue signalEvent:marker value:1];
    [queue waitForEvent:gate value:2]; [queue commit:&commands[1] count:1 options:two];
    [queue signalEvent:timeline.signal value:2];
#define CONTROL_CHECK(expr) do { if (!(expr)) { gate.signaledValue=2; \
    fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); return NO; } } while (0)
    gate.signaledValue=1;
    CONTROL_CHECK([marker waitUntilSignaledValue:1 timeoutMS:2000]);
    CONTROL_CHECK(timeline.signal.signaledValue>=1 && !memcmp(src.contents,dst.contents,256));
    long delayed=dispatch_semaphore_wait(received1,dispatch_time(DISPATCH_TIME_NOW,200*NSEC_PER_MSEC));
    // Count handler entry before it touches G3Timeline, not just completion
    // of the handler: that distinguishes Metal delivery from our own locks.
    printf("Double gate control: GPU copy and event passed; feedback handler while gate 2 closed: %s\n",
           atomic_load(&feedback->fired) ? "entered" : "not entered by 200ms");
    gate.signaledValue=2;
    if (delayed) CONTROL_CHECK(!dispatch_semaphore_wait(received1,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
    CONTROL_CHECK(!dispatch_semaphore_wait(received2,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
    CONTROL_CHECK(atomic_load(&feedback->fired)==1 && atomic_load(&posts->fired)==1 && !timeline.failed &&
                  !memcmp(src.contents,(uint8_t *)dst.contents+256,256));
#undef CONTROL_CHECK
    return YES;
}

static BOOL replayDoubleGate(id<MTLDevice> device,id<MTLComputePipelineState> pipeline,BOOL append) {
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent], marker=[device newSharedEvent];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    uint64_t samples[]={3,7};
    id<MTLBuffer> source=[device newBufferWithBytes:samples length:sizeof(samples) options:MTLResourceStorageModeShared];
    id<MTLBuffer> output=[device newBufferWithLength:sizeof(samples) options:MTLResourceStorageModeShared];
    G3VisibilityWatchdog *first=[G3VisibilityWatchdog new], *second=[G3VisibilityWatchdog new];
    dispatch_semaphore_t done1=dispatch_semaphore_create(0), done2=dispatch_semaphore_create(0);
    CHECK(queue && gate && marker && r && source && output && first && second);
    uint64_t *counter=(uint64_t *)(viewA+0xa0000+(append ? 128 : 0));
    uintptr_t query=(uintptr_t)viewB+0xa0000+(append ? 128 : 0);
    memset(counter,0,128); memset(output.contents,0,output.length);
#define DOUBLE_CHECK(expr) do { if (!(expr)) { gate.signaledValue=2; \
    fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); return NO; } } while (0)
    [queue waitForEvent:gate value:1];
    DOUBLE_CHECK([r begin:&error]);
    [r.residency addAllocation:source]; [r encoded:@[source]];
    unsigned index=UINT32_MAX;
    id<MTLBuffer> slots=[r visibilityBufferFrom:&index];
    DOUBLE_CHECK(slots && index==0 && [r consumeVisibility:1]);
    DOUBLE_CHECK(encodeCopy(r,device,pipeline,source.gpuAddress,slots.gpuAddress,sizeof(samples)));
    if (!append) {
        DOUBLE_CHECK([r visibility:slots from:0 count:1 event:query]);
        [r onCompletion:^BOOL{
            if (__atomic_load_n(counter,__ATOMIC_ACQUIRE)!=((1ull<<63)|3)) return NO;
            atomic_fetch_add(&first->fired,1); dispatch_semaphore_signal(done1); return YES;
        }];
    }
    DOUBLE_CHECK([r submit:NO error:&error]);
    if (append) {
        // This submission had no initial actions; appending must arm it.
        DOUBLE_CHECK([r afterGPU:^BOOL{
            if (((const uint64_t *)slots.contents)[0]!=3) return NO;
            atomic_fetch_add(&first->fired,1); dispatch_semaphore_signal(done1); return YES;
        } defer:YES reason:G3Present error:&error]);
    }
    [queue signalEvent:marker value:1]; [queue waitForEvent:gate value:2];
    DOUBLE_CHECK([r begin:&error]);
    [r.residency addAllocation:source]; [r.residency addAllocation:output]; [r encoded:@[source,output]];
    DOUBLE_CHECK(encodeCopy(r,device,pipeline,source.gpuAddress,output.gpuAddress,sizeof(samples)));
    [r onCompletion:^BOOL{ atomic_fetch_add(&second->fired,1); dispatch_semaphore_signal(done2); return YES; }];
    DOUBLE_CHECK([r submit:NO error:&error]);
    DOUBLE_CHECK(!atomic_load(&first->fired) && !atomic_load(&second->fired));
    gate.signaledValue=1;
    DOUBLE_CHECK([marker waitUntilSignaledValue:1 timeoutMS:2000]);
    // No new submission or replay polling wakes this notification.
    DOUBLE_CHECK(!dispatch_semaphore_wait(done1,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
    DOUBLE_CHECK(atomic_load(&first->fired)==1 && !atomic_load(&second->fired) && gate.signaledValue==1);
    if (!append) DOUBLE_CHECK(__atomic_load_n(counter,__ATOMIC_ACQUIRE)==((1ull<<63)|3));
    gate.signaledValue=2;
    DOUBLE_CHECK(!dispatch_semaphore_wait(done2,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
    DOUBLE_CHECK([r submit:YES error:&error] && atomic_load(&first->fired)==1 &&
                 atomic_load(&second->fired)==1 && !memcmp(source.contents,output.contents,sizeof(samples)));
#undef DOUBLE_CHECK
    printf("Double gate replay: %s published once while later work waited\n",append ? "late-appended action" : "GPU visibility and guest notification");
    return YES;
}

static BOOL listenerFailure(id<MTLDevice> device) {
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    G3VisibilityWatchdog *count=[G3VisibilityWatchdog new];
    G3Timeline *before=[[G3Timeline alloc] initWithDevice:device];
    NSError *failure=[NSError errorWithDomain:@"gate-test" code:1 userInfo:nil];
    CHECK(queue && count && before);
    CHECK([before registerFence:1 actions:@[^BOOL{ atomic_fetch_add(&count->fired,1); return YES; }]]);
    [before notifyOnSignal:1]; [before feedback:1 error:failure];
    [queue signalEvent:before.signal value:1];
    CHECK([before.signal waitUntilSignaledValue:1 timeoutMS:2000] && before.failed && !atomic_load(&count->fired));
    G3Timeline *after=[[G3Timeline alloc] initWithDevice:device];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    CHECK(after && done && [after registerFence:1 actions:@[^BOOL{
        atomic_fetch_add(&count->fired,1); dispatch_semaphore_signal(done); return YES;
    }]]);
    [after notifyOnSignal:1]; [after notifyOnSignal:1];
    [queue signalEvent:after.signal value:1];
    CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
    [after feedback:1 error:nil];
    [after feedback:1 error:failure];
    CHECK(after.failed && atomic_load(&count->fired)==1);
    puts("Shared-event listener: duplicate arm and failure before/after signal verified");
    return YES;
}

static BOOL visibilityBytes(id<MTLBuffer> buffer, uint8_t expected) {
    if (!buffer.contents) return NO;
    const uint8_t *bytes=buffer.contents;
    for (NSUInteger i=0;i<buffer.length;i++) if (bytes[i]!=expected) return NO;
    return YES;
}

static id<MTLRenderPipelineState> makePostPipeline(id<MTLDevice> device,NSString *path) {
    NSError *error=nil;
    id<MTLLibrary> library=[device newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    MTL4LibraryFunctionDescriptor *vertex=[MTL4LibraryFunctionDescriptor new];
    MTL4LibraryFunctionDescriptor *fragment=[MTL4LibraryFunctionDescriptor new];
    vertex.library=fragment.library=library;
    vertex.name=@"timeline_post_vertex";
    fragment.name=@"timeline_post_fragment";
    MTL4RenderPipelineDescriptor *desc=[MTL4RenderPipelineDescriptor new];
    desc.vertexFunctionDescriptor=vertex;
    desc.fragmentFunctionDescriptor=fragment;
    desc.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
    desc.rasterSampleCount=1;
    desc.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA32Uint;
    id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    if (!pipeline) fprintf(stderr,"Metal 4 post pipeline: %s\n",error.description.UTF8String);
    return pipeline;
}

static void postData(G3PostData *data,uint32_t seed,uint32_t digest[2]) {
    memset(data,0,sizeof(*data));
    uint32_t a=seed+1,b=seed+23,c=seed+59,d=seed+101,e=seed+173;
    memcpy(&data->aux.viewport[0],&a,sizeof(a));
    data->color[0]=b;
    data->color[1]=c;
    data->sizes[0]=d;
    memcpy(&data->vertices[0],&e,sizeof(e));
    digest[0]=a+3*b+5*c+7*d+11*e;
    digest[1]=(13*a)^(17*b)^(19*c)^(23*d)^(29*e);
}

static BOOL postDraw(G3MetalReplay *r,id<MTLRenderPipelineState> pipeline,id<MTLTexture> output,
                     unsigned pixel,uint32_t expected[4]) {
    G3PostData vertex,fragment;
    postData(&vertex,0x100+0x100*pixel,expected);
    postData(&fragment,0x900+0x100*pixel,expected+2);
    // Screen's fragment upload precedes its separate vertex upload.
    CHECK(g3PostUpload(r,r.fragment,&fragment,YES));
    CHECK(g3PostUpload(r,r.vertex,&vertex,YES));
    memset(&vertex,0xa5,sizeof(vertex));
    memset(&fragment,0x5a,sizeof(fragment));
    [r.residency addAllocation:output];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=output;
    pass.colorAttachments[0].loadAction=MTLLoadActionLoad;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    id<MTL4RenderCommandEncoder> encoder=[r.commands renderCommandEncoderWithDescriptor:pass];
    CHECK(encoder);
    orderedRender(encoder);
    [encoder setRenderPipelineState:pipeline];
    [encoder setArgumentTable:r.vertex atStages:MTLRenderStageVertex];
    [encoder setArgumentTable:r.fragment atStages:MTLRenderStageFragment];
    [encoder setViewport:(MTLViewport){0,0,4,1,0,1}];
    [encoder setScissorRect:(MTLScissorRect){pixel,0,1,1}];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [encoder endEncoding];
    [r encoded:@[pipeline,output,r.vertex,r.fragment]];
    return YES;
}

static BOOL postArguments(id<MTLDevice> device,id<MTLRenderPipelineState> pipeline) {
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Uint
                                                                                width:4 height:1 mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> output=[device newTextureWithDescriptor:desc];
    G3VisibilityWatchdog *watch=[G3VisibilityWatchdog new], *doneCount=[G3VisibilityWatchdog new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    dispatch_source_t timer=dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER,0,0,
        dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0));
    CHECK(queue && gate && r && pipeline && output && watch && doneCount && done && timer);
    dispatch_source_set_timer(timer,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC),DISPATCH_TIME_FOREVER,0);
    dispatch_source_set_event_handler(timer,^{
        @synchronized(gate) { atomic_store(&watch->fired,1); gate.signaledValue=2; }
    });
    dispatch_resume(timer);
#define POST_CHECK(expr) do { \
    if (!(expr)) { \
        gate.signaledValue=2; \
        dispatch_source_cancel(timer); \
        fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); \
        return NO; \
    } \
} while (0)
    uint32_t pixels[4][4],expected[4][4];
    for (unsigned i=0;i<4;i++) for (unsigned j=0;j<4;j++) pixels[i][j]=0xfeedface;
    [output replaceRegion:MTLRegionMake2D(0,0,4,1) mipmapLevel:0 withBytes:pixels bytesPerRow:sizeof(pixels)];
    G3PostData empty={0};
    POST_CHECK(!g3PostUpload(r,nil,&empty,YES));
    POST_CHECK(!g3PostUpload(r,r.vertex,&empty,YES));
    id<MTL4ArgumentTable> vertex=r.vertex,fragment=r.fragment;
    POST_CHECK(vertex && fragment && vertex!=fragment);
    [queue waitForEvent:gate value:1];
    POST_CHECK([r begin:&error]);
    POST_CHECK(postDraw(r,pipeline,output,0,expected[0]) && postDraw(r,pipeline,output,1,expected[1]));
    [r onCompletion:^BOOL{ atomic_fetch_add(&doneCount->fired,1); dispatch_semaphore_signal(done); return YES; }];
    POST_CHECK([r submit:NO error:&error]);
    POST_CHECK([r begin:&error] && r.vertex==vertex && r.fragment==fragment);
    POST_CHECK(postDraw(r,pipeline,output,2,expected[2]) && postDraw(r,pipeline,output,3,expected[3]));
    [r onCompletion:^BOOL{ atomic_fetch_add(&doneCount->fired,1); dispatch_semaphore_signal(done); return YES; }];
    POST_CHECK([r submit:NO error:&error] && !r.commands);
    POST_CHECK(!atomic_load(&doneCount->fired));
    @synchronized(gate) { if (!atomic_load(&watch->fired)) gate.signaledValue=1; }
    POST_CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)));
    POST_CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)));
    POST_CHECK([r submit:YES error:&error] && atomic_load(&doneCount->fired)==2 && !atomic_load(&watch->fired));
    [output getBytes:pixels bytesPerRow:sizeof(pixels) fromRegion:MTLRegionMake2D(0,0,4,1) mipmapLevel:0];
    POST_CHECK(!memcmp(pixels,expected,sizeof(pixels)));
    dispatch_source_cancel(timer);
#undef POST_CHECK
    puts("PASS: Metal 4 post arguments: separate stages, five offsets, two gated submissions");
    return YES;
}

static BOOL visibilityPool(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    enum { Slots=8192, Bytes=Slots*sizeof(uint64_t) };
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTL4CommandQueue> otherQueue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    G3MetalReplay *other=[[G3MetalReplay alloc] initWithDevice:device queue:otherQueue error:&error];
    id<MTLBuffer> source=[device newBufferWithLength:Bytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> output=[device newBufferWithLength:Bytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> thirdOutput=[device newBufferWithLength:Bytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> otherOutput=[device newBufferWithLength:Bytes options:MTLResourceStorageModeShared];
    G3VisibilityWatchdog *watch=[G3VisibilityWatchdog new];
    dispatch_source_t timer=dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER,0,0,
        dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0));
    CHECK(queue && otherQueue && gate && r && other && source && output && thirdOutput && otherOutput && watch && timer);
    dispatch_source_set_timer(timer,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC),DISPATCH_TIME_FOREVER,0);
    dispatch_source_set_event_handler(timer,^{
        @synchronized(gate) { atomic_store(&watch->fired,1); gate.signaledValue=3; }
    });
    dispatch_resume(timer);
#define POOL_CHECK(expr) do { \
    if (!(expr)) { \
        gate.signaledValue=3; \
        dispatch_source_cancel(timer); \
        fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); \
        return NO; \
    } \
} while (0)
    memset(source.contents,0xa7,Bytes);
    memset(output.contents,0,Bytes);
    memset(thirdOutput.contents,0,Bytes);
    memset(otherOutput.contents,0,Bytes);
    uint64_t *counter=(uint64_t *)(viewA+0x60000);
    uintptr_t query=(uintptr_t)viewB+0x60000;
    memset(counter,0,128);
    unsigned first=UINT32_MAX;
    POOL_CHECK(![r visibilityBufferFrom:&first] && ![r consumeVisibility:1]);
    POOL_CHECK(![other visibilityBufferFrom:&first] && ![other consumeVisibility:1]);

    [queue waitForEvent:gate value:1];
    POOL_CHECK([r begin:&error]);
    id<MTLBuffer> initial=[r visibilityBufferFrom:&first];
    POOL_CHECK(initial && initial.contents && initial.length==Bytes && first==0);
    POOL_CHECK([r consumeVisibility:192]);
    first=UINT32_MAX;
    POOL_CHECK([r visibilityBufferFrom:&first]==initial && first==192);
    POOL_CHECK(![r consumeVisibility:Slots-192+1]);
    first=UINT32_MAX;
    POOL_CHECK([r visibilityBufferFrom:&first]==initial && first==192);
    POOL_CHECK([r consumeVisibility:Slots-192]);
    first=UINT32_MAX;
    id<MTLBuffer> overflow=[r visibilityBufferFrom:&first];
    POOL_CHECK(overflow && overflow!=initial && overflow.contents && overflow.length==Bytes && first==0);
    POOL_CHECK([r consumeVisibility:1]);

    // The first buffer is genuinely written by the GPU, but remains gated
    // while later submissions acquire their own query buffers.
    memset(initial.contents,0x6d,Bytes);
    [r.residency addAllocation:source];
    [r.residency addAllocation:initial];
    POOL_CHECK(encodeCopy(r,device,pipeline,source.gpuAddress,initial.gpuAddress,Bytes));
    POOL_CHECK([r visibility:initial from:0 count:0 event:query]);
    POOL_CHECK([r submit:NO error:&error]);
    POOL_CHECK(![r visibilityBufferFrom:&first] && ![r consumeVisibility:1]);

    // Gate 2 leaves the second submission pending even after the first
    // has completed, so only the first buffer may be recycled.
    [queue waitForEvent:gate value:2];
    POOL_CHECK([r begin:&error]);
    first=UINT32_MAX;
    id<MTLBuffer> second=[r visibilityBufferFrom:&first];
    POOL_CHECK(second && second!=initial && second!=overflow && second.length==Bytes && first==0);
    memset(second.contents,0x29,Bytes);
    POOL_CHECK([r consumeVisibility:1]);
    [r.residency addAllocation:second];
    [r.residency addAllocation:output];
    POOL_CHECK(encodeCopy(r,device,pipeline,second.gpuAddress,output.gpuAddress,Bytes));
    POOL_CHECK([r submit:NO error:&error]);

    [otherQueue waitForEvent:gate value:3];
    POOL_CHECK([other begin:&error]);
    first=UINT32_MAX;
    id<MTLBuffer> independent=[other visibilityBufferFrom:&first];
    POOL_CHECK(independent && independent!=initial && independent!=overflow && independent!=second &&
               independent.length==Bytes && first==0);
    memset(independent.contents,0xc3,Bytes);
    POOL_CHECK([other consumeVisibility:1]);
    [other.residency addAllocation:independent];
    [other.residency addAllocation:otherOutput];
    POOL_CHECK(encodeCopy(other,device,pipeline,independent.gpuAddress,otherOutput.gpuAddress,Bytes));
    POOL_CHECK([other submit:NO error:&error]);
    POOL_CHECK(![other visibilityBufferFrom:&first] && ![other consumeVisibility:1]);
    POOL_CHECK(!atomic_load(&watch->fired) && visibilityBytes(initial,0x6d) &&
               visibilityBytes(second,0x29) && visibilityBytes(independent,0xc3));
    POOL_CHECK(visibilityBytes(output,0) && visibilityBytes(otherOutput,0) &&
               !__atomic_load_n(counter,__ATOMIC_ACQUIRE));

    @synchronized(gate) { if (!atomic_load(&watch->fired)) gate.signaledValue=1; }
    POOL_CHECK(!atomic_load(&watch->fired));
    BOOL seal=YES;
    POOL_CHECK([r waitPredicate:query needsSeal:&seal error:&error] && !seal);
    POOL_CHECK(!atomic_load(&watch->fired) && __atomic_load_n(counter,__ATOMIC_ACQUIRE)==(1ull<<63));
    POOL_CHECK(visibilityBytes(initial,0xa7) && visibilityBytes(second,0x29) &&
               visibilityBytes(independent,0xc3) && visibilityBytes(output,0));

    POOL_CHECK([r begin:&error]);
    first=UINT32_MAX;
    // Recycling requires full retirement even after the predicate is ready.
    POOL_CHECK([r waitFor:1 error:&error]);
    id<MTLBuffer> recycled=[r visibilityBufferFrom:&first];
    POOL_CHECK(recycled==initial && first==0 && visibilityBytes(recycled,0));
    POOL_CHECK(visibilityBytes(second,0x29) && visibilityBytes(independent,0xc3));
    memset(recycled.contents,0x32,Bytes);
    POOL_CHECK([r consumeVisibility:1]);
    [r.residency addAllocation:recycled];
    [r.residency addAllocation:thirdOutput];
    POOL_CHECK(encodeCopy(r,device,pipeline,recycled.gpuAddress,thirdOutput.gpuAddress,Bytes));
    POOL_CHECK([r submit:NO error:&error]);
    POOL_CHECK(![r visibilityBufferFrom:&first] && ![r consumeVisibility:1]);
    gate.signaledValue=3;
    POOL_CHECK([r submit:YES error:&error] && [other submit:YES error:&error]);
    POOL_CHECK(!atomic_load(&watch->fired) && visibilityBytes(output,0x29) &&
               visibilityBytes(thirdOutput,0x32) && visibilityBytes(otherOutput,0xc3));
    dispatch_source_cancel(timer);
#undef POOL_CHECK
    puts("GPU visibility pool: slot bounds, gated reuse, zeroing and queue isolation verified");
    return YES;
}

// Exercise the same post stream used when a visibility-enabled pass is cut.
// The GPU copies known sample counts into the query buffer, so this checks
// actual GPU ordering and lifetime without relying on a particular rasterizer.
static BOOL visibilityLongPass(id<MTLDevice> device,id<MTLComputePipelineState> pipeline) {
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTLSharedEvent> gate=[device newSharedEvent], prefix=[device newSharedEvent];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    const uint64_t samples[]={3,7,11,13};
    id<MTLBuffer> source=[device newBufferWithBytes:samples length:sizeof(samples)
                                           options:MTLResourceStorageModeShared];
    G3VisibilityWatchdog *watch=[G3VisibilityWatchdog new], *notified=[G3VisibilityWatchdog new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    dispatch_source_t timer=dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER,0,0,
        dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0));
    CHECK(queue && gate && prefix && r && source && watch && notified && done && timer);
    dispatch_source_set_timer(timer,dispatch_time(DISPATCH_TIME_NOW,10*NSEC_PER_SEC),DISPATCH_TIME_FOREVER,0);
    dispatch_source_set_event_handler(timer,^{
        @synchronized(gate) { atomic_store(&watch->fired,1); gate.signaledValue=2; }
    });
    dispatch_resume(timer);
#define LONG_CHECK(expr) do { \
    if (!(expr)) { \
        gate.signaledValue=2; \
        dispatch_source_cancel(timer); \
        fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); \
        return NO; \
    } \
} while (0)
    uint64_t *counter=(uint64_t *)(viewA+0x80000);
    uintptr_t query=(uintptr_t)viewB+0x80000;
    memset(counter,0,128);
    [queue waitForEvent:gate value:1];
    LONG_CHECK([r begin:&error]);
    unsigned first=UINT32_MAX;
    id<MTLBuffer> slots=[r visibilityBufferFrom:&first];
    LONG_CHECK(slots && first==0);
    [r.residency addAllocation:source];
    [r encoded:@[source]];
    LONG_CHECK(encodeCopy(r,device,pipeline,source.gpuAddress,slots.gpuAddress,16));
    LONG_CHECK([r visibility:slots from:0 count:1 event:query]);
    LONG_CHECK([r visibility:slots from:1 count:1 event:0]);
    LONG_CHECK([r consumeVisibility:2]);
    id<MTL4CommandBuffer> before=r.commands;
    [r breakPass:G3LongPass draws:64];
    LONG_CHECK([r cutAfterEncoder] && r.commands!=before);
    [queue signalEvent:prefix value:1];
    [queue waitForEvent:gate value:2];

    first=UINT32_MAX;
    LONG_CHECK([r visibilityBufferFrom:&first]==slots && first==2);
    LONG_CHECK(encodeCopy(r,device,pipeline,source.gpuAddress+16,slots.gpuAddress+16,16));
    LONG_CHECK([r visibility:slots from:2 count:1 event:query+8]);
    LONG_CHECK([r visibility:slots from:3 count:1 event:query+16]);
    LONG_CHECK([r consumeVisibility:2]);
    [r onCompletion:^BOOL{
        atomic_fetch_add(&notified->fired,1);
        dispatch_semaphore_signal(done);
        return YES;
    }];
    LONG_CHECK([r submit:NO error:&error] && !r.commands);
    LONG_CHECK(!counter[0] && !counter[1] && !counter[2] && !atomic_load(&notified->fired));
    @synchronized(gate) { if (!atomic_load(&watch->fired)) gate.signaledValue=1; }
    uint64_t deadline=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)+3ull*NSEC_PER_SEC;
    while (prefix.signaledValue<1 && clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)<deadline) usleep(1000);
    LONG_CHECK(prefix.signaledValue==1 && !atomic_load(&watch->fired));
    LONG_CHECK(((uint64_t *)slots.contents)[0]==3 && ((uint64_t *)slots.contents)[1]==7);
    LONG_CHECK(!counter[0] && !counter[1] && !counter[2] && !atomic_load(&notified->fired));
    gate.signaledValue=2;
    // No new submission or replay polling is needed for the callback.
    LONG_CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)));
    LONG_CHECK(atomic_load(&notified->fired)==1 && !atomic_load(&watch->fired));
    LONG_CHECK(counter[0]==((1ull<<63)|3) && counter[1]==((1ull<<63)|21) &&
               counter[2]==((1ull<<63)|34));
    for (unsigned i=3;i<16;i++) LONG_CHECK(counter[i]==(1ull<<63));
    LONG_CHECK([r submit:YES error:&error]); // wait only; no active command buffer
    LONG_CHECK([r begin:&error]);
    first=UINT32_MAX;
    id<MTLBuffer> recycled=[r visibilityBufferFrom:&first];
    LONG_CHECK(recycled==slots && first==0 && visibilityBytes(recycled,0));
    LONG_CHECK([r submit:YES error:&error]);
    LONG_CHECK(atomic_load(&notified->fired)==1 && !atomic_load(&watch->fired));
    dispatch_source_cancel(timer);
#undef LONG_CHECK
    puts("GPU long-pass visibility: segmented ZPASS, no-next-submit notification and recycling verified");
    return YES;
}

// Hold a real Metal 4 command buffer, retarget the guest VA while the GPU
// is stopped, then check the completion writes to the original physical page.
// The next action models the EOP that makes that write observable.
static BOOL segmentLifetime(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    uint32_t words[]={0xc0012d00,3,2,0xc0016900,0x318,47,0xc0012d00,4,2};
    uint32_t context[1024]={[0x318]=47};
    G3Draw draw={.context=context,.following=words,.remaining=9};
    CHECK(g3EnoughDraws(&draw,2));
    words[5]=48;
    CHECK(!g3EnoughDraws(&draw,2));
    words[5]=47;
    draw.remaining=8;
    CHECK(!g3EnoughDraws(&draw,2));
    draw.remaining=9;
    words[3]=0xc0013f00;
    CHECK(!g3EnoughDraws(&draw,2));
    // Looking through a conditional block must never read its predicate
    // address. Even an inaccessible address is safe here, not at execute.
    words[3]=0xc0012000; words[4]=0xcafebe00; words[5]=0x10100;
    words[6]|=1;
    CHECK(g3EnoughDraws(&draw,2));
    words[5]=0x20100;
    CHECK(!g3EnoughDraws(&draw,2));
    words[4]=words[5]=0;
    CHECK(g3EnoughDraws(&draw,2));
    words[3]=0xc0015000; // DMA may write any attachment
    CHECK(!g3EnoughDraws(&draw,2));
    words[3]=0xc0012700; // short indexed draw
    CHECK(!g3EnoughDraws(&draw,2));
    uint32_t queryWords[]={0xc0012d00,3,2,0xc0024600,0x139,0x1000,0,0xc0012d00,4,2};
    draw.following=queryWords;
    draw.remaining=10;
    CHECK(!g3EnoughDraws(&draw,2));
    draw.samples_passed=1;
    CHECK(g3EnoughDraws(&draw,2));
    queryWords[4]=0x138;
    CHECK(!g3EnoughDraws(&draw,2));
    // Only the exact cache-boundary packet is transparent to lookahead;
    // unlike ZPASS it is valid regardless of visibility counting.
    queryWords[5]=0x7fc00;
    CHECK(g3EnoughDraws(&draw,2));
    draw.samples_passed=0;
    CHECK(g3EnoughDraws(&draw,2));
    draw.samples_passed=1;
    queryWords[6]=1;
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[6]=0x80000000u;
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[6]=0;
    queryWords[5]=0x7fc04;
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[5]=0x8007fc00u;
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[5]=0x7fc00;
    queryWords[4]=0x80000138u;
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[4]=0x138;
    queryWords[3]=0xc0014600; // wrong packet length
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[3]=0xc0034600;
    CHECK(!g3EnoughDraws(&draw,2));
    queryWords[3]=0xc0024600;
    for (unsigned left=3;left<10;left++) {
        draw.remaining=left;
        CHECK(!g3EnoughDraws(&draw,2));
    }
    draw.remaining=10;
    CHECK(g3EnoughDraws(&draw,2));
    queryWords[5]=0x1000;
    draw.samples_passed=0;
    uint32_t span[8200];
    for (unsigned k=0;k<8200;k++) span[k]=0x80000000;
    memcpy(span+8193,words,12);
    draw.following=span;
    draw.remaining=8200;
    CHECK(!g3EnoughDraws(&draw,1));
    memcpy(span+2060,words,12);
    CHECK(g3EnoughDraws(&draw,1));

    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(r && gate && [r begin:&error]);
    [queue waitForEvent:gate value:1];
    id<MTL4CommandBuffer> first=r.commands;
    G3Range a=[r allocate:256], b=[r allocate:256];
    CHECK(a.contents && b.contents);
    memset(a.contents,0x4a,256);
    CHECK(encodeCopy(r,device,pipeline,a.gpuAddress,b.gpuAddress,256));
    __block unsigned published=0;
    [r onCompletion:^BOOL{ published++; return YES; }];
    [r breakPass:G3Target draws:64];
    CHECK([r cutAfterEncoder] && r.commands!=first && !published);
    id<MTL4CommandBuffer> second=r.commands;
    G3Range c=[r allocate:256];
    CHECK(c.contents && c.gpuAddress!=a.gpuAddress && c.gpuAddress!=b.gpuAddress);
    CHECK(encodeCopy(r,device,pipeline,b.gpuAddress,c.gpuAddress,256));
    [r breakPass:G3Target draws:64];
    CHECK([r cutAfterEncoder] && r.commands==second);
    // The GPU was busy so those 64 draws still belong to the second
    // segment. One more encoder is enough once the first one completes.
    id<MTLSharedEvent> caughtUp=[device newSharedEvent];
    [queue signalEvent:caughtUp value:1];
    gate.signaledValue=1;
    CHECK([caughtUp waitUntilSignaledValue:1 timeoutMS:5000]);
    [queue waitForEvent:gate value:2];
    G3Range d=[r allocate:256];
    CHECK(d.contents && encodeCopy(r,device,pipeline,c.gpuAddress,d.gpuAddress,256));
    [r breakPass:G3Target draws:1];
    CHECK([r cutAfterEncoder] && r.commands!=second && !published);
    id<MTL4CommandBuffer> third=r.commands;
    CHECK(encodeCopy(r,device,pipeline,d.gpuAddress,c.gpuAddress,256));
    [r breakPass:G3Target draws:1];
    CHECK([r cutAfterEncoder] && r.commands==third && !published);
    CHECK([r submit:NO error:&error]);
    CHECK([r afterGPU:^BOOL{ ++published; return YES; } defer:NO reason:G3Present error:&error]);
    CHECK(!published && !r.commands);
    gate.signaledValue=2;
    CHECK([r submit:YES error:&error] && published==2);
    CHECK(!memcmp(a.contents,c.contents,256));
    CHECK([r afterGPU:^BOOL{ ++published; return YES; } defer:NO reason:G3Present error:&error]);
    CHECK(published==3 && !r.commands);
    puts("GPU segments: ordered copies, busy limit, shared arena and single final fence verified");
    return YES;
}

static BOOL zeroVertices(id<MTLDevice> device,id<MTLComputePipelineState> pipeline) {
    NSError *error=nil;
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:[device newMTL4CommandQueue] error:&error];
    CHECK(r && ![r zeroVertexRange:16].contents && [r begin:&error]);
    CHECK(![r zeroVertexRange:0].contents && ![r zeroVertexRange:33*MiB].contents);
    G3Range small=[r zeroVertexRange:256];
    CHECK(small.contents && small.gpuAddress==[r zeroVertexRange:MiB].gpuAddress);
    id<MTLBuffer> dst=[device newBufferWithLength:512 options:MTLResourceStorageModeShared];
    CHECK(dst);
    memset(dst.contents,0xab,512);
    [r.residency addAllocation:dst];
    CHECK(encodeCopy(r,device,pipeline,small.gpuAddress,dst.gpuAddress,256));
    G3Range large=[r zeroVertexRange:5*MiB];
    CHECK(large.contents && large.gpuAddress!=small.gpuAddress);
    CHECK(encodeCopy(r,device,pipeline,large.gpuAddress+large.length-256,dst.gpuAddress+256,256));
    CHECK([r submit:YES error:&error] && visibilityBytes(dst,0));
    CHECK([r begin:&error] && [r zeroVertexRange:128].gpuAddress==large.gpuAddress);
    memset(dst.contents,0xdd,512);
    [r.residency addAllocation:dst];
    CHECK(encodeCopy(r,device,pipeline,[r zeroVertexRange:512].gpuAddress,dst.gpuAddress,512));
    CHECK([r submit:YES error:&error] && visibilityBytes(dst,0));
    puts("GPU null inputs: both generations and next-flight reuse verified");
    return YES;
}

static BOOL exposurePost(id<MTLDevice> device) {
    NSError *error=nil;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    G3MetalReplay *r=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRG16Float
        width:1 height:1 mipmapped:NO];
    d.storageMode=MTLStorageModeShared;
    id<MTLTexture> src=[device newTextureWithDescriptor:d];
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(r && src && gate);
    [queue waitForEvent:gate value:1];
    uint32_t *original=(uint32_t *)(viewA+65536);
    uintptr_t dest=(uintptr_t)viewB+65536;
    for (unsigned i=0;i<9;i++) {
        uint32_t value=0x38003c00+i;
        [src replaceRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0 withBytes:&value bytesPerRow:4];
        *original=0;
        CHECK([r begin:&error]);
        CHECK([r track:@"alias" kind:G3ImageRange address:(uintptr_t)original bytes:4]);
        CHECK(![r mirrorExposure:src address:dest+1]);
        CHECK([r mirrorExposure:src address:dest]);
        CHECK(![r valid:@"alias"]);
        __block BOOL visible=NO;
        [r onCompletion:^BOOL{
            visible=__atomic_load_n(original,__ATOMIC_ACQUIRE)==value;
            return visible;
        }];
        CHECK([r submit:NO error:&error]);
        if (!i) {
            CHECK(remapB(4*MiB));
            *(uint32_t *)dest=0xc0ffee;
            CHECK(!*original);
            gate.signaledValue=1;
        }
        CHECK([r submit:YES error:&error] && visible);
        if (!i) {
            CHECK(*(uint32_t *)dest==0xc0ffee);
            CHECK(remapB(0));
        }
        CHECK(*(uint32_t *)dest==value);
    }
    puts("GPU exposure: delayed writeback, alias, remap, notification and reuse verified");
    // Query starts in one command buffer and ends in another. No later
    // submission is required to publish the result to the other alias.
    uint64_t *counters=(uint64_t *)(viewA+131072);
    uintptr_t query=(uintptr_t)viewB+131072;
    memset(counters,0,128);
    const uint64_t samples[]={3,7,11,13};
    id<MTLBuffer> slots=[device newBufferWithBytes:samples length:sizeof(samples) options:MTLResourceStorageModeShared];
    CHECK(slots && [r begin:&error]);
    [queue waitForEvent:gate value:2];
    CHECK(![r visibility:slots from:2 count:3 event:query]);
    CHECK(![r visibility:nil from:0 count:0 event:query+1]);
    CHECK([r visibility:slots from:0 count:1 event:query]);
    CHECK([r visibility:slots from:1 count:2 event:0]);
    CHECK([r submit:NO error:&error]);
    CHECK([r begin:&error] && [r visibility:slots from:3 count:1 event:query+8]);
    slots=nil;
    CHECK([r pendingVisibility:(uintptr_t)counters]);
    CHECK(![r pendingVisibility:(uintptr_t)counters+128]);
    dispatch_semaphore_t published=dispatch_semaphore_create(0);
    [r onCompletion:^BOOL{
        if (counters[1]-counters[0]!=31) return NO;
        dispatch_semaphore_signal(published);
        return YES;
    }];
    CHECK([r submit:NO error:&error] && counters[0]==0 && counters[1]==0);
    CHECK([r waitLabel:(uintptr_t)counters-4 error:&error] && !counters[0]);
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC),
                   dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{ gate.signaledValue=2; });
    CHECK([r waitLabel:(uintptr_t)counters+124 error:&error] && counters[1]==((1ull<<63)|34));
    CHECK(!dispatch_semaphore_wait(published,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)));
    CHECK([r submit:YES error:&error] && ![r pendingVisibility:query]);
    for (unsigned i=0;i<16;i++) CHECK(counters[i]==((1ull<<63)|(i==0 ? 3 : i==1 ? 34 : 0)));
    // Cross the bounded group limit and place a non-query side effect
    // between two writes to the same address. A block spanning the marker
    // would expose the final value too early.
    const uint64_t one=1, bit=1ull<<63;
    slots=[device newBufferWithBytes:&one length:8 options:MTLResourceStorageModeShared];
    CHECK(slots && [r begin:&error]);
    for (unsigned i=0;i<67;i++) CHECK([r visibility:slots from:0 count:1 event:query]);
    __block unsigned markerCalls=0;
    [r onCompletion:^BOOL{ markerCalls++; return counters[0]==(bit|101); }];
    for (unsigned i=0;i<70;i++) CHECK([r visibility:slots from:0 count:1 event:query]);
    CHECK([r submit:YES error:&error] && markerCalls==1 && counters[0]==(bit|171));
    puts("GPU visibility: split passes, bounded group crossing, delayed query alias and ordered EOP verified");
    return YES;
}
#endif

static _Atomic unsigned probesDropped;
@interface G3TestProbe : NSObject
@end
@implementation G3TestProbe
- (void)dealloc { atomic_fetch_add(&probesDropped, 1); }
@end

#if TARGET_OS_OSX
enum { LifetimeMaxPending = 11, LifetimeBytes = 256 };

@interface G3LifetimeState : NSObject {
@public
    G3Range ranges[LifetimeMaxPending];
    _Atomic unsigned completed, finished[LifetimeMaxPending];
    __weak G3TestProbe *probe;
}
@end
@implementation G3LifetimeState
@end

static BOOL lifetimeSeparate(uint64_t a, uint64_t b) {
    return a <= b ? b - a >= LifetimeBytes : a - b >= LifetimeBytes;
}

static BOOL prepareLifetime(G3LifetimeState *state, G3MetalReplay *r,
                            id<MTL4CommandQueue> queue, id<MTLSharedEvent> gate,
                            id<MTLDevice> device, id<MTLComputePipelineState> pipeline,
                            id<MTLBuffer> output, unsigned frames, unsigned firstSubmits) {
    NSError *error = nil;
    unsigned n = 0;
    for (unsigned frame = 0; frame < frames; ++frame) {
        if (frame) {
            // Gate 1 releases the first frame. All other frames remain live behind gate 2.
            if (frame == 1) [queue waitForEvent:gate value:2];
            [r advanceFrame];
        }
        unsigned submits = frame ? 1 : firstSubmits;
        for (unsigned j = 0; j < submits; ++j, ++n) {
            @autoreleasepool {
                CHECK([r begin:&error]);
                G3Range part = [r allocate:LifetimeBytes];
                CHECK(part.contents && part.gpuAddress && part.length == LifetimeBytes);
                for (unsigned i = 0; i < n; ++i) {
                    CHECK(lifetimeSeparate((uintptr_t)part.contents, (uintptr_t)state->ranges[i].contents));
                    CHECK(lifetimeSeparate(part.gpuAddress, state->ranges[i].gpuAddress));
                }
                state->ranges[n] = part;
                memset(part.contents, (int)(0x31 + n), LifetimeBytes);
                [r.residency addAllocation:output];
                CHECK(encodeCopy(r, device, pipeline, part.gpuAddress,
                                 output.gpuAddress + n * LifetimeBytes, LifetimeBytes));
                if (!n) {
                    G3TestProbe *probe = [G3TestProbe new];
                    state->probe = probe;
                    [r encoded:@[probe]];
                }
                unsigned sequence = n;
                [r onCompletion:^BOOL{
                    atomic_store(&state->finished[sequence], 1);
                    atomic_fetch_add(&state->completed, 1);
                    return YES;
                }];
                CHECK([r submit:NO error:&error]);
            }
        }
    }
    CHECK(n == firstSubmits + frames - 1);
    [r advanceFrame]; // The next begin must wait for space.
    return YES;
}

static BOOL replayLifetime(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    NSError *error = nil;
    id<MTL4CommandQueue> queue = [device newMTL4CommandQueue];
    id<MTLSharedEvent> gate = [device newSharedEvent];
    G3MetalReplay *r = [[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    // The replay ring can be smaller than the allocator pool on a Mac.
    // Fill the smaller limit without forcing retirement behind a closed gate.
    const NSUInteger capacity = g3FlightCapacity(device.recommendedMaxWorkingSetSize);
    const unsigned firstSubmits = capacity < LifetimeMaxPending ? 1 : 4;
    const unsigned frames = capacity < LifetimeMaxPending ? (unsigned)capacity : 8;
    const unsigned pending = firstSubmits + frames - 1;
    id<MTLBuffer> output = [device newBufferWithLength:(pending + 1) * LifetimeBytes
                                               options:MTLResourceStorageModeShared];
    G3LifetimeState *state = [G3LifetimeState new];
    CHECK(queue && gate && r && output && state);
    unsigned dropped = atomic_load(&probesDropped);
    memset(output.contents, 0, output.length);
    [queue waitForEvent:gate value:1];

    // Never leave the GPU or the producer blocked when an assertion fails.
#define CHECK_GATE(expr) do { \
    if (!(expr)) { \
        gate.signaledValue = 2; \
        fprintf(stderr, "FAIL %s:%d: %s\n", __func__, __LINE__, #expr); \
        return NO; \
    } \
} while (0)

    dispatch_semaphore_t prepared = dispatch_semaphore_create(0);
    __block BOOL prepareOK = NO;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        @autoreleasepool {
            prepareOK = prepareLifetime(state, r, queue, gate, device, pipeline, output, frames, firstSubmits);
            dispatch_semaphore_signal(prepared);
        }
    });
    long prepareWait = dispatch_semaphore_wait(prepared, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC));
    if (prepareWait) {
        gate.signaledValue = 2;
        // begin has a finite timeout; let the worker finish before reporting.
        (void)dispatch_semaphore_wait(prepared, dispatch_time(DISPATCH_TIME_NOW, 12 * NSEC_PER_SEC));
    }
    CHECK_GATE(!prepareWait && prepareOK);
    @autoreleasepool {
        CHECK_GATE(state->probe && atomic_load(&probesDropped) == dropped &&
                   atomic_load(&state->completed) == 0);
    }
    for (unsigned n = 0; n < pending; ++n) {
        CHECK_GATE(!atomic_load(&state->finished[n]));
        for (unsigned i = 0; i < LifetimeBytes; ++i)
            CHECK_GATE(((uint8_t *)state->ranges[n].contents)[i] == (uint8_t)(0x31 + n));
    }

    dispatch_semaphore_t entered = dispatch_semaphore_create(0);
    dispatch_semaphore_t begun = dispatch_semaphore_create(0);
    __block BOOL beginOK = NO;
    __block NSError *beginError = nil;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        @autoreleasepool {
            dispatch_semaphore_signal(entered);
            beginOK = [r begin:&beginError];
            dispatch_semaphore_signal(begun);
        }
    });
    CHECK_GATE(!dispatch_semaphore_wait(entered, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    CHECK_GATE(dispatch_semaphore_wait(begun, dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC)) != 0);
    CHECK_GATE(atomic_load(&state->completed) == 0);

    gate.signaledValue = 1;
    CHECK_GATE(!dispatch_semaphore_wait(begun, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    CHECK_GATE(beginOK && !beginError && atomic_load(&state->completed) == firstSubmits);
    CHECK_GATE(!state->probe && atomic_load(&probesDropped) == dropped + 1);
    for (unsigned n = 0; n < pending; ++n)
        CHECK_GATE(atomic_load(&state->finished[n]) == (n < firstSubmits));

    // The first frame may now be recycled. All later frames are still
    // gated, so the new range must not overlap any of their live ranges.
    G3Range next = [r allocate:LifetimeBytes];
    CHECK_GATE(next.contents && next.gpuAddress && next.length == LifetimeBytes);
    for (unsigned n = firstSubmits; n < pending; ++n) {
        CHECK_GATE(lifetimeSeparate((uintptr_t)next.contents, (uintptr_t)state->ranges[n].contents));
        CHECK_GATE(lifetimeSeparate(next.gpuAddress, state->ranges[n].gpuAddress));
        for (unsigned i = 0; i < LifetimeBytes; ++i)
            CHECK_GATE(((uint8_t *)state->ranges[n].contents)[i] == (uint8_t)(0x31 + n));
    }
    memset(next.contents, 0x44, LifetimeBytes);
    [r.residency addAllocation:output];
    CHECK_GATE(encodeCopy(r, device, pipeline, next.gpuAddress,
                          output.gpuAddress + pending * LifetimeBytes, LifetimeBytes));
    CHECK_GATE([r submit:NO error:&error]);
    CHECK_GATE(atomic_load(&state->completed) == firstSubmits);
    gate.signaledValue = 2;
    CHECK_GATE([r submit:YES error:&error]);
    CHECK_GATE(atomic_load(&state->completed) == pending);
    for (unsigned n = 0; n <= pending; ++n) {
        uint8_t expected = n == pending ? 0x44 : (uint8_t)(0x31 + n);
        for (unsigned i = 0; i < LifetimeBytes; ++i)
            CHECK_GATE(((uint8_t *)output.contents)[n * LifetimeBytes + i] == expected);
    }
#undef CHECK_GATE
    return YES;
}
#else
static BOOL replayLifetime(id<MTLDevice> device, id<MTLComputePipelineState> pipeline) {
    NSError *error = nil;
    id<MTL4CommandQueue> queue = [device newMTL4CommandQueue];
    id<MTLSharedEvent> gate = [device newSharedEvent];
    G3MetalReplay *r = [[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    id<MTLBuffer> output = [device newBufferWithLength:1024 options:MTLResourceStorageModeShared];
    CHECK(queue && gate && r && output);
    memset(output.contents, 0, output.length);
    [queue waitForEvent:gate value:1];
    __weak G3TestProbe *weakProbe = nil;
    uintptr_t firstCPU = 0;
    MTLGPUAddress firstGPU = 0;
    _Atomic unsigned completed = 0;
    _Atomic unsigned *completedPtr = &completed;
    for (unsigned i = 0; i < 3; ++i) {
        @autoreleasepool {
            CHECK([r begin:&error]);
            G3Range part = [r allocate:256];
            CHECK(part.contents && part.gpuAddress && part.length == 256);
            memset(part.contents, (int)(0x31 + i), 256);
            if (!i) { firstCPU = (uintptr_t)part.contents; firstGPU = part.gpuAddress; }
            else CHECK(firstCPU != (uintptr_t)part.contents && firstGPU != part.gpuAddress);
            [r.residency addAllocation:output];
            CHECK(encodeCopy(r, device, pipeline, part.gpuAddress, output.gpuAddress + i * 256, 256));
            if (!i) {
                G3TestProbe *probe = [G3TestProbe new];
                weakProbe = probe;
                [r encoded:@[probe]];
                [r onCompletion:^BOOL{ atomic_fetch_add(completedPtr, 1); return YES; }];
            }
            CHECK([r submit:NO error:&error]);
        }
    }
    CHECK(weakProbe && atomic_load(&probesDropped) == 0 && atomic_load(&completed) == 0);
    dispatch_semaphore_t begun = dispatch_semaphore_create(0);
    __block BOOL beginOK = NO;
    __block NSError *beginError = nil;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
        beginOK = [r begin:&beginError];
        dispatch_semaphore_signal(begun);
    });
    CHECK(dispatch_semaphore_wait(begun, dispatch_time(DISPATCH_TIME_NOW, 30 * NSEC_PER_MSEC)) != 0);
    CHECK(weakProbe && atomic_load(&completed) == 0);
    gate.signaledValue = 1;
    CHECK(!dispatch_semaphore_wait(begun, dispatch_time(DISPATCH_TIME_NOW, 5 * NSEC_PER_SEC)));
    CHECK(beginOK && !beginError && atomic_load(&completed) == 1);
    CHECK(!weakProbe && atomic_load(&probesDropped) == 1);
    G3Range reused = [r allocate:256];
    CHECK(reused.contents && reused.gpuAddress && reused.length == 256);
    memset(reused.contents, 0x44, 256);
    [r.residency addAllocation:output];
    CHECK(encodeCopy(r, device, pipeline, reused.gpuAddress, output.gpuAddress + 768, 256));
    CHECK([r submit:YES error:&error]);
    for (unsigned i = 0; i < 1024; ++i) {
        uint8_t expected = i < 768 ? (uint8_t)(0x31 + i / 256) : 0x44;
        CHECK(((uint8_t *)output.contents)[i] == expected);
    }
    return YES;
}
#endif

static BOOL timelineWritesBeforeRetirement(id<MTLDevice> device) {
    G3Timeline *t=[[G3Timeline alloc] initWithDevice:device capacity:1];
    dispatch_semaphore_t entered=dispatch_semaphore_create(0), release=dispatch_semaphore_create(0);
    __block unsigned writes=0;
    CHECK(([t registerFence:1 actions:@[^BOOL{ ++writes; return YES; },^BOOL{ ++writes; return YES; }]
                  retirement:^{
        dispatch_semaphore_signal(entered);
        dispatch_semaphore_wait(release,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC));
    }]));
    NSError *error=nil;
    CHECK(![t waitForWrites:1 timeoutMS:0 error:&error] && writes==0);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{ [t feedback:1 error:nil]; });
    CHECK(!dispatch_semaphore_wait(entered,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
    CHECK([t waitForWrites:1 timeoutMS:50 error:NULL] && writes==2);
    CHECK(!t.done && ![t wait:1 timeoutMS:0 error:NULL] && ![t registerFence:2 actions:@[]]);
    dispatch_semaphore_signal(release);
    CHECK([t wait:1 timeoutMS:2000 error:NULL] && t.done==1);
    CHECK([t registerFence:2 actions:@[^BOOL{ return NO; }]]);
    [t feedback:2 error:nil];
    CHECK(t.failed && ![t waitForWrites:2 timeoutMS:0 error:NULL] && t.done==1);
    puts("Predicate writes visible before cleanup, failure and slot reuse guarded");
    return YES;
}

static BOOL timelineSmallRing(id<MTLDevice> device) {
    CHECK(g3FlightCapacity((10ull<<30)-1)==3);
    CHECK(g3FlightCapacity(10ull<<30)==6);
    CHECK(g3FlightCapacity((12ull<<30)-1)==6);
    CHECK(g3FlightCapacity(12ull<<30)==G3PostCount);
    CHECK(![[G3Timeline alloc] initWithDevice:device capacity:0]);
    CHECK(![[G3Timeline alloc] initWithDevice:device capacity:G3PostCount+1]);
    G3Timeline *t=[[G3Timeline alloc] initWithDevice:device capacity:2];
    CHECK(t);
    __block unsigned steps=0;
    __block BOOL ordered=YES;
    for (uint64_t i=1;i<=2;++i) {
        CHECK([t registerFence:i actions:@[^BOOL{
            ordered &= (++steps)==(i-1)*2+1;
            return ordered;
        }] retirement:^{ ordered &= (++steps)==i*2; }]);
    }
    CHECK(![t registerFence:3 actions:@[]]);
    [t feedback:2 error:nil];
    CHECK(!t.done && !steps);
    [t feedback:1 error:nil];
    CHECK(t.done==2 && steps==4 && ordered);
    CHECK([t registerFence:3 actions:@[^BOOL{ ++steps; return YES; }]
                   retirement:^{ ++steps; }]);
    [t feedback:1 error:nil]; // old occupant must not retire the new one
    CHECK(t.done==2 && steps==4);
    [t feedback:3 error:nil];
    CHECK(t.done==3 && steps==6 && ordered);
    puts("Timeline small physical-budget ring: wrap, old callback and cleanup ordering verified");
    return YES;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 2 && argc != 3) return 2;
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
            fprintf(stderr, "A Metal 4 device is required\n");
            return 77;
        }
        printf("Metal 4 device: %s\n", device.name.UTF8String);
#if TARGET_OS_OSX
        if (argc==3 && !strcmp(argv[2],"post")) {
            id<MTLRenderPipelineState> post=makePostPipeline(device,@(argv[1]));
            return post && postArguments(device,post) ? 0 : 1;
        }
        if (argc==3 && !strcmp(argv[2],"double-gate")) {
            if (!makeBacking()) return 1;
            id<MTLComputePipelineState> pipeline=makePipeline(device,@(argv[1]));
            BOOL ok=pipeline && feedbackDoubleGate(device) && replayDoubleGate(device,pipeline,NO) &&
                    replayDoubleGate(device,pipeline,YES) && listenerFailure(device);
            // On a failed assertion, a just-released callback may still hold
            // a guest pointer. Let process exit release the mappings safely.
            if (ok) { munmap(viewA,ViewBytes); munmap(viewB,ViewBytes); close(backingFD); }
            if (ok) puts("PASS: Metal 4 double gate");
            return ok ? 0 : 1;
        }
#endif
        if (argc!=2) return 2;
        if (!makeBacking()) return 1;
        id<MTLComputePipelineState> pipeline = makePipeline(device, @(argv[1]));
        if (!pipeline || !timelineReordering(device) || !timelineQueueEvent(device) ||
            !timelineErrors(device) || !timelineRaces(device) || !timelineSmallRing(device) || !timelineWritesBeforeRetirement(device) ||
            !replayAliases(device, pipeline) || !replayLifetime(device, pipeline)) return 1;
#if TARGET_OS_OSX
        if (!replayUploadPages(device,pipeline) || !replayBoundWindows(device,pipeline) ||
            !exposurePost(device) || !segmentLifetime(device,pipeline) ||
            !predicateOrder(device,pipeline) || !predicateRemap(device) ||
            !visibilityPool(device,pipeline) || !visibilityLongPass(device,pipeline) ||
            !zeroVertices(device,pipeline)) return 1;
#endif
        if (atomic_load(&stopCalls)) return 1;
        munmap(viewA, ViewBytes);
        munmap(viewB, ViewBytes);
        close(backingFD);
        puts("PASS: Metal 4 timeline and replay");
        return 0;
    }
}
