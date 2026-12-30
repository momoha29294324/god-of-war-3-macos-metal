// SPDX-License-Identifier: GPL-2.0-or-later
// Synthetic Metal 4 pipelines; no game assets and no device installation.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <stdatomic.h>
#import <sys/file.h>
#import <sys/stat.h>
#import <CommonCrypto/CommonDigest.h>
#include "PsoLookahead.h"
#import <fcntl.h>
#import <unistd.h>
#import <time.h>
#import "MetalPipelines.h"
#import "MetalCacheMaintenance.h"
#include "PreparationAttempt.h"
#include "LiveRecord.h"
#include "DrawPsoLiveIndex.h"
#if G3_PLAY_ASPECT
#include "PlayQuality.h"
G3PlayQuality g3ActiveQuality;
#endif

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); return 1; } } while (0)
#define WAIT(s, sec) (dispatch_semaphore_wait((s), dispatch_time(DISPATCH_TIME_NOW, (sec) * NSEC_PER_SEC)) == 0)

@interface CountingCompiler : NSObject {
@public
    atomic_int count, computeCount, libraryCount;
    BOOL blockFirst, blockSecond, blockFirstLibrary, failFirst, fail;
#if defined(G3_TEST_STARTUP_WARMUP)
    BOOL claimComputeWithoutError;
#endif
    dispatch_semaphore_t started, releaseFirst, secondStarted, releaseSecond, libraryStarted, releaseLibrary;
    id<MTL4Compiler> realCompiler;
}
@end
@implementation CountingCompiler
- (instancetype)init {
    if ((self = [super init])) {
        atomic_init(&count, 0);
        atomic_init(&computeCount, 0);
        atomic_init(&libraryCount, 0);
        started = dispatch_semaphore_create(0);
        releaseFirst = dispatch_semaphore_create(0);
        secondStarted=dispatch_semaphore_create(0);
        releaseSecond=dispatch_semaphore_create(0);
        libraryStarted=dispatch_semaphore_create(0);
        releaseLibrary=dispatch_semaphore_create(0);
    }
    return self;
}
- (id<MTLDevice>)device { return realCompiler.device; }
- (id<MTLLibrary>)newLibraryWithDescriptor:(MTL4LibraryDescriptor *)descriptor error:(NSError **)error {
    int libraryBuild=atomic_fetch_add(&libraryCount,1)+1;
    if (blockFirstLibrary && libraryBuild==1) {
        dispatch_semaphore_signal(libraryStarted);
        dispatch_semaphore_wait(releaseLibrary,DISPATCH_TIME_FOREVER);
    }
    return [realCompiler newLibraryWithDescriptor:descriptor error:error];
}
- (id<MTLRenderPipelineState>)newRenderPipelineStateWithDescriptor:(MTL4PipelineDescriptor *)descriptor
                                               compilerTaskOptions:(MTL4CompilerTaskOptions *)options
                                                             error:(NSError **)error {
    (void)descriptor; (void)options;
    int n = atomic_fetch_add(&count, 1) + 1;
    if (blockFirst && n == 1) {
        dispatch_semaphore_signal(started);
        dispatch_semaphore_wait(releaseFirst, DISPATCH_TIME_FOREVER);
    }
    if (blockSecond && n==2) {
        dispatch_semaphore_signal(secondStarted);
        dispatch_semaphore_wait(releaseSecond,DISPATCH_TIME_FOREVER);
    }
    if (fail || (failFirst && n==1)) {
        if (error) *error = [NSError errorWithDomain:@"G3PipelineTest" code:7 userInfo:nil];
        return nil;
    }
    if (realCompiler) return [realCompiler newRenderPipelineStateWithDescriptor:descriptor
                                                            compilerTaskOptions:options error:error];
    return (id<MTLRenderPipelineState>)[NSObject new];
}
- (id<MTLComputePipelineState>)newComputePipelineStateWithDescriptor:(MTL4ComputePipelineDescriptor *)descriptor
                                               compilerTaskOptions:(MTL4CompilerTaskOptions *)options
                                                             error:(NSError **)error {
    atomic_fetch_add(&computeCount,1);
#if defined(G3_TEST_STARTUP_WARMUP)
    if (claimComputeWithoutError) {
        dispatch_semaphore_signal(secondStarted);
        dispatch_semaphore_wait(releaseSecond,DISPATCH_TIME_FOREVER);
        return nil; // Deliberately simulate Metal returning nil without NSError.
    }
#endif
    if (fail) {
        if (error) *error=[NSError errorWithDomain:@"G3PipelineTest" code:7 userInfo:nil];
        return nil;
    }
    return [realCompiler newComputePipelineStateWithDescriptor:descriptor compilerTaskOptions:options error:error];
}
@end

static int testFullDescriptorHash(void) {
    NSMutableSet<NSNumber *> *hashes=[NSMutableSet set];
    NSMutableSet<G3PsoExactKey *> *keys=[NSMutableSet set];
    NSString *common=[@"shader/attachment/" stringByPaddingToLength:2048 withString:@"A" startingAtIndex:0];
    for (unsigned i=1;i<=1024;i++) {
        NSData *data=[[NSString stringWithFormat:@"%@/stride/%u",common,i] dataUsingEncoding:NSUTF8StringEncoding];
        G3PsoExactKey *key=[[G3PsoExactKey alloc] initWithData:data];
        G3PsoExactKey *duplicate=[[G3PsoExactKey alloc] initWithData:[data mutableCopy]];
        CHECK([key isEqual:duplicate] && key.hash==duplicate.hash);
        [hashes addObject:@(key.hash)];
        [keys addObject:key];
    }
    CHECK(keys.count==1024 && hashes.count>=1020);
    return 0;
}

static void releaseIndexed(void *p) { CFRelease(p); }
static int testLiveTokenRetirement(void) {
    G3DrawPsoLiveIndex *index=[NSMutableDictionary dictionary];
    G3PsoResident cache;
    g3PsoResidentInit(&cache,sizeof(G3PipelineKey),12);
    // Repeated token reuse patterns with mixed live stages, overlapping
    // references, and independent pressure eviction/callback order.
    for (uint32_t i=1;i<=16384;i++) @autoreleasepool {
        G3PipelineKey a={.vs=7,.ps=9,.liveVS=i+1,.livePS=i};
        NSObject *state=[NSObject new];
        CHECK(g3PsoResidentPut(&cache,&a,(__bridge_retained void *)state,releaseIndexed,
                                g3DrawPsoUnindex,(__bridge void *)index));
        g3DrawPsoIndexKey(index,&a);
        if (!(i%19)) {
            G3PipelineKey b={.vs=9,.ps=7,.liveVS=i+1,.livePS=i};
            CHECK(g3PsoResidentPut(&cache,&b,(__bridge_retained void *)state,releaseIndexed,
                                   g3DrawPsoUnindex,(__bridge void *)index));
            g3DrawPsoIndexKey(index,&b);
        }
        // The older generation can disappear while a batch retains its PSO.
        NSObject *flight=state;
        if (i%16==0) {
            for (uint32_t old=i-15;old<=i;old++) g3DrawPsoRetireToken(index,&cache,old,releaseIndexed);
            CHECK(!g3PsoResidentGet(&cache,&a) && flight==state);
        }
        NSUInteger links=0;
        for (NSSet *keys in index.allValues) links+=keys.count;
        CHECK(cache.map.n<=12 && links==2*cache.map.n && index.count<=links);
    }
    CHECK(!index.count && !cache.map.n);
    g3PsoResidentDestroy(&cache,releaseIndexed);
    return 0;
}

@interface OtherDevice : NSObject
@property(nonatomic, strong) id<MTLDevice> original;
@end
@implementation OtherDevice
- (NSString *)name { return _original.name; }
- (MTLArchitecture *)architecture { return _original.architecture; }
- (uint64_t)registryID { return _original.registryID ^ UINT64_C(1); }
@end

static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> library, NSString *name) {
    MTL4LibraryFunctionDescriptor *f = [MTL4LibraryFunctionDescriptor new];
    f.library = library;
    f.name = name;
    return f;
}

static MTL4RenderPipelineDescriptor *makeDescriptor(id<MTLLibrary> library, NSUInteger stride) {
    MTL4RenderPipelineDescriptor *d = [MTL4RenderPipelineDescriptor new];
    d.vertexFunctionDescriptor = function(library, @"g3_test_vertex");
    d.fragmentFunctionDescriptor = function(library, @"g3_test_fragment");
    d.inputPrimitiveTopology = MTLPrimitiveTopologyClassTriangle;
    d.rasterSampleCount = 1;
    d.colorAttachments[0].pixelFormat = MTLPixelFormatBGRA8Unorm;
    MTLVertexDescriptor *v = [MTLVertexDescriptor new];
    v.attributes[0].format = MTLVertexFormatFloat4;
    v.attributes[0].bufferIndex = 16;
    v.layouts[16].stride = stride;
    d.vertexDescriptor = v;
    MTL4PipelineOptions *o = [MTL4PipelineOptions new];
    o.shaderReflection = MTL4ShaderReflectionBindingInfo;
    d.options = o;
    return d;
}

static G3MetalPipelines *cache(id<MTLDevice> device, id compiler, id<MTLLibrary> library,
                               NSData *bytes, NSURL *url) {
    return [[G3MetalPipelines alloc] initWithDevice:device compiler:compiler guest:library supplement:nil
                                          guestData:bytes supplementData:nil manifestURL:url];
}

@interface G3MetalPipelines (PathFixture)
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                        caches:(NSURL *)caches documents:(NSURL *)documents;
@end

// Exercise actual Metal 4 rendering and dispatch with the PSOs under test,
// compare every pixel and compute output byte across separate processes.
static int executeExpected(id<MTLDevice> device,id<MTLRenderPipelineState> render,id<MTLComputePipelineState> kernel,
                           NSURL *output,const uint8_t expected[4]) {
    enum { W=16,H=16,Row=256 };
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                           width:W height:H mipmapped:NO];
    d.storageMode=MTLStorageModePrivate; d.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> texture=[device newTextureWithDescriptor:d];
    const float points[]={-1,-1,0,1, 3,-1,0,1, -1,3,0,1};
    id<MTLBuffer> vertices=[device newBufferWithBytes:points length:sizeof(points) options:MTLResourceStorageModeShared];
    id<MTLBuffer> pixels=[device newBufferWithLength:Row*H options:MTLResourceStorageModeShared];
    id<MTLBuffer> computed=[device newBufferWithLength:W*sizeof(uint32_t) options:MTLResourceStorageModeShared];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTL4CommandBuffer> cmd=[device newCommandBuffer];
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTLResidencySet> residency=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:nil];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=17;
    id<MTL4ArgumentTable> renderTable=[device newArgumentTableWithDescriptor:layout error:nil];
    layout.maxBufferBindCount=1;
    id<MTL4ArgumentTable> computeTable=[device newArgumentTableWithDescriptor:layout error:nil];
    CHECK(texture && vertices && pixels && computed && queue && cmd && allocator && residency && renderTable && computeTable);
    [renderTable setAddress:vertices.gpuAddress atIndex:16];
    [computeTable setAddress:computed.gpuAddress atIndex:0];
    [residency addAllocations:(id<MTLAllocation>[]){texture,vertices,pixels,computed} count:4];
    [residency commit];
    memset(pixels.contents,0,pixels.length);
    memset(computed.contents,0,computed.length);

    [cmd beginCommandBufferWithAllocator:allocator]; [cmd useResidencySet:residency];
    MTL4RenderPassDescriptor *p=[MTL4RenderPassDescriptor new];
    p.colorAttachments[0].texture=texture;
    p.colorAttachments[0].loadAction=MTLLoadActionClear;
    p.colorAttachments[0].storeAction=MTLStoreActionStore;
    p.colorAttachments[0].clearColor=MTLClearColorMake(0,0,0,0);
    id<MTL4RenderCommandEncoder> e=[cmd renderCommandEncoderWithDescriptor:p];
    CHECK(e);
    [e setRenderPipelineState:render]; [e setArgumentTable:renderTable atStages:MTLRenderStageVertex];
    [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [e barrierAfterStages:MTLStageFragment beforeQueueStages:MTLStageBlit visibilityOptions:MTL4VisibilityOptionDevice];
    [e endEncoding];
    id<MTL4ComputeCommandEncoder> compute=[cmd computeCommandEncoder];
    CHECK(compute);
    [compute barrierAfterQueueStages:MTLStageFragment beforeStages:MTLStageBlit visibilityOptions:MTL4VisibilityOptionDevice];
    [compute copyFromTexture:texture sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                  sourceSize:MTLSizeMake(W,H,1) toBuffer:pixels destinationOffset:0 destinationBytesPerRow:Row
         destinationBytesPerImage:Row*H];
    [compute setComputePipelineState:kernel]; [compute setArgumentTable:computeTable];
    [compute dispatchThreads:MTLSizeMake(W,1,1) threadsPerThreadgroup:MTLSizeMake(W,1,1)];
    [compute endEncoding]; [cmd endCommandBuffer];
    MTL4CommitOptions *opt=[MTL4CommitOptions new];
    dispatch_semaphore_t finished=dispatch_semaphore_create(0);
    __block NSError *failure=nil;
    [opt addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        failure=feedback.error;
        dispatch_semaphore_signal(finished);
    }];
    id<MTL4CommandBuffer> buffers[]={cmd};
    [queue commit:buffers count:1 options:opt];
    CHECK(WAIT(finished,5) && !failure);
    NSMutableData *result=[NSMutableData data];
    for (unsigned y=0;y<H;++y) {
        const uint8_t *row=(const uint8_t *)pixels.contents+y*Row;
        for (unsigned x=0;x<W;++x) CHECK(memcmp(row+x*4,expected,4)==0);
        [result appendBytes:row length:W*4];
    }
    for (unsigned x=0;x<W;++x) CHECK(((const uint32_t *)computed.contents)[x]==x+7);
    [result appendBytes:computed.contents length:computed.length];
    CHECK([result writeToURL:output atomically:YES]);
    return 0;
}

static int execute(id<MTLDevice> device,id<MTLRenderPipelineState> render,id<MTLComputePipelineState> kernel,
                   NSURL *output) {
    const uint8_t expected[]={153,102,51,255};
    return executeExpected(device,render,kernel,output,expected);
}

@interface G3MetalPipelines (LiveVariantPathFixture)
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                        caches:(NSURL *)caches documents:(NSURL *)documents liveImageDigest:(NSData *)digest;
@end

static void fixtureWriteLE32(uint8_t *p,uint32_t n) {
    for (unsigned i=0;i<4;++i) p[i]=(uint8_t)(n>>(i*8));
}

static NSData *syntheticLiveRecord(NSString *source,unsigned variant) {
    NSData *text=[source dataUsingEncoding:NSUTF8StringEncoding];
    const uint8_t guestCode[]={0x12,0,0,0,0x34,0,0,0};
    const uint8_t fixtureBlob[]={'G','C','N','S',(uint8_t)variant};
    const size_t signedSize=G3LiveRecordHeader+sizeof fixtureBlob+text.length;
    NSMutableData *result=[NSMutableData dataWithLength:signedSize+G3LiveRecordDigest];
    uint8_t *b=result.mutableBytes;
    memcpy(b,"G3LREC01",8);
    fixtureWriteLE32(b+8,0x12345678); // same guest program, distinct specializations
    fixtureWriteLE32(b+20,sizeof guestCode);
    fixtureWriteLE32(b+24,sizeof fixtureBlob);
    fixtureWriteLE32(b+28,(uint32_t)text.length);
    CC_SHA256(guestCode,sizeof guestCode,b+32);
    memcpy(b+G3LiveRecordHeader,fixtureBlob,sizeof fixtureBlob);
    memcpy(b+G3LiveRecordHeader+sizeof fixtureBlob,text.bytes,text.length);
    CC_SHA256(b,(CC_LONG)signedSize,b+signedSize);
    G3LiveRecordView parsed;
    return g3ParseLiveRecord(result.bytes,result.length,&parsed) ? [result copy] : nil;
}

static int testIndependentLiveLibraries(NSURL *root,id<MTLDevice> device,id<MTLLibrary> guest,NSData *guestBytes) {
    const uint8_t identity[32]={0xd1,0x09};
    CountingCompiler *c=[CountingCompiler new];
    c->realCompiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
    c->blockFirstLibrary=YES;
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)c guest:guest
        supplement:nil guestData:guestBytes supplementData:nil
        caches:[root URLByAppendingPathComponent:@"Independent" isDirectory:YES] documents:nil
        liveImageDigest:[NSData dataWithBytes:identity length:sizeof identity]];
    CHECK(p);
    [p waitUntilIdle];
    NSData *a=syntheticLiveRecord(@"#include <metal_stdlib>\nusing namespace metal;\nfragment float4 g3_live(){return float4(1); }",0);
    NSData *b=syntheticLiveRecord(@"#include <metal_stdlib>\nusing namespace metal;\nfragment float4 g3_live(){return float4(0); }",1);
    CHECK(a && b);
    dispatch_queue_t q=dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0);
    dispatch_semaphore_t doneA=dispatch_semaphore_create(0), doneB=dispatch_semaphore_create(0);
    dispatch_semaphore_t joined=dispatch_semaphore_create(0);
    __block id<MTLLibrary> first=nil, other=nil, same=nil;
    dispatch_async(q,^{ first=[p liveVariantLibraryForRecord:a entryName:NULL]; dispatch_semaphore_signal(doneA); });
    CHECK(WAIT(c->libraryStarted,5));
    dispatch_async(q,^{ same=[p liveVariantLibraryForRecord:a entryName:NULL]; dispatch_semaphore_signal(joined); });
    dispatch_async(q,^{ other=[p liveVariantLibraryForRecord:b entryName:NULL]; dispatch_semaphore_signal(doneB); });
    CHECK(WAIT(doneB,5) && other && atomic_load(&c->libraryCount)==2);
    CHECK(dispatch_semaphore_wait(joined,dispatch_time(DISPATCH_TIME_NOW,50*NSEC_PER_MSEC))!=0);
    dispatch_semaphore_signal(c->releaseLibrary);
    CHECK(WAIT(doneA,5) && WAIT(joined,5));
    CHECK(first && first==same && first!=other && atomic_load(&c->libraryCount)==2);
    // Different guest specializations can emit identical MSL. Share only
    // the library. Both records must survive for independent revalidation.
    NSData *alias=syntheticLiveRecord(@"#include <metal_stdlib>\nusing namespace metal;\nfragment float4 g3_live(){return float4(1); }",2);
    NSString *entry=nil;
    CHECK([p liveVariantLibraryForRecord:alias entryName:&entry]==first);
    CHECK(entry && atomic_load(&c->libraryCount)==2);
    G3LiveLibraryCounts built=p.liveLibraryCounts;
    CHECK(!built.warm && built.demand==2 && !built.knownSource);
    [p rememberAcceptedLiveVariant:a];
    [p rememberAcceptedLiveVariant:alias];
    [p waitUntilIdle];
    CHECK(![a isEqual:alias]);
    // A different paired image can compile the same MSL under the same
    // symbol, but must not import the other image's live binding records.
    const uint8_t nextIdentity[32]={0xd1,0x0a};
    G3MetalPipelines *next=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)c guest:guest
        supplement:nil guestData:guestBytes supplementData:nil
        caches:[root URLByAppendingPathComponent:@"Independent" isDirectory:YES] documents:nil
        liveImageDigest:[NSData dataWithBytes:nextIdentity length:sizeof nextIdentity]];
    CHECK(next.acceptsLiveVariants && !next.acceptedLiveVariantRecords.count);
    NSString *relinked=nil;
    CHECK([next liveVariantLibraryForRecord:a entryName:&relinked] && [entry isEqual:relinked]);
    [next waitUntilIdle];
    return 0;
}

// The fixture starts with two source variants that have the same legacy
// entry name. Each process loads a fresh compiler and the same paired bank.
static int checkedLiveRound(NSString *phase,NSURL *root,id<MTLDevice> device,id<MTLLibrary> base,
                            NSData *baseBytes,unsigned variant) {
    BOOL predictive=[phase isEqual:@"checked-warm-prefetch"];
    BOOL warm=[phase isEqual:@"checked-warm"] || predictive;
    BOOL corrupt=[phase isEqual:@"checked-corrupt"];
    CHECK(variant<2 && (warm || corrupt || [phase isEqual:@"checked-cold"]));
    if (!variant && !warm && !corrupt) CHECK(!testIndependentLiveLibraries(root,device,base,baseBytes));
    NSString *rgba=variant ? @"0,1,0,1" : @"1,0,0,1";
    NSString *source=[NSString stringWithFormat:@"#include <metal_stdlib>\nusing namespace metal;\n"
        "fragment float4 g3_live() { return float4(%@); }\n",rgba];
    NSData *record=syntheticLiveRecord(source,variant);
    CHECK(record);
    CountingCompiler *direct=[CountingCompiler new];
    direct->realCompiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
    CHECK(direct->realCompiler);
    direct->fail=warm;
    const uint8_t imageDigest[32]={0xd1,0xe5};
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:base
        supplement:nil guestData:baseBytes supplementData:nil
        caches:[root URLByAppendingPathComponent:@"Caches" isDirectory:YES] documents:nil
        liveImageDigest:[NSData dataWithBytes:imageDigest length:sizeof imageDigest]];
    CHECK(p);
    [p waitUntilIdle];
    NSArray<NSData *> *restored=[p acceptedLiveVariantRecords];
    CHECK([restored containsObject:record]==warm);
    // An indexed descriptor needs no PSO or library until demand.
    int before=atomic_load(&direct->libraryCount);
    CHECK(!atomic_load(&direct->count) && before==0);
    NSString *name=nil;
    id<MTLLibrary> live=[p liveVariantLibraryForRecord:record entryName:&name];
    CHECK(live && name && ![name isEqual:@"g3_live"] && [live.functionNames containsObject:name]);
    MTL4RenderPipelineDescriptor *d=makeDescriptor(base,16);
    d.fragmentFunctionDescriptor=function(live,name);
    // The same human-readable key deliberately cannot disambiguate variants.
    // The actual function descriptor must keep archive identities distinct.
    id<MTLRenderPipelineState> render=[p pipelineForKey:@"checked-live/g3_live" descriptor:d error:nil];
    CHECK(render && render.reflection);
    if (!corrupt) CHECK([p liveArchiveProducedPipeline:render]==warm);
    MTL4ComputePipelineDescriptor *c=[MTL4ComputePipelineDescriptor new];
    c.computeFunctionDescriptor=function(base,@"g3_test_compute");
    id<MTLComputePipelineState> kernel=[direct->realCompiler newComputePipelineStateWithDescriptor:c
        compilerTaskOptions:nil error:nil];
    CHECK(kernel);
    const uint8_t expected[]={0,variant ? 255 : 0,variant ? 0 : 255,255};
    NSURL *out=[root URLByAppendingPathComponent:[NSString stringWithFormat:@"%@-%u.gpu",phase,variant]];
    CHECK(!executeExpected(device,render,kernel,out,expected));
    [p rememberAcceptedLiveVariant:record];
    [p waitUntilIdle];
    G3ArchiveCounts stats=p.archiveCounts;
    G3LiveLibraryCounts libraries=p.liveLibraryCounts;
    CHECK(p.compileCounts.demandLive==p.compileCounts.demand);
    if (!corrupt) CHECK(p.compileCounts.demandLive==(warm ? 0u : 1u));
    CHECK(libraries.warm==(unsigned)before);
    CHECK(libraries.warm+libraries.demand==(unsigned)atomic_load(&direct->libraryCount));
    CHECK(libraries.knownSource==(unsigned)warm);
    CHECK(!atomic_load(&direct->count));
    if (warm) {
        CHECK(stats.renderHits==1 && !stats.compiled && !stats.saved);
        CHECK(atomic_load(&direct->libraryCount)==1);
    } else if (!corrupt) CHECK(!stats.renderHits && stats.compiled==1 && stats.saved==1);
    printf("checked %s variant=%u hit=%llu compiled=%llu saved=%llu libraryBuilds=%d beforeDemand=%d entry=%s\n",
           phase.UTF8String,variant,(unsigned long long)stats.renderHits,(unsigned long long)stats.compiled,
           (unsigned long long)stats.saved,atomic_load(&direct->libraryCount),before,name.UTF8String);
    return 0;
}

#if defined(G3_TEST_STARTUP_WARMUP)
static BOOL startupPlanQueued(G3MetalPipelines *cache) {
    // Observe admission under the existing owner lock; never read a mutable
    // cache table while another fixture thread inserts into it.
    NSCondition *lock=[cache valueForKey:@"lock"];
    for (unsigned n=0;n<1000;n++) {
        [lock lock];
        BOOL queued=[[cache valueForKey:@"entries"] count]==2;
        [lock unlock];
        if (queued) return YES;
        usleep(5000);
    }
    return NO;
}
static int observedSeedStartup(G3MetalPipelines *,CountingCompiler *,NSUInteger,NSUInteger,BOOL);
static int startupOwnerHandoff(G3MetalPipelines *cache,CountingCompiler *compiler,
                               id<MTLLibrary> library,BOOL cancelled) {
    dispatch_semaphore_t observer=dispatch_semaphore_create(0), owner=dispatch_semaphore_create(0);
    __block NSUInteger last=0,total=0,failed=0;
    CHECK(WAIT(compiler->started,5) && startupPlanQueued(cache));
    if (!cancelled) {
        MTL4ComputePipelineDescriptor *c=[MTL4ComputePipelineDescriptor new];
        c.computeFunctionDescriptor=function(library,@"g3_test_compute");
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
            NSError *failure=nil;
            id result=[cache computeForKey:@"seed-compute" descriptor:c error:&failure];
            if (!result && !failure) dispatch_semaphore_signal(owner);
        });
        CHECK(WAIT(compiler->secondStarted,5)); // Exact queued token was stolen.
        dispatch_semaphore_signal(compiler->releaseFirst);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
            [cache observeStartupWarmup:^(NSUInteger done,NSUInteger all,NSUInteger errors) {
                last=done; total=all; failed=errors;
            }];
            dispatch_semaphore_signal(observer);
        });
        CHECK(dispatch_semaphore_wait(observer,dispatch_time(DISPATCH_TIME_NOW,150*NSEC_PER_MSEC))!=0);
        dispatch_semaphore_signal(compiler->releaseSecond);
        CHECK(WAIT(owner,5) && WAIT(observer,5));
        CHECK(last==2 && total==2 && failed==1);
        printf("claimed owner waited for actual terminal failure 2/2\n");
    } else {
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
            [cache observeStartupWarmup:^(NSUInteger done,NSUInteger all,NSUInteger errors) {
                last=done; total=all; failed=errors;
            }];
            dispatch_semaphore_signal(observer);
        });
        [cache cancelSpeculation];
        CHECK(WAIT(observer,1) && last==0 && failed==0);
        dispatch_semaphore_signal(compiler->releaseFirst);
        [cache waitUntilIdle];
        CHECK(atomic_load(&compiler->computeCount)==0);
        printf("startup cancellation ends observation without false completion\n");
    }
    return 0;
}
static int observedSeedStartup(G3MetalPipelines *cache,CountingCompiler *compiler,
                               NSUInteger expected,NSUInteger expectedFailed,BOOL releaseFirst) {
    dispatch_semaphore_t exited=dispatch_semaphore_create(0);
    __block BOOL valid=YES;
    __block NSUInteger previous=0,lastTotal=0,lastFailures=0;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        [cache observeStartupWarmup:^(NSUInteger done,NSUInteger total,NSUInteger failed) {
            if (done<previous || done>total || failed<lastFailures || failed>done ||
                (lastTotal && lastTotal!=total)) valid=NO;
            previous=done; lastTotal=total; lastFailures=failed;
        }];
        dispatch_semaphore_signal(exited);
    });
    if (releaseFirst) {
        CHECK(WAIT(compiler->started,5));
        // An in-flight compile is not a terminal task.
        CHECK(dispatch_semaphore_wait(exited,dispatch_time(DISPATCH_TIME_NOW,50*NSEC_PER_MSEC))!=0);
        dispatch_semaphore_signal(compiler->releaseFirst);
    }
    CHECK(WAIT(exited,5) && valid && lastTotal==expected &&
          previous==expected && lastFailures==expectedFailed);
    printf("startup done=%lu total=%lu failed=%lu\n",(unsigned long)previous,
           (unsigned long)lastTotal,(unsigned long)lastFailures);
    return 0;
}
#endif

static int seedManifestRound(NSString *phase,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    BOOL collect=[phase isEqual:@"seed-capture"], userStale=[phase isEqual:@"seed-user-stale"];
    BOOL userMalformed=[phase isEqual:@"seed-user-malformed"];
    BOOL warm=[phase isEqual:@"seed-warm"] || userStale || userMalformed;
    BOOL empty=[phase isEqual:@"seed-empty"], stale=[phase isEqual:@"seed-stale"], invalid=[phase isEqual:@"seed-stage"];
    BOOL failed=[phase isEqualToString:@"seed-startup-fail"];
    BOOL claim=[phase isEqualToString:@"seed-startup-claim"], cancel=[phase isEqualToString:@"seed-startup-cancel"];
    BOOL disabled=[phase isEqualToString:@"seed-startup-disabled"];
    CHECK(collect || warm || empty || stale || invalid || failed || claim || cancel || disabled);
    NSString *sid=[@"1" stringByPaddingToLength:64 withString:@"1" startingAtIndex:0];
    NSURL *caches=[root URLByAppendingPathComponent:@"Caches" isDirectory:YES];
    NSData *seed=nil;
    if (!collect) {
        if (empty) seed=[@"# GOW3-PSO-SEED-1\t-\n" dataUsingEncoding:NSUTF8StringEncoding];
        else {
            NSString *capture=[[NSString alloc] initWithContentsOfURL:[root URLByAppendingPathComponent:@"captured.tsv"]
                                                            encoding:NSUTF8StringEncoding error:nil];
            CHECK([capture hasPrefix:[@"# GOW3-PSO-CAPTURE-1\t" stringByAppendingString:sid]]);
            NSString *text=[capture stringByReplacingOccurrencesOfString:@"# GOW3-PSO-CAPTURE-1" withString:@"# GOW3-PSO-SEED-1"];
            if (invalid) text=[text stringByReplacingOccurrencesOfString:@"g3_test_compute" withString:@"g3_test_vertex"];
            if (userMalformed) text=[text stringByReplacingOccurrencesOfString:@"GOW3-PSO-SEED-1" withString:@"broken-seed"];
            seed=[text dataUsingEncoding:NSUTF8StringEncoding];
        }
    }
    if (stale || userStale) sid=[@"2" stringByPaddingToLength:64 withString:@"2" startingAtIndex:0];
    CountingCompiler *compiler=[CountingCompiler new];
    compiler->realCompiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
#if defined(G3_TEST_STARTUP_WARMUP)
    compiler->blockFirst=failed || claim || cancel;
    compiler->failFirst=failed;
    compiler->claimComputeWithoutError=claim;
#endif
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)compiler guest:library
        supplement:nil guestData:bytes supplementData:nil caches:caches documents:nil
        liveImageDigest:nil seedData:seed shaderID:sid prebaked:nil];
    CHECK(p);
#if defined(G3_TEST_STARTUP_WARMUP)
    if (claim || cancel) return startupOwnerHandoff(p,compiler,library,cancel);
    if (failed || !collect) CHECK(!observedSeedStartup(p,compiler,warm || failed ? 2 : invalid ? 1 : 0,failed ? 1 : 0,failed));
    if (failed) return 0;
#endif
    [p waitUntilIdle];
    if (!collect && !warm) {
        CHECK(atomic_load(&compiler->count)==(invalid ? 1 : 0) && !atomic_load(&compiler->computeCount));
        return 0;
    }
    CHECK(atomic_load(&compiler->count)==warm && atomic_load(&compiler->computeCount)==warm);
    MTL4ComputePipelineDescriptor *c=[MTL4ComputePipelineDescriptor new];
    c.computeFunctionDescriptor=function(library,@"g3_test_compute");
    id<MTLRenderPipelineState> render=[p pipelineForKey:@"seed-render" descriptor:makeDescriptor(library,16) error:nil];
    id<MTLComputePipelineState> kernel=[p computeForKey:@"seed-compute" descriptor:c error:nil];
    CHECK(render && kernel);
    CHECK(atomic_load(&compiler->count)==1 && atomic_load(&compiler->computeCount)==1);
    CHECK(!p.compileCounts.demandLive && p.compileCounts.demand==(collect ? 2u : 0u));
    CHECK(!execute(device,render,kernel,[root URLByAppendingPathComponent:[phase stringByAppendingString:@".gpu"]]));
    [p waitUntilIdle];
    return 0;
}

static int macArchiveRound(NSString *phase,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    direct->realCompiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
    CHECK(direct->realCompiler);
    BOOL binaryOnly=[phase isEqual:@"binary-only"], manifestOnly=[phase isEqual:@"manifest-only"];
    BOOL warm=[phase isEqual:@"warm"] || binaryOnly, off=[phase isEqual:@"off"], blocked=[phase isEqual:@"blocked"],
        noPrewarm=[phase isEqual:@"no-prewarm"], busy=[phase isEqual:@"busy"],
        shaderChanged=[phase isEqual:@"shader-mismatch"];
    direct->fail=warm; // cannot pass warm test using an ordinary build
    if (shaderChanged) bytes=[bytes subdataWithRange:NSMakeRange(0,bytes.length-1)];
    NSURL *caches=[root URLByAppendingPathComponent:@"Caches" isDirectory:YES];
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:library
           supplement:nil guestData:bytes supplementData:nil caches:caches documents:nil];
    [p waitUntilIdle];
    G3ArchiveCounts startup=p.archiveCounts;
    unsigned startupR=(unsigned)atomic_load(&direct->count), startupC=(unsigned)atomic_load(&direct->computeCount);
    if (off || noPrewarm || binaryOnly) CHECK(!startupR && !startupC && !startup.renderHits && !startup.computeHits);
    if (manifestOnly) CHECK(startupR==1 && startupC==1 && !startup.renderHits && !startup.computeHits);
    if ([phase isEqual:@"warm"]) CHECK(!startup.renderHits && !startup.computeHits && !startupR && !startupC && !startup.compiled);
    MTL4ComputePipelineDescriptor *d=[MTL4ComputePipelineDescriptor new];
    d.computeFunctionDescriptor=function(library,@"g3_test_compute");
    id<MTLRenderPipelineState> render=[p pipelineForKey:@"real-first" descriptor:makeDescriptor(library,16) error:nil];
    id<MTLComputePipelineState> kernel=[p computeForKey:@"real-compute" descriptor:d error:nil];
    CHECK(render && render.reflection && kernel);
    CHECK([p pipelineForKey:@"real-first" descriptor:makeDescriptor(library,16) error:nil]==render);
    CHECK([p computeForKey:@"real-compute" descriptor:d error:nil]==kernel);
    CHECK(!execute(device,render,kernel,[root URLByAppendingPathComponent:[phase stringByAppendingPathExtension:@"gpu"]]));
    [p waitUntilIdle];
    G3ArchiveCounts c=p.archiveCounts;
    unsigned directR=(unsigned)atomic_load(&direct->count),directC=(unsigned)atomic_load(&direct->computeCount);
    printf("startup %s renderHit=%llu computeHit=%llu directRender=%u directCompute=%u\n",
           phase.UTF8String,(unsigned long long)startup.renderHits,(unsigned long long)startup.computeHits,startupR,startupC);
    printf("macArchive %s renderHit=%llu computeHit=%llu captured=%llu saved=%llu directRender=%u directCompute=%u\n",
           phase.UTF8String,(unsigned long long)c.renderHits,(unsigned long long)c.computeHits,
           (unsigned long long)c.compiled,(unsigned long long)c.saved,directR,directC);
    if (warm) CHECK(c.renderHits==1 && c.computeHits==1 && !c.compiled && !c.saved && !directR && !directC);
    else if ([phase isEqual:@"corrupt"]) CHECK(c.renderHits==1 && c.computeHits==1 && c.compiled==2 && c.saved==1);
    else if (off || blocked || busy || noPrewarm || manifestOnly)
        CHECK(!c.renderHits && !c.computeHits && !c.compiled && !c.saved && directR==1 && directC==1);
    else CHECK(!c.renderHits && !c.computeHits && c.compiled==2 && c.saved==1 && !directR && !directC);
    return 0;
}

static int archiveRound(NSString *mode,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    direct->fail=YES; // no direct compiler can manufacture a passing hit
    BOOL visible=[mode hasPrefix:@"visible-"];
    if (visible) mode=[mode substringFromIndex:8];
    NSURL *documents=[root URLByAppendingPathComponent:@"Documents" isDirectory:YES];
    if (visible && ![NSFileManager.defaultManager createDirectoryAtURL:documents
                          withIntermediateDirectories:YES attributes:nil error:nil]) return 1;
    NSURL *cacheRoot=visible ? [documents URLByAppendingPathComponent:@"shader-cache" isDirectory:YES] : root;
    NSURL *manifest=[cacheRoot URLByAppendingPathComponent:@"pso_user.tsv"];
    NSURL *archive=[cacheRoot URLByAppendingPathComponent:@"pso_archive" isDirectory:YES];
    NSURL *trust=visible ? [root URLByAppendingPathComponent:@"private" isDirectory:YES] : nil;
    BOOL seed=[mode isEqual:@"seed"], append=[mode isEqual:@"append"], mismatch=[mode isEqual:@"mismatch"];
    NSData *identity=mismatch ? [bytes subdataWithRange:NSMakeRange(0,bytes.length-1)] : bytes;
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct
        guest:library supplement:nil guestData:identity supplementData:nil manifestURL:manifest
        archiveDirectory:archive trustedDirectory:trust];
    [p waitUntilIdle];
    if ([mode isEqual:@"rebuild-tampered"]) {
        CHECK(p.archiveCounts.renderHits==0 && p.archiveCounts.computeHits==0);
        CHECK(p.archiveCounts.compiled==3 && p.archiveCounts.saved==1);
        CHECK(atomic_load(&direct->count)==0 && atomic_load(&direct->computeCount)==0);
        return 0;
    }
    if ([mode isEqual:@"blocked"]) {
        CHECK(p.archiveCounts.renderHits==0 && p.archiveCounts.computeHits==0 && p.archiveCounts.compiled==0);
        CHECK(![p pipelineForKey:@"first" descriptor:makeDescriptor(library,16) error:nil]);
        CHECK(atomic_load(&direct->count)==1);
        [p waitUntilIdle];
        return 0;
    }
    if (mismatch) {
        CHECK(p.archiveCounts.renderHits==0 && p.archiveCounts.computeHits==0);
        CHECK(p.archiveCounts.compiled==0); // rejects the old description index too
        return 0;
    }
    MTL4RenderPipelineDescriptor *a=makeDescriptor(library,16), *b=makeDescriptor(library,32);
    MTL4ComputePipelineDescriptor *c=[MTL4ComputePipelineDescriptor new];
    c.computeFunctionDescriptor=function(library,@"g3_test_compute");
    NSError *error=nil;
    id<MTLRenderPipelineState> ra=[p pipelineForKey:@"first" descriptor:a error:&error];
    if (!ra) fprintf(stderr,"archive first render error: %s\n",error.localizedDescription.UTF8String);
    CHECK(ra && ra.reflection!=nil);
    id<MTLComputePipelineState> ca=[p computeForKey:@"compute" descriptor:c error:&error];
    if (!ca) fprintf(stderr,"archive compute error: %s\n",error.localizedDescription.UTF8String);
    CHECK(ca!=nil);
    if (!seed) {
        CHECK(p.archiveCounts.renderHits>=1 && p.archiveCounts.computeHits==1);
        CHECK(p.archiveCounts.compiled==0); // old PSOs came from archive, not capture
        id<MTLRenderPipelineState> rb=[p pipelineForKey:@"second" descriptor:b error:&error];
        CHECK(rb && rb.reflection!=nil && rb!=ra);
    }
    [p waitUntilIdle];
    G3ArchiveCounts counts=p.archiveCounts;
    printf("archive %s: renderHits=%llu computeHits=%llu compiled=%llu writes=%llu\n",mode.UTF8String,
           (unsigned long long)counts.renderHits,(unsigned long long)counts.computeHits,
           (unsigned long long)counts.compiled,(unsigned long long)counts.saved);
    CHECK(atomic_load(&direct->count)==0 && atomic_load(&direct->computeCount)==0);
    if (seed) CHECK(counts.renderHits==0 && counts.computeHits==0 && counts.compiled==2 && counts.saved==1);
    else if (append) CHECK(counts.renderHits==1 && counts.computeHits==1 && counts.compiled==1 && counts.saved==1);
    else CHECK([mode isEqual:@"reload"] && counts.renderHits==2 && counts.computeHits==1 && counts.compiled==0 && counts.saved==0);
    return 0;
}

@interface G3MetalPipelines (ArchivePreparationFixture)
- (void)prepareArchive:(NSArray *)pending;
- (NSArray *)encode:(MTL4RenderPipelineDescriptor *)descriptor;
- (NSArray *)encodeCompute:(MTL4ComputePipelineDescriptor *)descriptor;
- (NSData *)descriptorKey:(NSString *)key description:(NSArray *)description;
@end

static int verifyRenderKeys(G3MetalPipelines *cache, id<MTLLibrary> library) {
    MTL4RenderPipelineDescriptor *d=makeDescriptor(library,16);
    d.colorAttachments[7].pixelFormat=MTLPixelFormatRGBA16Float;
    NSMutableArray *recipe=[[cache encode:d] mutableCopy];
    CHECK(recipe && [recipe[5] count]==31);
    NSMutableArray *layouts=[recipe[5] mutableCopy];
    recipe[5]=layouts;
    for (NSNumber *rate in @[@0,@9,@10,@99,@100,@999,@1000,@9999,@10000,@65535]) {
        layouts[30]=@[@2048,@2,rate];
        NSData *expected=[NSJSONSerialization dataWithJSONObject:recipe options:0 error:nil];
        CHECK([[cache descriptorKey:@"draw" description:recipe] isEqual:expected]);
        CHECK([[cache descriptorKey:@"warm" description:recipe] isEqual:expected]);
    }
    layouts[30]=@[@2048,@2,@65536];
    CHECK(![cache descriptorKey:@"draw" description:recipe]);
    layouts[30]=@[@0,@1];
    CHECK(![cache descriptorKey:@"draw" description:recipe]);
    layouts[30]=@[@0,@1,@1];
    [layouts addObject:layouts[30]];
    CHECK(![cache descriptorKey:@"draw" description:recipe]);

    // The Metal getter can materialize an empty vertex descriptor. Exercise
    // the persisted no-descriptor form directly.
    NSMutableArray *misc=[recipe[2] mutableCopy];
    misc[11]=@0;
    recipe[2]=misc;
    recipe[4]=@[];
    recipe[5]=@[];
    NSData *expected=[NSJSONSerialization dataWithJSONObject:recipe options:0 error:nil];
    CHECK([[cache descriptorKey:@"draw" description:recipe] isEqual:expected]);
    return 0;
}

static int testNextBlend(void) {
    uint32_t c[1024]={[0x8e]=15,[0x8f]=15},sh[1024]={0};
    uint32_t packets[]={0x80000000,0xc0016900,0x8e,7,0xc0017600,0,0,0xc0042700,6,4,0,6,0};
    G3Draw d={.following=packets,.remaining=13,.context=c,.shader=sh};
    G3NextBlend b;
    CHECK(g3NextBlend(&d,&b) && b.mask==7);
    d.remaining=12;
    CHECK(!g3NextBlend(&d,&b));
    d.remaining=13;
    packets[6]=42;
    CHECK(!g3NextBlend(&d,&b));
    packets[6]=0; packets[3]=0;
    CHECK(!g3NextBlend(&d,&b));
    packets[3]=7; packets[7]|=1;
    CHECK(!g3NextBlend(&d,&b));
    packets[7]=0xc0012d00; packets[9]=2;
    CHECK(g3NextBlend(&d,&b));
    packets[2]=0x318;
    CHECK(!g3NextBlend(&d,&b));
    packets[2]=0x1e0;
    CHECK(g3NextBlend(&d,&b) && b.blend[0]==7);
    packets[4]=0xc0012000;
    CHECK(!g3NextBlend(&d,&b));
    return 0;
}

static MTL4RenderPipelineDescriptor *overflowDescriptor(id<MTLLibrary> library,unsigned i) {
    MTL4RenderPipelineDescriptor *d=makeDescriptor(library,16+(i%300)*4);
    if (i>=300) d.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA8Unorm;
    return d;
}
static int overflowRound(BOOL warm,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    direct->fail=YES;
    setenv("G3_PSO_ARCHIVE","0",1); setenv("G3_PSO_MANIFEST","0",1);
    G3MetalPipelines *encoder=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:library
        supplement:nil guestData:bytes supplementData:nil caches:root documents:nil liveImageDigest:nil];
    [encoder waitUntilIdle];
    NSURL *file=[encoder valueForKey:@"manifestURL"];
    CHECK(file && [NSFileManager.defaultManager createDirectoryAtURL:file.URLByDeletingLastPathComponent
                                         withIntermediateDirectories:YES attributes:nil error:nil]);
    NSString *sid=[@"b" stringByPaddingToLength:64 withString:@"b" startingAtIndex:0];
    NSMutableString *seed=[NSMutableString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",sid];
    NSMutableString *user=[NSMutableString stringWithFormat:@"# GOW3-PSO-1\t%@\n",[encoder valueForKey:@"identity"]];
    for (unsigned i=0;i<525;i++) @autoreleasepool {
        NSArray *recipe=[encoder encode:overflowDescriptor(library,i)];
        CHECK(recipe);
        NSData *json=[NSJSONSerialization dataWithJSONObject:@[@"fixture",recipe] options:0 error:nil];
        // The identical descriptor is present under two labels.
        if (i==491) {
            NSData *shared=[NSJSONSerialization dataWithJSONObject:@[@"other-label",recipe] options:0 error:nil];
            [seed appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:shared encoding:NSUTF8StringEncoding]];
        }
        [(i<285 ? seed : user) appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding]];
    }
    NSData *history=[user dataUsingEncoding:NSUTF8StringEncoding];
    CHECK([history writeToURL:file atomically:YES]);
    struct stat before,after;
    CHECK(!stat(file.fileSystemRepresentation,&before));
    setenv("G3_PSO_ARCHIVE","1",1); setenv("G3_PSO_MANIFEST","1",1);
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:library
        supplement:nil guestData:bytes supplementData:nil caches:root documents:nil liveImageDigest:nil
        seedData:[seed dataUsingEncoding:NSUTF8StringEncoding] shaderID:sid prebaked:nil];
    [p waitUntilIdle];
    CHECK(!stat(file.fileSystemRepresentation,&after) && before.st_ino==after.st_ino);
    CHECK([history isEqual:[NSData dataWithContentsOfURL:file]]);
    G3ArchiveCounts startup=p.archiveCounts;
    CHECK(!startup.renderHits && startup.compiled==(warm ? 0u : 525u));
    CHECK(![[p valueForKey:@"entries"] count] && p.compileCounts.prep==startup.compiled);
    for (unsigned i=0;i<525;i++) @autoreleasepool {
        CHECK([p pipelineForKey:@"different-label" descriptor:overflowDescriptor(library,i) error:nil]);
    }
    [p waitUntilIdle];
    G3ArchiveCounts stats=p.archiveCounts;
    CHECK(!atomic_load(&direct->count) && stats.compiled==startup.compiled);
    CHECK(stats.renderHits==525 && stats.probes==525);
    printf("union startup=%llu captured=%llu hits=%llu probes=%llu unchanged-history\n",
           startup.renderHits,stats.compiled,stats.renderHits,stats.probes);
    return 0;
}

static MTL4RenderPipelineDescriptor *campaignDescriptor(id<MTLLibrary> lib,unsigned i) {
    MTL4RenderPipelineDescriptor *d=makeDescriptor(lib,16+(i%400)*4);
    if (i>=400) d.colorAttachments[0].pixelFormat=MTLPixelFormatRGBA8Unorm;
    if (i>=800) d.rasterSampleCount=2;
    return d;
}

static int campaignRound(NSURL *root,id<MTLDevice> device,id<MTLLibrary> lib,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    G3MetalPipelines *encoder=cache(device,direct,lib,bytes,nil);
    NSString *sid=[@"a" stringByPaddingToLength:64 withString:@"a" startingAtIndex:0];
    NSMutableString *seed=[NSMutableString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",sid];
    [seed appendString:[@"#" stringByPaddingToLength:2<<20 withString:@"x" startingAtIndex:0]];
    [seed appendString:@"\n"];
    for (unsigned i=0;i<1050;i++) @autoreleasepool {
        if (i==768) {
            // A duplicate spanning batch boundaries must never be recaptured.
            NSArray *hit=[encoder encode:campaignDescriptor(lib,400)];
            NSData *repeat=[NSJSONSerialization dataWithJSONObject:@[@"duplicate",hit] options:0 error:nil];
            [seed appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:repeat encoding:NSUTF8StringEncoding]];
        }
        NSArray *d=[encoder encode:campaignDescriptor(lib,i)];
        CHECK(d);
        NSData *line=[NSJSONSerialization dataWithJSONObject:@[i<365 ? @"campaign" : @"sp/fixture",d] options:0 error:nil];
        [seed appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:line encoding:NSUTF8StringEncoding]];
    }
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:lib
        supplement:nil guestData:bytes supplementData:nil caches:root documents:nil liveImageDigest:nil
        seedData:[seed dataUsingEncoding:NSUTF8StringEncoding] shaderID:sid prebaked:nil];
    [p waitUntilIdle];
    CHECK(!atomic_load(&direct->count) && p.compileCounts.prep==1050 && !p.compileCounts.warm);
    CHECK([[p valueForKey:@"entries"] count]==0);
    CHECK([p pipelineForKey:@"real" descriptor:campaignDescriptor(lib,0) error:nil]);
    CHECK([p pipelineForKey:@"tail" descriptor:campaignDescriptor(lib,1049) error:nil]);
    for (unsigned i=1;i<=550;i++) @autoreleasepool {
        CHECK([p pipelineForKey:@"real" descriptor:campaignDescriptor(lib,i) error:nil]);
    }
    [p waitUntilIdle];
    CHECK(!atomic_load(&direct->count) && p.archiveCounts.renderHits==552 && !p.compileCounts.predicted);
    return 0;
}

#if G3_PLAY_ASPECT
static int sampleRound(NSURL *root,id<MTLDevice> device,id<MTLLibrary> lib,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    G3MetalPipelines *encoder=cache(device,direct,lib,bytes,nil);
    NSString *sid=[@"a" stringByPaddingToLength:64 withString:@"a" startingAtIndex:0];
    NSMutableString *seed=[NSMutableString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",sid];
    for (unsigned i=0;i<3;i++) {
        MTL4RenderPipelineDescriptor *d=makeDescriptor(lib,16+i*4);
        d.rasterSampleCount=i ? 1 : 2;
        NSData *line=[NSJSONSerialization dataWithJSONObject:@[i==2 ? @"sp/1" : @"real",[encoder encode:d]]
                                                     options:0 error:nil];
        [seed appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:line encoding:NSUTF8StringEncoding]];
    }
    for (unsigned pass=0;pass<2;pass++) @autoreleasepool {
        g3ActiveQuality.singleSample=!pass;
        G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:lib
            supplement:nil guestData:bytes supplementData:nil caches:root documents:nil liveImageDigest:nil
            seedData:[seed dataUsingEncoding:NSUTF8StringEncoding] shaderID:sid prebaked:nil];
        [p waitUntilIdle];
        CHECK(!atomic_load(&direct->count) && p.compileCounts.prep==(pass ? 0u : 3u));
        CHECK(!p.compileCounts.warm && !p.compileCounts.predicted);
    }
    return 0;
}
#endif

static int spartanRound(NSURL *root,id<MTLDevice> device,id<MTLLibrary> lib,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    G3MetalPipelines *encoder=cache(device,direct,lib,bytes,nil);
    NSString *sid=[@"a" stringByPaddingToLength:64 withString:@"a" startingAtIndex:0];
    NSMutableString *seed=[NSMutableString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",sid];
    static const MTLPixelFormat formats[]={MTLPixelFormatBGRA8Unorm,MTLPixelFormatRGBA8Unorm,
        MTLPixelFormatR8Unorm,MTLPixelFormatRG8Unorm,MTLPixelFormatR16Float,MTLPixelFormatRG16Float,
        MTLPixelFormatRGBA16Float,MTLPixelFormatR32Float,MTLPixelFormatRG32Float};
    MTL4RenderPipelineDescriptor *(^descriptor)(unsigned,unsigned)=^(unsigned group,unsigned stride) {
        MTL4RenderPipelineDescriptor *d=makeDescriptor(lib,stride);
        d.colorAttachments[0].pixelFormat=formats[group/2];
        d.rasterSampleCount=1+group%2;
        return d;
    };
    for (unsigned i=0;i<18;++i) for (unsigned j=0;j<3;++j) {
        NSArray *d=[encoder encode:descriptor(i,16+j*4)];
        CHECK(d);
        NSString *label=[NSString stringWithFormat:@"sp/%u/%u",i,j];
        NSData *line=[NSJSONSerialization dataWithJSONObject:@[label,d] options:0 error:nil];
        [seed appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:line encoding:NSUTF8StringEncoding]];
    }
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:lib
        supplement:nil guestData:bytes supplementData:nil caches:root documents:nil liveImageDigest:nil
        seedData:[seed dataUsingEncoding:NSUTF8StringEncoding] shaderID:sid prebaked:nil];
    [p waitUntilIdle];
    CHECK(p.compileCounts.prep==54 && !atomic_load(&direct->count));
    for (unsigned i=0;i<18;++i) {
        CHECK([p pipelineForKey:@"real" descriptor:descriptor(i,16) error:nil]);
        [p waitUntilIdle];
        CHECK(p.archiveCounts.renderHits==i+1 && !p.compileCounts.predicted);
    }
    for (unsigned i=0;i<18;++i) {
        [p prewarmKey:@"resident" descriptor:descriptor(i,16)];
        [p prewarmKey:@"lookahead" descriptor:descriptor(i,20)];
        [p prewarmKey:@"duplicate" descriptor:descriptor(i,20)];
        [p waitUntilIdle];
    }
    CHECK(p.compileCounts.predicted==8 && p.archiveCounts.renderHits==26);
    CHECK([p pipelineForKey:@"admitted" descriptor:descriptor(0,20) error:nil]);
    CHECK(p.archiveCounts.renderHits==26);
    CHECK([p pipelineForKey:@"beyond-budget" descriptor:descriptor(17,20) error:nil]);
    [p waitUntilIdle];
    G3PsoCompileCounts built=p.compileCounts;
    CHECK(p.archiveCounts.renderHits==27 && !built.warm && !built.demand && !built.unkeyed);
    return 0;
}

static int embeddedRound(NSString *mode,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    BOOL damaged=[mode isEqual:@"embedded-damaged"],warm=[mode isEqual:@"embedded-warm"];
    BOOL bundled=[mode isEqual:@"embedded-seed"];
    NSString *sid=[@"a" stringByPaddingToLength:64 withString:@"a" startingAtIndex:0];
    NSData *seed=bundled ? [NSData dataWithContentsOfURL:[root URLByAppendingPathComponent:@"seed.tsv"]] : nil;
    CHECK(!bundled || seed.length);
    CHECK([NSFileManager.defaultManager createDirectoryAtURL:root withIntermediateDirectories:YES attributes:nil error:nil]);
    NSURL *payload=[root URLByAppendingPathComponent:@"payload"];
    NSData *fragment=[NSData dataWithContentsOfURL:[root URLByAppendingPathComponent:@"fragment.metallib"]];
    CHECK(fragment.length);
    NSMutableData *packed=[bytes mutableCopy];
    [packed appendData:fragment];
    if (damaged) [packed resetBytesInRange:NSMakeRange(0,packed.length)];
    CHECK([packed writeToURL:payload atomically:YES]);
    G3PsoLibraries *bank=[[G3PsoLibraries alloc] initWithFile:[NSFileHandle fileHandleForReadingFromURL:payload error:nil]];
    uint8_t digest[32];
    [bank addHash:CC_SHA256(bytes.bytes,(CC_LONG)bytes.length,digest) offset:0 size:(uint32_t)bytes.length stage:2];
    [bank addHash:CC_SHA256(fragment.bytes,(CC_LONG)fragment.length,digest) offset:bytes.length size:(uint32_t)fragment.length stage:0];
    CountingCompiler *direct=[CountingCompiler new];
    direct->fail=YES;
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:library
        supplement:nil guestData:bytes supplementData:nil
        caches:bundled ? [root URLByAppendingPathComponent:@"seed-cache"] : root documents:nil liveImageDigest:nil
        seedData:seed shaderID:sid prebaked:bank];
    [p waitUntilIdle];
    G3ArchiveCounts startup=p.archiveCounts;
    CHECK(!startup.computeHits && !startup.renderHits && startup.compiled==(bundled ? 2u : 0u));
    if (damaged) return 0;
    id<MTLLibrary> ps=[device newLibraryWithData:dispatch_data_create(fragment.bytes,fragment.length,nil,
                                          DISPATCH_DATA_DESTRUCTOR_DEFAULT) error:nil];
    CHECK(ps && [p registerPrebakedLibrary:ps bytes:fragment.bytes length:fragment.length]);
    CHECK([p registerPrebakedLibrary:library bytes:bytes.bytes length:bytes.length]);
    MTL4ComputePipelineDescriptor *c=[MTL4ComputePipelineDescriptor new];
    c.computeFunctionDescriptor=function(library,@"g3_live");
    MTL4PipelineOptions *o=[MTL4PipelineOptions new];
    o.shaderReflection=MTL4ShaderReflectionBindingInfo|MTL4ShaderReflectionBufferTypeInfo;
    c.options=o;
    MTL4RenderPipelineDescriptor *r=makeDescriptor(library,16);
    r.fragmentFunctionDescriptor=function(ps,@"g3_live");
    r.options=o;
    id<MTLComputePipelineState> kernel=[p computeForKey:mode descriptor:c error:nil];
    id<MTLRenderPipelineState> render=[p pipelineForKey:mode descriptor:r error:nil];
    CHECK(kernel.reflection && render.reflection);
    CHECK(!execute(device,render,kernel,[root URLByAppendingPathComponent:[mode stringByAppendingPathExtension:@"gpu"]]));
    [p waitUntilIdle];
    CHECK(!atomic_load(&direct->count) && !atomic_load(&direct->computeCount));
    CHECK(p.archiveCounts.compiled==(warm ? 0u : 2u));
    return 0;
}

// Exceed the old 12 x 24 ceiling with distinct real Metal descriptors,
// then add short gameplay batches that used to evict the start of the list.
static int largeArchiveRound(NSString *mode,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    enum { SeedRows=300, ShortBatches=96 };
    CountingCompiler *direct=[CountingCompiler new];
    direct->fail=YES;
    G3MetalPipelines *encoder=cache(device,direct,library,bytes,nil);
    NSString *sid=[@"a" stringByPaddingToLength:64 withString:@"a" startingAtIndex:0];
    NSMutableString *seed=[NSMutableString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",sid];
    for (unsigned i=0;i<SeedRows;++i) @autoreleasepool {
        NSArray *recipe=[encoder encode:makeDescriptor(library,16+i*4)];
        CHECK(recipe);
        NSData *json=[NSJSONSerialization dataWithJSONObject:@[@"large",recipe] options:0 error:nil];
        [seed appendFormat:@"R\t%@\n",[[NSString alloc] initWithData:json encoding:NSUTF8StringEncoding]];
    }
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct
        guest:library supplement:nil guestData:bytes supplementData:nil caches:root documents:nil
        liveImageDigest:nil seedData:[seed dataUsingEncoding:NSUTF8StringEncoding] shaderID:sid prebaked:nil];
    [p waitUntilIdle];
    for (unsigned i=0;i<SeedRows+ShortBatches;++i) @autoreleasepool {
        NSError *error=nil;
        id<MTLRenderPipelineState> pipe=[p pipelineForKey:@"large" descriptor:makeDescriptor(library,16+i*4) error:&error];
        if (!pipe.reflection)
            fprintf(stderr,"large row=%u captures=%llu writes=%llu direct=%d error=%s\n",i,p.archiveCounts.compiled,
                    p.archiveCounts.saved,atomic_load(&direct->count),error.description.UTF8String ?: "none");
        CHECK(pipe.reflection);
        if (i>=SeedRows) [p waitUntilIdle];
    }
    G3ArchiveCounts stats=p.archiveCounts;
    printf("large archive hits=%llu misses=%llu captured=%llu writes=%llu direct=%d\n",
           stats.renderHits,stats.renderMisses,stats.compiled,stats.saved,atomic_load(&direct->count));
    CHECK(!atomic_load(&direct->count));
    if ([mode isEqual:@"large-cold"]) {
        CHECK(stats.renderHits==SeedRows && stats.compiled==SeedRows+ShortBatches && stats.saved>ShortBatches);
    } else {
        BOOL recover=[mode isEqual:@"large-recover"];
        BOOL repair=[mode isEqual:@"large-repair"];
        CHECK(stats.renderHits==(SeedRows+ShortBatches)*(recover ? 2u : 1u));
        CHECK(!stats.renderMisses && stats.compiled==(repair ? SeedRows-G3ArchiveBatchEntries : 0u));
        CHECK(stats.saved==(repair ? 1u : 0u));
        if (recover) CHECK(stats.probes>stats.renderHits);
        else CHECK(stats.probes==stats.renderHits);
    }
    return 0;
}

#if defined(G3_TEST_STARTUP_WARMUP)
@interface G3MetalArchive (WriterFixture)
- (void)write:(G3ArchiveEpoch *)epoch;
@end
@interface G3MetalPipelines (ProgressFixture)
- (void)advanceStartupDone:(NSUInteger)done failed:(NSUInteger)failed;
@end
@interface PausedArchiveWriter : G3MetalArchive
@property(nonatomic,strong) dispatch_semaphore_t entered, resume;
@end
@implementation PausedArchiveWriter
- (void)write:(G3ArchiveEpoch *)epoch {
    if (self.entered) {
        dispatch_semaphore_signal(self.entered);
        if (!WAIT(self.resume,5)) abort();
        self.entered=nil;
    }
    [super write:epoch];
}
@end

static int testPausedWriter(NSURL *root,id<MTLDevice> device,id<MTLLibrary> library) {
    NSString *identity=[@"b" stringByPaddingToLength:64 withString:@"b" startingAtIndex:0];
    PausedArchiveWriter *store=[[PausedArchiveWriter alloc] initWithDevice:device root:root identity:identity];
    store.entered=dispatch_semaphore_create(0);
    store.resume=dispatch_semaphore_create(0);
    [store waitUntilLoaded];
    G3ArchiveEpoch *previous=nil;
    for (unsigned i=0;i<3;++i) {
        G3ArchiveEpoch *epoch=[store beginCapture];
        CHECK(epoch && epoch!=previous);
        previous=epoch;
        MTL4RenderPipelineDescriptor *d=makeDescriptor(library,16+4*i);
        CHECK([epoch.compiler newRenderPipelineStateWithDescriptor:d compilerTaskOptions:nil error:nil]);
        [store finishCapture:epoch success:YES];
        [store flush];
        if (!i) CHECK(WAIT(store.entered,2));
        [store waitUntilLoaded]; // Rotation barrier, independent of the writer.
    }
    // Two sealed batches are pending. The last partial batch has to be
    // retried when the writer is released, without another flush request.
    CHECK(store.counts.saved==0);
    dispatch_semaphore_signal(store.resume);
    for (unsigned i=0;i<500 && store.counts.saved<3;++i) usleep(10000);
    CHECK(store.counts.saved==3);
    for (unsigned i=0;i<3;++i) CHECK([store render:makeDescriptor(library,16+4*i)]);
    [store waitUntilIdle];

    // The player must see individual results before a whole batch is saved.
    NSMutableDictionary *batch=[NSMutableDictionary dictionary];
    for (unsigned i=0;i<16;i++) batch[[@(i) stringValue]]=makeDescriptor(library,32+4*i);
    store.entered=dispatch_semaphore_create(0);
    store.resume=dispatch_semaphore_create(0);
    dispatch_semaphore_t complete=dispatch_semaphore_create(0);
    __block atomic_uint progress,failed;
    atomic_init(&progress,0); atomic_init(&failed,0);
    __block NSUInteger built=0;
    __block BOOL published=NO;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        published=[store prepareBatch:batch admit:^BOOL { return YES; } progress:^(BOOL ready) {
            atomic_fetch_add(&progress,1);
            if (!ready) atomic_fetch_add(&failed,1);
        } built:&built];
        dispatch_semaphore_signal(complete);
    });
    CHECK(WAIT(store.entered,5) && atomic_load(&progress)==16 && !atomic_load(&failed));
    CHECK(dispatch_semaphore_wait(complete,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC))!=0);
    dispatch_semaphore_signal(store.resume);
    CHECK(WAIT(complete,5) && published && built==16);
    for (NSString *key in batch) CHECK([store containsKey:key]);
    puts("per-pipeline progress precedes verified batch publication");
    return 0;
}

static int testStartupProgress(NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:compiler guest:library
        supplement:nil guestData:bytes supplementData:nil manifestURL:nil
        archiveDirectory:[root URLByAppendingPathComponent:@"archive"]];
    [p waitUntilIdle];
    // An isolated plan lets us drive sub-batch timing without GPU-speed assumptions.
    [p setValue:@YES forKey:@"prewarmManifest"];
    [p setValue:[root URLByAppendingPathComponent:@"fixture.tsv"] forKey:@"manifestURL"];
    [p setValue:@YES forKey:@"startupPlanned"];
    [p setValue:@12 forKey:@"startupTotal"];
    NSCondition *condition=[p valueForKey:@"startup"];
    dispatch_semaphore_t first=dispatch_semaphore_create(0),partial=dispatch_semaphore_create(0);
    dispatch_semaphore_t all=dispatch_semaphore_create(0),exited=dispatch_semaphore_create(0);
    __block NSUInteger updates=0,last=0,lastFailed=0;
    __block BOOL valid=YES;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        [p observeStartupWarmup:^(NSUInteger done,NSUInteger total,NSUInteger failed) {
            if (done<last || done>total || total!=12 || failed<lastFailed || failed>done) valid=NO;
            updates++; last=done; lastFailed=failed;
            if (!done) dispatch_semaphore_signal(first);
            else if (done<total) dispatch_semaphore_signal(partial);
            else dispatch_semaphore_signal(all);
        }];
        dispatch_semaphore_signal(exited);
    });
    CHECK(WAIT(first,2));
    for (unsigned i=0;i<12;i++) { [p advanceStartupDone:1 failed:i==5]; usleep(10000); }
    CHECK(WAIT(partial,2) && WAIT(all,2));
    // 12/12 compiles is not permission to enter the game before disk publication.
    CHECK(dispatch_semaphore_wait(exited,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC))!=0);
    [condition lock];
    [p setValue:@YES forKey:@"startupFinished"];
    [condition broadcast];
    [condition unlock];
    CHECK(WAIT(exited,2) && valid && last==12 && lastFailed==1 && updates>=3 && updates<=6);
    puts("startup progress refreshes within a batch, coalesces at 50 ms and waits for publication");
    return 0;
}

static dispatch_semaphore_t archiveStalled,archiveRelease;
@interface StalledArchivePipelines : G3MetalPipelines
@end
@implementation StalledArchivePipelines
- (void)prepareArchive:(NSArray *)rows {
    dispatch_semaphore_signal(archiveStalled);
    dispatch_semaphore_wait(archiveRelease,DISPATCH_TIME_FOREVER);
    [super prepareArchive:rows];
}
@end
static int splitArchiveWriterRace(NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes,BOOL cancel) {
    NSURL *manifest=[root URLByAppendingPathComponent:@"pso_user.tsv"];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:nil];
    CHECK(compiler);
    @autoreleasepool {
        G3MetalPipelines *old=cache(device,compiler,library,bytes,manifest);
        CHECK([old pipelineForKey:@"before-stage" descriptor:makeDescriptor(library,16) error:nil]);
        [old waitUntilIdle];
    }
    archiveStalled=dispatch_semaphore_create(0);
    archiveRelease=dispatch_semaphore_create(0);
    CountingCompiler *direct=[CountingCompiler new];
    direct->realCompiler=compiler;
    G3MetalPipelines *p=[[StalledArchivePipelines alloc]initWithDevice:device compiler:(id)direct
        guest:library supplement:nil guestData:bytes supplementData:nil manifestURL:manifest
        archiveDirectory:[root URLByAppendingPathComponent:@"archive"]];
    CHECK(WAIT(archiveStalled,5));
    dispatch_semaphore_t observed=dispatch_semaphore_create(0),started=dispatch_semaphore_create(0);
    __block NSUInteger complete=0;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        [p observeStartupWarmup:^(NSUInteger done,NSUInteger total,NSUInteger failed) {
            if (total && done==total && !failed) ++complete;
            dispatch_semaphore_signal(started);
        }];
        dispatch_semaphore_signal(observed);
    });
    CHECK(WAIT(started,2) && dispatch_semaphore_wait(observed,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC))!=0);
    if (cancel) {
        [p cancelSpeculation];
        CHECK(WAIT(observed,2) && !complete);
        dispatch_semaphore_signal(archiveRelease);
        [p waitUntilIdle];
        CHECK(!p.archiveCounts.compiled && !p.archiveCounts.saved);
        puts("cancelled before capture without false completion");
        return 0;
    }
    CHECK([p pipelineForKey:@"demand-while-stalled" descriptor:makeDescriptor(library,32) error:nil]);
    BOOL found=NO;
    for (unsigned i=0;i<300;++i) {
        NSString *tsv=[[NSString alloc]initWithContentsOfURL:manifest encoding:NSUTF8StringEncoding error:nil];
        if ([tsv containsString:@"before-stage"] && [tsv containsString:@"demand-while-stalled"]) {
            found=YES; break;
        }
        usleep(10000);
    }
    // Observe real atomic file contents while stage 1 is still blocked.
    CHECK(found && !atomic_load(&direct->count) && !p.compileCounts.prep);
    dispatch_semaphore_signal(archiveRelease);
    CHECK(WAIT(observed,5) && complete==1 && p.archiveCounts.saved>=1);
    [p waitUntilIdle];
    CHECK(!atomic_load(&direct->count) && p.compileCounts.prep==1 && p.archiveCounts.compiled==2);
    printf("live writes before release, prior manifest preserved, startup waited for archive\n");
    return 0;
}
#endif

static int splitArchiveRound(NSString *mode,NSURL *root,id<MTLDevice> device,id<MTLLibrary> library,NSData *bytes) {
    CountingCompiler *direct=[CountingCompiler new];
    direct->fail=YES; // A normal build cannot hide an unsuccessful stage-1 archive.
    NSURL *documents=[root URLByAppendingPathComponent:@"Documents" isDirectory:YES];
    CHECK([NSFileManager.defaultManager createDirectoryAtURL:documents withIntermediateDirectories:YES attributes:nil error:nil]);
    NSURL *cache=[documents URLByAppendingPathComponent:@"shader-cache" isDirectory:YES];
    NSURL *manifest=[cache URLByAppendingPathComponent:@"pso_user.tsv"];
    G3MetalPipelines *encoder=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct guest:library
        supplement:nil guestData:bytes supplementData:nil manifestURL:nil];
    MTL4RenderPipelineDescriptor *r=makeDescriptor(library,16);
    MTL4ComputePipelineDescriptor *c=[MTL4ComputePipelineDescriptor new];
    c.computeFunctionDescriptor=function(library,@"g3_test_compute");
    NSArray *rd=[encoder encode:r], *cd=[encoder encodeCompute:c];
    CHECK(rd && cd);
    CHECK([NSFileManager.defaultManager createDirectoryAtURL:cache withIntermediateDirectories:YES attributes:nil error:nil]);
    NSMutableString *tsv=[NSMutableString stringWithFormat:@"# GOW3-PSO-1\t%@\n",[encoder valueForKey:@"identity"]];
    for (NSArray *row in @[@[@"archive-render",rd],@[@"archive-compute",cd,@"C"]]) {
        NSData *data=[NSJSONSerialization dataWithJSONObject:row options:0 error:nil];
        [tsv appendFormat:@"%@\t%@\n",row.count==3 ? @"C" : @"R",[[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding]];
    }
    CHECK([tsv writeToURL:manifest atomically:YES encoding:NSUTF8StringEncoding error:nil]);
    G3MetalPipelines *p=[[G3MetalPipelines alloc] initWithDevice:device compiler:(id)direct
        guest:library supplement:nil guestData:bytes supplementData:nil manifestURL:manifest
        archiveDirectory:[cache URLByAppendingPathComponent:@"pso_archive"]
        trustedDirectory:[root URLByAppendingPathComponent:@"private" isDirectory:YES]];
    __block NSUInteger ready=0;
    [p observeStartupWarmup:^(NSUInteger done, NSUInteger total, NSUInteger failed) {
        if (total==2 && !failed) ready=done;
    }];
    CHECK(ready==2);
    G3ArchiveCounts stage=p.archiveCounts;
    CHECK([[p valueForKey:@"entries"] count]==0);
    CHECK([tsv isEqual:[NSString stringWithContentsOfURL:manifest encoding:NSUTF8StringEncoding error:nil]]);
    CHECK(!stage.renderHits && !stage.computeHits);
    const BOOL warm=[mode isEqual:@"split-warm"];
    CHECK(stage.compiled==(warm ? 0 : 2) && stage.saved==(warm ? 0 : 1));
    id<MTLRenderPipelineState> render=[p pipelineForKey:@"archive-render" descriptor:r error:nil];
    id<MTLComputePipelineState> kernel=[p computeForKey:@"archive-compute" descriptor:c error:nil];
    CHECK(render && kernel && atomic_load(&direct->count)==0 && atomic_load(&direct->computeCount)==0);
    CHECK([[p valueForKey:@"entries"] count]==2);
    CHECK(p.archiveCounts.renderHits==1 && p.archiveCounts.computeHits==1);
    CHECK(!execute(device,render,kernel,[root URLByAppendingPathComponent:[mode stringByAppendingPathExtension:@"gpu"]]));
    [p waitUntilIdle];
    printf("split %s archived=%llu persisted=%llu exact-reimports=2 no-stage1-residency live-count=2\n",
           mode.UTF8String,stage.compiled,stage.saved);
    return 0;
}

static int verifyPreparationAttempt(void) {
    G3PreparationAttempt state={0};
    CHECK(!g3PreparationMatches(state,0) && !g3PreparationFinish(&state,0));
    uint64_t first=g3PreparationBegin(&state);
    CHECK(g3PreparationMatches(state,first));
    CHECK(g3PreparationFinish(&state,first));
    CHECK(!g3PreparationMatches(state,first) && !g3PreparationFinish(&state,first));
    uint64_t next=g3PreparationBegin(&state);
    CHECK(next!=first && !g3PreparationFinish(&state,first) && g3PreparationMatches(state,next));
    CHECK(g3PreparationFinish(&state,next) && !g3PreparationMatches(state,next));
    return 0;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        CHECK(!verifyPreparationAttempt());
        CHECK(!testNextBlend());
        if (argc != 3 && argc != 4 && argc != 5) return 2;
        if (argc==4 && !strcmp(argv[3],"maintenance")) {
            int app=g3OpenMetalDirectory(AT_FDCWD,argv[2]);
            CHECK(app>=0);
            int folder=g3OpenMetalDirectory(app,"com.apple.gpuarchiver");
            CHECK(folder>=0);
            unsigned work=0;
            for (NSString *name in g3MetalNames(folder)) work+=g3RemoveMetalWork(folder,name);
            printf("work=%u pairs=%u\n",work,g3ResetDriverCache(app));
            close(folder); close(app);
            return 0;
        }
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
            fprintf(stderr, "Metal 4 device unavailable\n");
            return 77;
        }
        NSData *bytes = [NSData dataWithContentsOfFile:@(argv[1])];
        CHECK(bytes.length > 0);
        dispatch_data_t libData = dispatch_data_create(bytes.bytes, bytes.length, nil, ^{ (void)bytes; });
        NSError *error = nil;
        id<MTLLibrary> library = [device newLibraryWithData:libData error:&error];
        CHECK(library != nil);
        if (argc==5) {
            NSString *phase=@(argv[3]);
            if (![phase hasPrefix:@"checked-"] || (strcmp(argv[4],"0") && strcmp(argv[4],"1"))) return 2;
            return checkedLiveRound(phase,[NSURL fileURLWithPath:@(argv[2]) isDirectory:YES],
                                    device,library,bytes,(unsigned)(argv[4][0]-'0'));
        }
        if (argc==4) {
            NSString *mode=@(argv[3]);
            NSURL *root=[NSURL fileURLWithPath:@(argv[2]) isDirectory:YES];
            if ([mode isEqual:@"campaign"]) return campaignRound(root,device,library,bytes);
            if ([mode isEqual:@"spartan"]) return spartanRound(root,device,library,bytes);
#if G3_PLAY_ASPECT
            if ([mode isEqual:@"samples"]) return sampleRound(root,device,library,bytes);
#endif
            if ([mode hasPrefix:@"overflow-"])
                return overflowRound([mode isEqual:@"overflow-warm"],root,device,library,bytes);
            if ([mode hasPrefix:@"embedded-"]) return embeddedRound(mode,root,device,library,bytes);
            if ([mode hasPrefix:@"large-"]) return largeArchiveRound(mode,root,device,library,bytes);
            if ([mode hasPrefix:@"seed-"]) return seedManifestRound(mode,root,device,library,bytes);
#if defined(G3_TEST_STARTUP_WARMUP)
            if ([mode isEqual:@"paused-writer"]) return testPausedWriter(root,device,library);
            if ([mode isEqual:@"startup-progress"]) return testStartupProgress(root,device,library,bytes);
            if ([mode isEqual:@"split-cancel"]) return splitArchiveWriterRace(root,device,library,bytes,YES);
            if ([mode isEqual:@"split-writer-race"]) return splitArchiveWriterRace(root,device,library,bytes,NO);
#endif
            if ([mode hasPrefix:@"split-"]) return splitArchiveRound(mode,root,device,library,bytes);
            if ([mode hasPrefix:@"mac-"]) return macArchiveRound([mode substringFromIndex:4],root,device,library,bytes);
            return archiveRound(mode,root,device,library,bytes);
        }
        MTL4RenderPipelineDescriptor *a = makeDescriptor(library, 16);
        MTL4RenderPipelineDescriptor *b = makeDescriptor(library, 32);
        NSURL *url = [NSURL fileURLWithPath:@(argv[2])];
        [NSFileManager.defaultManager removeItemAtURL:url error:nil];

        // A real native Metal 4 compiler produces a pipeline and reflection.
        id<MTL4Compiler> compiler = [device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
        CHECK(compiler != nil);
        NSURL *realURL = [url.URLByDeletingLastPathComponent URLByAppendingPathComponent:@"real-manifest.tsv"];
        [NSFileManager.defaultManager removeItemAtURL:realURL error:nil];
        CountingCompiler *realCounting = [CountingCompiler new];
        realCounting->realCompiler = compiler;
        G3MetalPipelines *real = cache(device, (id)realCounting, library, bytes, realURL);
        CHECK(!verifyRenderKeys(real,library));
        id<MTLRenderPipelineState> p = [real pipelineForKey:@"real" descriptor:a error:&error];
        if (!p) fprintf(stderr, "Metal pipeline: %s\n", error.localizedDescription.UTF8String);
        CHECK(p != nil && p.reflection != nil);
        CHECK([real pipelineForKey:@"real" descriptor:a error:&error] == p);
        [real waitUntilIdle];
        CHECK(atomic_load(&realCounting->count) == 1);
        CountingCompiler *restoredCompiler = [CountingCompiler new];
        restoredCompiler->realCompiler = compiler;
        G3MetalPipelines *realRestored = cache(device, (id)restoredCompiler, library, bytes, realURL);
        [realRestored waitUntilIdle];
        CHECK(atomic_load(&restoredCompiler->count) == 1);
        id<MTLRenderPipelineState> restored = [realRestored pipelineForKey:@"real" descriptor:a error:&error];
        CHECK(restored != nil && restored.reflection != nil);
        CHECK(atomic_load(&restoredCompiler->count) == 1);

        // The same requested pipeline waits for one in-flight background build.
        // An unrelated demand bypasses the queued prewarms and can complete.
        CountingCompiler *pending = [CountingCompiler new];
        pending->blockFirst = YES;
        G3MetalPipelines *parallel = cache(device, (id)pending, library, bytes, nil);
        __block _Atomic unsigned handoffs=0;
        dispatch_semaphore_t handed=dispatch_semaphore_create(0);
        parallel.beforeDemandWait=^{
            atomic_fetch_add(&handoffs,1);
            dispatch_semaphore_signal(handed);
        };
        [parallel prewarmKey:@"a" descriptor:a];
        CHECK(WAIT(pending->started, 5));
        [parallel prewarmKey:@"b" descriptor:b]; // queued, blocked behind a
        [parallel prewarmKey:@"c" descriptor:a]; // bound reached; not admitted
        dispatch_semaphore_t aDone = dispatch_semaphore_create(0), bDone = dispatch_semaphore_create(0);
        __block id<MTLRenderPipelineState> pa = nil, pb = nil;
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            pa = [parallel pipelineForKey:@"a" descriptor:a error:nil];
            dispatch_semaphore_signal(aDone);
        });
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            pb = [parallel pipelineForKey:@"b" descriptor:b error:nil];
            dispatch_semaphore_signal(bDone);
        });
        CHECK(WAIT(handed,5) && WAIT(handed,5));
        CHECK(WAIT(bDone, 5));
        CHECK(pb != nil && atomic_load(&pending->count) == 2);
        CHECK(dispatch_semaphore_wait(aDone, dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC)) != 0);
        dispatch_semaphore_signal(pending->releaseFirst);
        CHECK(WAIT(aDone, 5));
        [parallel waitUntilIdle];
        CHECK(pa != nil && [parallel pipelineForKey:@"a" descriptor:a error:nil] == pa);
        CHECK(atomic_load(&pending->count) == 2); // b was taken, no stale compile
        CHECK(atomic_load(&handoffs)==2); // join a + claim b, no hit or worker
        CHECK([parallel pipelineForKey:@"c" descriptor:a error:nil] == pa);
        CHECK(atomic_load(&pending->count) == 2);

        CountingCompiler *priority=[CountingCompiler new]; priority->blockFirst=priority->blockSecond=YES;
        G3MetalPipelines *ordered=cache(device,(id)priority,library,bytes,nil);
        [ordered prewarmKey:@"active-warm" descriptor:a];
        CHECK(WAIT(priority->started,5));
        [ordered prewarmKey:@"queued-warm" descriptor:b];
        dispatch_semaphore_t demandDone=dispatch_semaphore_create(0);
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
            [ordered compileDirectRenderDescriptor:a error:nil];
            dispatch_semaphore_signal(demandDone);
        });
        CHECK(WAIT(priority->secondStarted,5));
        dispatch_semaphore_signal(priority->releaseFirst);
        CHECK(dispatch_semaphore_wait(demandDone,dispatch_time(DISPATCH_TIME_NOW,75*NSEC_PER_MSEC))!=0);
        CHECK(atomic_load(&priority->count)==2);
        dispatch_semaphore_signal(priority->releaseSecond);
        CHECK(WAIT(demandDone,5));
        [ordered waitUntilIdle];
        CHECK(atomic_load(&priority->count)==3);

        CountingCompiler *cancel=[CountingCompiler new]; cancel->blockFirst=YES;
        G3MetalPipelines *cancelled=cache(device,(id)cancel,library,bytes,nil);
        [cancelled prewarmKey:@"running" descriptor:a];
        CHECK(WAIT(cancel->started,5));
        [cancelled prewarmKey:@"queued" descriptor:b];
        [cancelled cancelSpeculation];
        dispatch_semaphore_signal(cancel->releaseFirst);
        [cancelled waitUntilIdle];
        CHECK(atomic_load(&cancel->count)==1);
        CHECK([cancelled pipelineForKey:@"queued" descriptor:b error:nil]!=nil);
        CHECK(atomic_load(&cancel->count)==2);

        CountingCompiler *resident=[CountingCompiler new];
        G3MetalPipelines *grow=cache(device,(id)resident,library,bytes,nil);
        id oldest=[grow pipelineForKey:@"full-descriptor" descriptor:a error:nil];
        id other=[grow pipelineForKey:@"full-descriptor" descriptor:b error:nil];
        CHECK(oldest && other && other!=oldest);
        CHECK([grow pipelineForKey:@"full-descriptor" descriptor:a error:nil]==oldest);
        CHECK([grow pipelineForKey:@"full-descriptor" descriptor:b error:nil]==other);
        for(unsigned i=0;i<1200;i++) @autoreleasepool {
            CHECK(([grow pipelineForKey:[NSString stringWithFormat:@"exact/%u",i]
                           descriptor:makeDescriptor(library,36+i) error:nil]!=nil));
            if (!(i%32)) {
                CHECK([grow pipelineForKey:@"alias" descriptor:a error:nil]==oldest);
                CHECK([grow pipelineForKey:@"alias" descriptor:b error:nil]==other);
            }
        }
        CHECK(atomic_load(&resident->count)==1202);
        CHECK([grow pipelineForKey:@"full-descriptor" descriptor:a error:nil]==oldest);
        CHECK([grow pipelineForKey:@"full-descriptor" descriptor:b error:nil]==other);
        CHECK(atomic_load(&resident->count)==1202);

        CHECK(!testLiveTokenRetirement());
        CHECK(!testFullDescriptorHash());

        // Successful distinct descriptors survive a new cache, even when the
        // caller supplies the same hint for two vertex layouts.
        CountingCompiler *first = [CountingCompiler new];
        G3MetalPipelines *writer = cache(device, (id)first, library, bytes, url);
        CHECK([writer pipelineForKey:@"layout" descriptor:a error:nil] != nil);
        CHECK([writer pipelineForKey:@"layout" descriptor:b error:nil] != nil);
        MTL4RenderPipelineDescriptor *c = [a copy];
        c.colorAttachments[0].writeMask = MTLColorWriteMaskRed;
        CHECK([writer pipelineForKey:@"layout" descriptor:c error:nil] != nil);
        [writer waitUntilIdle];
        CHECK(atomic_load(&first->count) == 3);
        NSData *manifest = [NSData dataWithContentsOfURL:url];
        CHECK(manifest.length > 0);
        NSString *manifestText=[[NSString alloc] initWithData:manifest encoding:NSUTF8StringEncoding];
        NSArray *lines=[manifestText componentsSeparatedByString:@"\n"];
        CHECK(lines.count==5 && [lines[0] hasPrefix:@"# GOW3-PSO-1\t"]);
        CountingCompiler *second = [CountingCompiler new];
        G3MetalPipelines *reader = cache(device, (id)second, library, bytes, url);
        [reader waitUntilIdle];
        CHECK(atomic_load(&second->count) == 3);
        CHECK([reader pipelineForKey:@"layout" descriptor:a error:nil] != nil);
        CHECK([reader pipelineForKey:@"layout" descriptor:b error:nil] != nil);
        CHECK([reader pipelineForKey:@"layout" descriptor:c error:nil] != nil);
        CHECK(atomic_load(&second->count) == 3);

        [reader waitUntilIdle];

        // Device identity is part of the manifest stamp as well.
        OtherDevice *otherDevice = [OtherDevice new]; otherDevice.original = device;
        CountingCompiler *otherCompiler = [CountingCompiler new];
        G3MetalPipelines *otherCache = cache((id<MTLDevice>)(id)otherDevice, (id)otherCompiler, library, bytes, url);
        [otherCache waitUntilIdle];
        CHECK(atomic_load(&otherCompiler->count) == 0);

        // Shader-content changes invalidate an otherwise identical manifest.
        NSMutableData *changed = [bytes mutableCopy];
        const uint8_t extra = 1; [changed appendBytes:&extra length:1];
        CountingCompiler *changedCompiler = [CountingCompiler new];
        G3MetalPipelines *changedCache = cache(device, (id)changedCompiler, library, changed, url);
        [changedCache waitUntilIdle];
        CHECK(atomic_load(&changedCompiler->count) == 0);
        CHECK([changedCache pipelineForKey:@"layout" descriptor:a error:nil] != nil);
        CHECK(atomic_load(&changedCompiler->count) == 1);
        [changedCache waitUntilIdle];

        // The supplementary library bytes independently invalidate it.
        NSURL *suppURL = [url.URLByDeletingLastPathComponent URLByAppendingPathComponent:@"supplement.tsv"];
        [NSFileManager.defaultManager removeItemAtURL:suppURL error:nil];
        CountingCompiler *suppCompiler = [CountingCompiler new];
        G3MetalPipelines *suppCache = [[G3MetalPipelines alloc] initWithDevice:device compiler:(id)suppCompiler
            guest:library supplement:library guestData:bytes supplementData:bytes manifestURL:suppURL];
        CHECK([suppCache pipelineForKey:@"supp" descriptor:a error:nil] != nil);
        [suppCache waitUntilIdle];
        CountingCompiler *suppChangedCompiler = [CountingCompiler new];
        G3MetalPipelines *suppChanged = [[G3MetalPipelines alloc] initWithDevice:device compiler:(id)suppChangedCompiler
            guest:library supplement:library guestData:bytes supplementData:changed manifestURL:suppURL];
        [suppChanged waitUntilIdle];
        CHECK(atomic_load(&suppChangedCompiler->count) == 0);

        // A malformed row is ignored; another valid row can still prewarm.
        NSMutableArray *badLines=[lines mutableCopy];
        NSData *row=[[lines[1] substringFromIndex:2] dataUsingEncoding:NSUTF8StringEncoding];
        NSMutableArray *record=[NSJSONSerialization JSONObjectWithData:row options:NSJSONReadingMutableContainers error:nil];
        record[1][2][0]=@3; // not a supported sample count
        NSData *badRow=[NSJSONSerialization dataWithJSONObject:record options:0 error:nil];
        badLines[1]=[@"R\t" stringByAppendingString:[[NSString alloc] initWithData:badRow encoding:NSUTF8StringEncoding]];
        CHECK([[badLines componentsJoinedByString:@"\n"] writeToURL:url atomically:YES encoding:NSUTF8StringEncoding error:nil]);
        CountingCompiler *bad = [CountingCompiler new];
        G3MetalPipelines *invalidRow = cache(device, (id)bad, library, bytes, url);
        [invalidRow waitUntilIdle];
        CHECK(atomic_load(&bad->count) == 2);

        // Oversized or unparseable input is ignored.
        NSMutableData *huge = [NSMutableData dataWithLength:2 * 1024 * 1024 + 1];
        CHECK([huge writeToURL:url atomically:YES]);
        CountingCompiler *large = [CountingCompiler new];
        G3MetalPipelines *invalidFile = cache(device, (id)large, library, bytes, url);
        [invalidFile waitUntilIdle];
        CHECK(atomic_load(&large->count) == 0);

        // A started speculative compiler can fail after a genuine draw
        // joins it. Retry the exact descriptor once as a genuine demand.
        CountingCompiler *recover=[CountingCompiler new];
        recover->failFirst=recover->blockFirst=YES;
        G3MetalPipelines *recovered=cache(device,(id)recover,library,bytes,nil);
        [recovered prewarmKey:@"spec-fail" descriptor:a];
        CHECK(WAIT(recover->started,5));
        dispatch_semaphore_t recoveredDone=dispatch_semaphore_create(0);
        __block id<MTLRenderPipelineState> recoveredState=nil;
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
            recoveredState=[recovered pipelineForKey:@"spec-fail" descriptor:a error:nil];
            dispatch_semaphore_signal(recoveredDone);
        });
        CHECK(dispatch_semaphore_wait(recoveredDone,dispatch_time(DISPATCH_TIME_NOW,50*NSEC_PER_MSEC))!=0);
        CHECK(atomic_load(&recover->count)==1);
        dispatch_semaphore_signal(recover->releaseFirst);
        CHECK(WAIT(recoveredDone,5) && recoveredState && atomic_load(&recover->count)==2);
        [recovered waitUntilIdle];
        CHECK([recovered pipelineForKey:@"spec-fail" descriptor:a error:nil]==recoveredState);
        CHECK(atomic_load(&recover->count)==2);

        // Failed genuine builds return their Metal error; joiners don't
        // treat a demanded error as speculative or enter a retry loop.
        CountingCompiler *fail = [CountingCompiler new]; fail->fail = YES; fail->blockFirst = YES;
        G3MetalPipelines *failed = cache(device, (id)fail, library, bytes, nil);
        dispatch_semaphore_t ready = dispatch_semaphore_create(0), failedDone = dispatch_semaphore_create(0);
        __block NSError *failure0=nil, *failure1=nil, *failure2=nil;
        __block id<MTLRenderPipelineState> failed0=nil, failed1=nil, failed2=nil;
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
            failed0=[failed pipelineForKey:@"fail" descriptor:a error:&failure0];
            dispatch_semaphore_signal(failedDone);
        });
        CHECK(WAIT(fail->started,5));
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            dispatch_semaphore_signal(ready);
            failed1 = [failed pipelineForKey:@"fail" descriptor:a error:&failure1];
            dispatch_semaphore_signal(failedDone);
        });
        dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^{
            dispatch_semaphore_signal(ready);
            failed2 = [failed pipelineForKey:@"fail" descriptor:a error:&failure2];
            dispatch_semaphore_signal(failedDone);
        });
        CHECK(WAIT(ready, 5) && WAIT(ready, 5));
        CHECK(dispatch_semaphore_wait(failedDone, dispatch_time(DISPATCH_TIME_NOW, 50 * NSEC_PER_MSEC)) != 0);
        CHECK(atomic_load(&fail->count) == 1);
        dispatch_semaphore_signal(fail->releaseFirst);
        CHECK(WAIT(failedDone, 5) && WAIT(failedDone, 5) && WAIT(failedDone, 5));
        CHECK(!failed0 && !failed1 && !failed2 && [failure0.domain isEqual:@"G3PipelineTest"] &&
              [failure1.domain isEqual:@"G3PipelineTest"] &&
              [failure2.domain isEqual:@"G3PipelineTest"]);
        CHECK(atomic_load(&fail->count) == 1);
        error = nil;
        CHECK(![failed pipelineForKey:@"fail" descriptor:a error:&error]);
        CHECK([error.domain isEqual:@"G3PipelineTest"] && error.code == 7);
        CHECK(atomic_load(&fail->count) == 2);

        // Advanced descriptors are compiled directly rather than inaccurately
        // serializing function constants or silently using the wrong pipeline.
        CountingCompiler *advancedCompiler = [CountingCompiler new];
        G3MetalPipelines *advanced = cache(device, (id)advancedCompiler, library, bytes, nil);
        MTL4RenderPipelineDescriptor *special = [a copy];
        MTL4SpecializedFunctionDescriptor *function = [MTL4SpecializedFunctionDescriptor new];
        function.functionDescriptor = special.vertexFunctionDescriptor;
        special.vertexFunctionDescriptor = function;
        CHECK([advanced pipelineForKey:@"special" descriptor:special error:nil] != nil);
        CHECK([advanced pipelineForKey:@"special" descriptor:special error:nil] != nil);
        CHECK(atomic_load(&advancedCompiler->count) == 2);
        [advanced waitUntilIdle];
        puts("Metal 4 pipeline cache checks passed");
        return 0;
    }
}
