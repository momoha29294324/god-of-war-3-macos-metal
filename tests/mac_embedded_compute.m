// SPDX-License-Identifier: GPL-2.0-or-later
// Local Metal 4 execution fixture. Shader libraries are supplied externally.
#import <Metal/Metal.h>
#include <stdint.h>
#include <string.h>
#include "QueueOrder.h"

#define REQUIRE(x) do { if (!(x)) {fprintf(stderr,"compute check %d: %s\n",__LINE__,#x);return NO;} } while (0)
static BOOL exercise(id<MTLDevice> device,id<MTLComputePipelineState> pipeline,BOOL volume,BOOL alias,BOOL enabled) {
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTL4CommandBuffer> commands=[device newCommandBuffer];
    id<MTLResidencySet> residency=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    id<MTLBuffer> push=[device newBufferWithLength:512 options:MTLResourceStorageModeShared];
    id<MTLBuffer> input=[device newBufferWithLength:16384 options:MTLResourceStorageModeShared];
    id<MTLBuffer> output=alias?input:[device newBufferWithLength:128 options:MTLResourceStorageModeShared];
    id<MTLBuffer> flat=[device newBufferWithLength:4096 options:MTLResourceStorageModeShared];
    id<MTLBuffer> params=[device newBufferWithLength:32 options:MTLResourceStorageModeShared];
    REQUIRE(allocator && queue && commands && residency && push && input && output && flat && params);
    memset(push.contents,0,push.length);memset(input.contents,0,input.length);memset(flat.contents,0,flat.length);
    memset(params.contents,0,params.length);memset(output.contents,0x5a,128);
    float value=0.625f;memcpy(input.contents,&value,sizeof value);
    ((uint32_t *)params.contents)[0]=enabled?1:0;
    ((uint32_t *)params.contents)[1]=1;
    ((uint32_t *)flat.contents)[10]=32;
    uint32_t *p=push.contents;
    p[14]=volume?16384:32;p[15]=volume?4096:128;p[16]=128;p[17]=64;
    MTL4ArgumentTableDescriptor *spec=[MTL4ArgumentTableDescriptor new];
    spec.maxBufferBindCount=volume?3:5;spec.maxTextureBindCount=volume?1:0;
    id<MTL4ArgumentTable> table=[device newArgumentTableWithDescriptor:spec error:NULL];
    REQUIRE(table);[table setAddress:push.gpuAddress atIndex:0];
    if (volume) {[table setAddress:input.gpuAddress atIndex:1];[table setAddress:flat.gpuAddress atIndex:2];}
    else {[table setAddress:params.gpuAddress atIndex:1];[table setAddress:input.gpuAddress atIndex:2];
          [table setAddress:output.gpuAddress atIndex:3];[table setAddress:flat.gpuAddress atIndex:4];}
    for (id<MTLBuffer> b in @[push,input,output,flat,params]) [residency addAllocation:b];
    id<MTLTexture> texture=nil;NSMutableData *pixels=nil;
    if (volume) {
        MTLTextureDescriptor *td=[MTLTextureDescriptor new];td.textureType=MTLTextureType3D;
        td.pixelFormat=MTLPixelFormatRGBA16Float;td.width=64;td.height=32;td.depth=16;
        td.storageMode=MTLStorageModeShared;td.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
        texture=[device newTextureWithDescriptor:td];REQUIRE(texture);
        pixels=[NSMutableData dataWithLength:64*32*16*8];
        uint16_t *q=pixels.mutableBytes;for (size_t i=0;i<pixels.length/2;i++) q[i]=0x3c00;
        [texture replaceRegion:MTLRegionMake3D(0,0,0,64,32,16) mipmapLevel:0 slice:0
                    withBytes:pixels.bytes bytesPerRow:64*8 bytesPerImage:64*32*8];
        [residency addAllocation:texture];[table setTexture:texture.gpuResourceID atIndex:0];
    }
    [commands beginCommandBufferWithAllocator:allocator];[commands useResidencySet:residency];
    id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];REQUIRE(encoder);
    orderedCompute(encoder);[encoder setComputePipelineState:pipeline];[encoder setArgumentTable:table];
    [encoder dispatchThreadgroups:MTLSizeMake(1,1,1)
           threadsPerThreadgroup:volume?MTLSizeMake(8,8,1):MTLSizeMake(64,1,1)];
    [encoder endEncoding];[commands endCommandBuffer];[residency commit];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);__block NSError *failure=nil;
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {failure=feedback.error;dispatch_semaphore_signal(done);}];
    const id<MTL4CommandBuffer> batch[]={commands};[queue commit:batch count:1 options:options];
    REQUIRE(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,15*NSEC_PER_SEC)) && !failure);
    if (volume) {
        [texture getBytes:pixels.mutableBytes bytesPerRow:64*8 bytesPerImage:64*32*8
                fromRegion:MTLRegionMake3D(0,0,0,64,32,16) mipmapLevel:0 slice:0];
        const uint16_t *q=pixels.bytes;
        for (unsigned z=0;z<16;z++) for (unsigned y=0;y<32;y++) for (unsigned x=0;x<64;x++) {
            const uint16_t *v=q+((z*32+y)*64+x)*4;
            if (x>=32 || y>=8) for (unsigned c=0;c<4;c++) REQUIRE(v[c]==0x3c00);
            else if (!z) for (unsigned c=0;c<4;c++) REQUIRE(v[c]==0);
        }
    } else {
        const uint32_t *v=output.contents;uint32_t first;memcpy(&first,&value,4);
        if (enabled) {REQUIRE(v[0]==first && v[1]==0 && v[2]==0 && v[3]==0);}
        else if (alias) REQUIRE(v[0]==first && v[1]==0x5a5a5a5a && v[2]==0x5a5a5a5a && v[3]==0x5a5a5a5a);
        else REQUIRE(v[0]==0x5a5a5a5a && v[1]==0x5a5a5a5a && v[2]==0x5a5a5a5a && v[3]==0x5a5a5a5a);
        for (unsigned i=4;i<32;i++) REQUIRE(v[i]==0x5a5a5a5a);
    }
    return YES;
}
int main(int argc,const char **argv) { @autoreleasepool {
    if (argc!=3) return 2;
    BOOL volume=!strcmp(argv[2],"volume");
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    if (![device supportsFamily:MTLGPUFamilyMetal4]) return 77;
    NSError *error=nil;
    id<MTLLibrary> library=[device newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:&error];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    MTL4LibraryFunctionDescriptor *fn=[MTL4LibraryFunctionDescriptor new];fn.library=library;fn.name=@"g3_live";
    MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];desc.computeFunctionDescriptor=fn;
    id<MTLComputePipelineState> pipeline=[compiler newComputePipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    if (!pipeline) {NSLog(@"%@",error);return 1;}
    if (volume) {if (!exercise(device,pipeline,YES,NO,YES)) return 1;}
    else for (unsigned alias=0;alias<2;alias++) for (unsigned enabled=0;enabled<2;enabled++)
        if (!exercise(device,pipeline,NO,alias,enabled)) return 1;
    puts("Metal 4 dispatch preserved untouched bytes and produced expected test output");return 0;
} }
