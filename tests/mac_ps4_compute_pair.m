// SPDX-License-Identifier: GPL-2.0-or-later
#import <Metal/Metal.h>
#include "QueueOrder.h"
#include "PS4NativeComputePair.h"

static BOOL simulate(id<MTLDevice> d,id<MTLComputePipelineState> pipeline,BOOL paired,BOOL aliases) {
    enum { W=17,H=11 };
    MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Uint
        width:W height:H mipmapped:NO];
    td.storageMode=MTLStorageModeShared; td.usage=MTLTextureUsageShaderWrite;
    id<MTLTexture> a=[d newTextureWithDescriptor:td], b=aliases?a:[d newTextureWithDescriptor:td];
    id<MTL4CommandAllocator> allocator=[d newCommandAllocator];
    id<MTL4CommandQueue> queue=[d newMTL4CommandQueue];
    id<MTL4CommandBuffer> cb=[d newCommandBuffer];
    id<MTLResidencySet> set=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"pair check at %d: %s\n",__LINE__,#x); return NO; } } while (0)
    CHECK(a && b && allocator && queue && cb && set);
    [set addAllocation:a]; [set addAllocation:b];
    MTL4ArgumentTableDescriptor *tdesc=[MTL4ArgumentTableDescriptor new];
    tdesc.maxBufferBindCount=1; tdesc.maxTextureBindCount=1;
    NSMutableArray *pins=[NSMutableArray new];
    const uint32_t seed[2]={0x12345678,0x99aabbcc};
    uint64_t ids[2];
    MTLResourceID ar=a.gpuResourceID,br=b.gpuResourceID;
    memcpy(ids,&ar,sizeof(ar)); memcpy(ids+1,&br,sizeof(br));
    G3ComputePairSpan lo={0x2000,0x4000,2,ids[0],1};
    G3ComputePairSpan hi=aliases?lo:(G3ComputePairSpan){0x4000,0x6000,2,ids[1],1};
    const BOOL join=paired && g3PS4ComputeSeparate(lo,hi);
    CHECK(join==(paired && !aliases));
    [cb beginCommandBufferWithAllocator:allocator]; [cb useResidencySet:set];
    id<MTL4ComputeCommandEncoder> encoder=nil;
    for (unsigned i=0;i<2;++i) {
        if (!encoder) {
            encoder=[cb computeCommandEncoder]; CHECK(encoder); orderedCompute(encoder);
        } else {
            [encoder barrierAfterEncoderStages:MTLStageDispatch beforeEncoderStages:MTLStageDispatch
                             visibilityOptions:kGuestVisibility];
        }
        id<MTLBuffer> constant=[d newBufferWithBytes:&seed[i] length:4 options:MTLResourceStorageModeShared];
        id<MTL4ArgumentTable> table=[d newArgumentTableWithDescriptor:tdesc error:NULL];
        CHECK(constant && table);
        [pins addObjectsFromArray:@[constant,table]];
        [set addAllocation:constant];
        [table setTexture:(i?b:a).gpuResourceID atIndex:0];
        [table setAddress:constant.gpuAddress atIndex:0];
        [encoder setComputePipelineState:pipeline];
        [encoder setArgumentTable:table];
        [encoder dispatchThreads:MTLSizeMake(W,H,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
        if (!join || i==1) { [encoder endEncoding]; encoder=nil; }
    }
    [cb endCommandBuffer]; [set commit];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block NSError *failure=nil;
    MTL4CommitOptions *o=[MTL4CommitOptions new];
    [o addFeedbackHandler:^(id<MTL4CommitFeedback> f) { failure=f.error; dispatch_semaphore_signal(done); }];
    const id<MTL4CommandBuffer> batch[]={cb}; [queue commit:batch count:1 options:o];
    CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)) && !failure);
    for (unsigned i=0;i<2;++i) {
        uint32_t read[W*H*4];
        [(i?b:a) getBytes:read bytesPerRow:W*16 fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
        uint32_t v=seed[aliases?1:i];
        for (unsigned y=0;y<H;++y) for (unsigned x=0;x<W;++x) {
            const uint32_t *p=read+(y*W+x)*4;
            CHECK(p[0]==v && p[1]==x && p[2]==y && p[3]==(v^x^y));
        }
    }
    [pins removeAllObjects];
#undef CHECK
    return YES;
}

int main(int argc,const char **argv) {
    @autoreleasepool {
        if(argc!=2) return 2;
        id<MTLDevice> d=MTLCreateSystemDefaultDevice();
        if (![d supportsFamily:MTLGPUFamilyMetal4]) return 77;
        id<MTLLibrary> lib=[d newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:NULL];
        id<MTL4Compiler> c=[d newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:NULL];
        MTL4LibraryFunctionDescriptor *f=[MTL4LibraryFunctionDescriptor new];
        f.library=lib; f.name=@"g3_pair_fill";
        MTL4ComputePipelineDescriptor *p=[MTL4ComputePipelineDescriptor new];
        p.computeFunctionDescriptor=f;
        NSError *error=nil;
        id<MTLComputePipelineState> state=[c newComputePipelineStateWithDescriptor:p compilerTaskOptions:nil error:&error];
        if (!state) { NSLog(@"%@",error); return 1; }
        if (!simulate(d,state,NO,NO) || !simulate(d,state,YES,NO) || !simulate(d,state,YES,YES)) return 1;
        puts("PASS Metal 4 independent dispatch pair, exact bytes and ordered same-resource rejection");
        return 0;
    }
}
