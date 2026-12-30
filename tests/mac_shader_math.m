// SPDX-License-Identifier: GPL-2.0-or-later
// Native Metal 4 GPU A/B of offline-compiled math. All inputs are synthetic.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#x); return NO; } } while (0)

static id<MTLComputePipelineState> makePipeline(id<MTLDevice> device,NSString *path,NSString *name) {
    NSError *error=nil;
    id<MTLLibrary> lib=[device newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    MTL4LibraryFunctionDescriptor *function=[MTL4LibraryFunctionDescriptor new];
    function.library=lib;
    function.name=name;
    MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];
    desc.computeFunctionDescriptor=function;
    id<MTLComputePipelineState> pipeline=[compiler newComputePipelineStateWithDescriptor:desc compilerTaskOptions:nil error:&error];
    if (!lib || !compiler || !pipeline) fprintf(stderr,"Metal 4 pipeline: %s\n",error.description.UTF8String);
    return pipeline;
}

static BOOL dispatchPair(id<MTLDevice> device,id<MTLComputePipelineState> __strong pipeline[2],
                         id<MTL4ArgumentTable> __strong table[2],id<MTLResidencySet> residency,
                         MTLSize groups,MTLSize groupSize) {
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTL4CommandBuffer> commands=[device newCommandBuffer];
    id<MTLSharedEvent> done=[device newSharedEvent];
    CHECK(queue && allocator && commands && done && residency && pipeline[0] && pipeline[1] && table[0] && table[1]);
    [residency commit];
    [commands beginCommandBufferWithAllocator:allocator];
    [commands useResidencySet:residency];
    for (unsigned i=0;i<2;i++) {
        id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];
        CHECK(encoder);
        [encoder setComputePipelineState:pipeline[i]];
        [encoder setArgumentTable:table[i]];
        [encoder dispatchThreadgroups:groups threadsPerThreadgroup:groupSize];
        [encoder endEncoding];
    }
    [commands endCommandBuffer];
    id<MTL4CommandBuffer> batch[]={commands};
    [queue commit:batch count:1];
    [queue signalEvent:done value:1];
    CHECK([done waitUntilSignaledValue:1 timeoutMS:30000]);
    return YES;
}

static uint32_t random32(uint32_t *state) {
    uint32_t x=*state;
    x^=x<<13; x^=x>>17; x^=x<<5;
    return *state=x;
}
static BOOL nan32(uint32_t bits) { return (bits&0x7f800000u)==0x7f800000u && (bits&0x007fffffu); }
static BOOL nan16(uint16_t bits) { return (bits&0x7c00u)==0x7c00u && (bits&0x03ffu); }

static BOOL synthetic(id<MTLDevice> device,id<MTLComputePipelineState> __strong pipeline[2],const char *mode) {
    enum { Samples=262144, InputWords=4, OutputWords=5 };
    NSError *error=nil;
    id<MTLBuffer> input=[device newBufferWithLength:(NSUInteger)Samples*InputWords*4 options:MTLResourceStorageModeShared];
    id<MTLBuffer> output[2]={
        [device newBufferWithLength:(NSUInteger)Samples*OutputWords*4 options:MTLResourceStorageModeShared],
        [device newBufferWithLength:(NSUInteger)Samples*OutputWords*4 options:MTLResourceStorageModeShared]
    };
    id<MTLResidencySet> residency=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    CHECK(input && output[0] && output[1] && residency);
    uint32_t *in=input.contents;
    uint32_t random=123;
    for (unsigned i=0;i<Samples;i++) {
        for (unsigned j=0;j<3;j++) in[i*InputWords+j]=random32(&random);
        in[i*InputWords+3]=0;
    }
    // All combinations cover signed zero, infinity, NaNs, subnormals and extremes.
    static const uint32_t edge[]={0,0x80000000,0x3f800000,0xbf800000,0x3f800001,0x3f7ffffe,
                                  1,0x80000001,0x00800000,0x7f7fffff,0xff7fffff,
                                  0x7f800000,0xff800000,0x7fc00001,0x7fa00001};
    unsigned n=(unsigned)(sizeof(edge)/sizeof(edge[0]));
    for (unsigned i=0;i<n*n*n;i++) {
        in[(i+2)*InputWords]=edge[i%n];
        in[(i+2)*InputWords+1]=edge[(i/n)%n];
        in[(i+2)*InputWords+2]=edge[(i/n/n)%n];
    }
    // The split result must be zero while a single fused fma yields -2^-46.
    in[0]=0x3f800001; in[1]=0x3f7ffffe; in[2]=0xbf800000;
    in[(Samples-3)*InputWords]=0x7f800000;
    in[(Samples-3)*InputWords+1]=0x3f800000;
    in[(Samples-3)*InputWords+2]=0xff800000;
    in[(Samples-2)*InputWords]=0x7fc00001;
    in[(Samples-2)*InputWords+1]=0x3f800000;
    in[(Samples-2)*InputWords+2]=0x40000000;
    for (unsigned i=1;i<Samples;i+=Samples-2) {
        in[i*InputWords]=0x3f800000; in[i*InputWords+1]=0x40000000; in[i*InputWords+2]=0x40400000;
    }
    [residency addAllocation:input];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=2;
    id<MTL4ArgumentTable> table[2];
    for (unsigned i=0;i<2;i++) {
        memset(output[i].contents,i ? 0xCD : 0xAB,output[i].length);
        [residency addAllocation:output[i]];
        table[i]=[device newArgumentTableWithDescriptor:layout error:&error];
        CHECK(table[i]);
        [table[i] setAddress:input.gpuAddress atIndex:0];
        [table[i] setAddress:output[i].gpuAddress atIndex:1];
    }
    CHECK(dispatchPair(device,pipeline,table,residency,MTLSizeMake(Samples/64,1,1),MTLSizeMake(64,1,1)));
    const uint32_t *reference=output[0].contents,*optimized=output[1].contents;
    if (!strcmp(mode,"falloff")) {
        unsigned saturated=0;
        for (unsigned i=0;i<Samples;i++) {
            CHECK(!memcmp(reference+4*i,optimized+4*i,4*sizeof(uint32_t)));
            saturated+=reference[4*i+3];
        }
        CHECK(saturated>Samples/8 && saturated<Samples*7/8);
        printf("PASS: falloff %u samples, %u saturated, bitwise identical\n",Samples,saturated);
        return YES;
    }
    if (!strcmp(mode,"ranges")) {
        unsigned nonzero[OutputWords]={0};
        for (unsigned i=0;i<Samples*OutputWords;i++) {
            CHECK(reference[i]==optimized[i]);
            nonzero[i%OutputWords]+=reference[i]!=0;
        }
        for (unsigned i=0;i<OutputWords;i++) CHECK(nonzero[i] && nonzero[i]<Samples);
        printf("PASS: ranges %u samples, five light walks, bitwise identical\n",Samples);
        return YES;
    }
    if (!strcmp(mode,"lights")) {
        for (uint32_t i=0;i<Samples;i++) {
            uint32_t row=i%8,scenario=i/2048,words=(i/8%256)/4;
            uint64_t offset=scenario>=120 ? 0xfffffffeu : scenario/8;
            if (scenario>=112 && scenario<120) {
                words+=16384;
                offset+=16384;
            }
            uint64_t address=offset+scenario%8+(row%3)*4;
            for (unsigned lane=0;lane<4;lane++) {
                uint32_t expected=address+lane<words ? in[address+lane] : 0;
                CHECK(reference[4*i+lane]==expected && optimized[4*i+lane]==expected);
            }
        }
        printf("PASS: lights %u vectors, 256 byte lengths, 128 index and offset combinations\n",Samples);
        return YES;
    }
    if (!strcmp(mode,"bones") || !strcmp(mode,"shadow")) {
        const unsigned width=!strcmp(mode,"shadow") ? 4 : 3;
        // The shader returns one uint4 per thread. Calculate expected addresses
        // independently, keeping the guest's wrapping multiply but widening adds.
        for (uint32_t i=0;i<Samples;i++) {
            uint32_t row=i%32,scenario=i/8192,words=(i/32%256)/4;
            uint32_t bone=scenario>=24 ? UINT32_MAX : (scenario>=16 ? 0x10000000u : scenario/8);
            uint32_t first=(bone+row/4%2)*16u;
            uint64_t address=(uint64_t)first+row%4*4+(scenario>=24 ? 32 : scenario%8);
            for (unsigned lane=0;lane<4;lane++) {
                uint32_t expected=lane<width && address+lane<words ? in[address+lane] : 0;
                CHECK(reference[4*i+lane]==expected && optimized[4*i+lane]==expected);
            }
        }
        printf("PASS: %s %u rows, 256 byte lengths, 32 index and offset combinations\n",mode,Samples);
        return YES;
    }
    uint32_t payloads=0;
    for (size_t i=0;i<(size_t)Samples*OutputWords;i++) {
        if (reference[i]==optimized[i]) continue;
        if (nan32(reference[i]) && nan32(optimized[i])) { payloads++; continue; }
        fprintf(stderr,"synthetic mismatch sample=%zu operation=%zu reference=%08x optimized=%08x\n",
                i/OutputWords,i%OutputWords,reference[i],optimized[i]);
        return NO;
    }
    CHECK(reference[3]==0 && reference[4]==0xa8800000);
    const uint32_t *inf=reference+(Samples-3)*OutputWords,*nan=reference+(Samples-2)*OutputWords;
    CHECK(inf[0]==0x7f800000 && inf[1]==0x7f800000 && inf[2]==0x7f800000 && nan32(inf[3]) && nan32(inf[4]));
    for (unsigned i=0;i<OutputWords;i++) CHECK(nan32(nan[i]));
    for (unsigned i=1;i<Samples;i+=Samples-2) {
        const uint32_t *v=reference+i*OutputWords;
        CHECK(v[0]==0x40400000 && v[1]==0xbf800000 && v[2]==0x40000000 &&
              v[3]==0x40a00000 && v[4]==0x40a00000);
    }
    printf("PASS: synthetic %u inputs, %u GPU results, NaN payload differences=%u; split=%08x fused=%08x\n",
           Samples,Samples*OutputWords,payloads,reference[3],reference[4]);
    return YES;
}

static void putFloat(uint32_t *array,unsigned at,float value) { memcpy(array+at,&value,sizeof(value)); }

static BOOL volume(id<MTLDevice> device,id<MTLComputePipelineState> __strong pipeline[2]) {
    enum { Width=64, Height=32, Depth=16, Components=4, LightWords=4096, Scenarios=3 };
    const NSUInteger row=Width*Components*sizeof(uint16_t), image=row*Height, bytes=image*Depth;
    const size_t count=(size_t)Width*Height*Depth*Components;
    NSError *error=nil;
    id<MTLBuffer> data=[device newBufferWithLength:1536+LightWords*4 options:MTLResourceStorageModeShared];
    MTLTextureDescriptor *desc=[MTLTextureDescriptor new];
    desc.textureType=MTLTextureType3D; desc.pixelFormat=MTLPixelFormatRGBA16Float;
    desc.width=Width; desc.height=Height; desc.depth=Depth;
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
    id<MTLTexture> texture[2]={[device newTextureWithDescriptor:desc],[device newTextureWithDescriptor:desc]};
    id<MTLResidencySet> residency=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    CHECK(data && texture[0] && texture[1] && residency);
    [residency addAllocation:data];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=26; layout.maxTextureBindCount=1;
    id<MTL4ArgumentTable> table[2];
    for (unsigned i=0;i<2;i++) {
        table[i]=[device newArgumentTableWithDescriptor:layout error:&error];
        CHECK(table[i]);
        [table[i] setAddress:data.gpuAddress atIndex:0];
        [table[i] setAddress:data.gpuAddress+1536 atIndex:1];
        [table[i] setAddress:data.gpuAddress+768 atIndex:2];
        [table[i] setAddress:data.gpuAddress+1280 atIndex:25];
        [table[i] setTexture:texture[i].gpuResourceID atIndex:0];
        [residency addAllocation:texture[i]];
    }
    NSMutableData *a=[NSMutableData dataWithLength:bytes],*b=[NSMutableData dataWithLength:bytes];
    CHECK(a && b);
    uint16_t *reference=a.mutableBytes,*optimized=b.mutableBytes;
    uint64_t payloads=0,nonzero=0;
    for (unsigned scenario=0;scenario<Scenarios;scenario++) {
        memset(data.contents,0,data.length);
        uint32_t *flat=(uint32_t *)((uint8_t *)data.contents+768);
        for (unsigned i=16;i<70;i++) putFloat(flat,i,0.125f+(float)((i*7+scenario*5)%17)/32.0f);
        putFloat(flat,25,scenario==1 ? 0.25f : -0.25f-(float)scenario/8.0f);
        putFloat(flat,66,0.125f); putFloat(flat,67,0.5f); putFloat(flat,68,0.875f);
        uint32_t *sizes=(uint32_t *)((uint8_t *)data.contents+1280);
        sizes[1]=LightWords*4; sizes[2]=512;
        uint32_t *lights=(uint32_t *)((uint8_t *)data.contents+1536);
        for (unsigned i=0;i<LightWords;i++) lights[i]=(i*73+scenario*19)%256;
        for (size_t i=0;i<count;i++) { reference[i]=0x7bff; optimized[i]=0x7bfe; }
        MTLRegion region=MTLRegionMake3D(0,0,0,Width,Height,Depth);
        [texture[0] replaceRegion:region mipmapLevel:0 slice:0 withBytes:reference bytesPerRow:row bytesPerImage:image];
        [texture[1] replaceRegion:region mipmapLevel:0 slice:0 withBytes:optimized bytesPerRow:row bytesPerImage:image];
        CHECK(dispatchPair(device,pipeline,table,residency,MTLSizeMake(8,4,1),MTLSizeMake(8,8,1)));
        [texture[0] getBytes:reference bytesPerRow:row bytesPerImage:image fromRegion:region mipmapLevel:0 slice:0];
        [texture[1] getBytes:optimized bytesPerRow:row bytesPerImage:image fromRegion:region mipmapLevel:0 slice:0];
        for (size_t i=0;i<count;i++) {
            if (reference[i]!=0) nonzero++;
            if (reference[i]==optimized[i]) continue;
            if (nan16(reference[i]) && nan16(optimized[i])) { payloads++; continue; }
            fprintf(stderr,"volume mismatch scenario=%u component=%zu reference=%04x optimized=%04x\n",
                    scenario,i,reference[i],optimized[i]);
            return NO;
        }
    }
    CHECK(nonzero>1000);
    printf("PASS: volume %u synthetic inputs, %zu half-float GPU components, nonzero=%llu, NaN payload differences=%llu\n",
           Scenarios,count*Scenarios,(unsigned long long)nonzero,(unsigned long long)payloads);
    return YES;
}

int main(int argc,const char **argv) {
    @autoreleasepool {
        if (argc!=4) return 2;
        if (@available(macOS 26.0,*)) {
            id<MTLDevice> device=MTLCreateSystemDefaultDevice();
            if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
                fprintf(stderr,"Metal 4 GPU unavailable\n"); return 77;
            }
            BOOL isVolume=strcmp(argv[1],"volume")==0;
            if (!isVolume && strcmp(argv[1],"bones") && strcmp(argv[1],"shadow") && strcmp(argv[1],"lights") &&
                strcmp(argv[1],"ranges") && strcmp(argv[1],"falloff") && strcmp(argv[1],"synthetic")) return 2;
            NSString *name=isVolume ? @"g3_40e31a6e2c3526e4_0" : @"g3_test_math";
            id<MTLComputePipelineState> pipelines[2]={makePipeline(device,@(argv[2]),name),makePipeline(device,@(argv[3]),name)};
            if (!pipelines[0] || !pipelines[1]) return 1;
            return (isVolume ? volume(device,pipelines) : synthetic(device,pipelines,argv[1])) ? 0 : 1;
        }
        fprintf(stderr,"macOS 26 or newer required\n"); return 77;
    }
}
