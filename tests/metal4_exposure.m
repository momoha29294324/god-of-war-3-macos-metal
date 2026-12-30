// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import "QueueOrder.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>

typedef struct { _Float16 peak,mean; } Pixel;

static _Float16 quantize(float value) {
    // Half subnormals have fixed spacing. Normal values keep ten fraction bits.
    int exponent;
    frexpf(value,&exponent);
    float step=ldexpf(1.f,exponent<-13 ? -24 : exponent-11);
    return floorf(value/step)*step;
}

int main(int argc,char **argv) { @autoreleasepool {
    assert(argc==2);
    id<MTLDevice> dev=MTLCreateSystemDefaultDevice();
    NSURL *url=[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]];
    id<MTLLibrary> lib=[dev newLibraryWithURL:url error:NULL];
    id<MTL4Compiler> compiler=[dev newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:NULL];
    id<MTLResidencySet> set=[dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    id<MTL4CommandQueue> queue=[dev newMTL4CommandQueue];
    id<MTL4CommandAllocator> allocator=[dev newCommandAllocator];
    id<MTL4CommandBuffer> cmd=[dev newCommandBuffer];
    [cmd beginCommandBufferWithAllocator:allocator];
    [cmd useResidencySet:set];
    id<MTLTexture> t[3];
    const unsigned w[]={40,8,1},h[]={45,9,1};
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount=3;
    id<MTL4ArgumentTable> args=[dev newArgumentTableWithDescriptor:layout error:NULL];
    assert(args);
    for (unsigned i=0;i<3;++i) {
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRG16Float
                                           width:w[i] height:h[i] mipmapped:NO];
        d.storageMode=MTLStorageModeShared;
        d.usage=i ? MTLTextureUsageShaderWrite : MTLTextureUsageShaderRead;
        t[i]=[dev newTextureWithDescriptor:d];
        assert(t[i]);
        [set addAllocation:t[i]];
        [args setTexture:t[i].gpuResourceID atIndex:i];
    }
    // The block pass flips Y. The final pass samples physical rows 0..8.
    // Reversing the sum changes the stored half for this input. Each block
    // has one bright texel and 24 dark ones, including subnormal averages.
    Pixel image[45][40]={0},expected[9][8],actual[9][8],result;
    float rows[9],sum=0,reverse=0,peak=0;
    unsigned rounded=0;
    for (unsigned y=0;y<9;y++) {
        float group[2]={0};
        for (unsigned x=0;x<8;x++) {
            unsigned i=y*8+x;
            _Float16 value=y==0 ? (i+1)*0x1p-20f : ((i*i+2514*i+7)%8192)*0x1p-13f;
            image[y*5+i%5][x*5+(i/5)%5]=(Pixel){value*2,value};
            float average=(float)value*(1.f/25.f);
            Pixel block={value*2,quantize(average)};
            rounded+=block.mean!=(_Float16)average;
            expected[8-y][x]=block;
            // Round the product before adding, as in the precise Metal library.
            volatile float weighted=(float)block.mean*(1.f/72.f);
            group[x/4]+=weighted;
            if (peak<block.peak) peak=block.peak;
        }
        rows[8-y]=group[0]+group[1];
    }
    for (unsigned y=0;y<9;y++) {
        sum+=rows[y];
        reverse+=rows[8-y];
    }
    assert(quantize(sum)==0x1.174p-6f && quantize(reverse)==0x1.178p-6f);
    assert(rounded>10 && expected[8][0].mean==0 && expected[8][7].mean>0);
    [t[0] replaceRegion:MTLRegionMake2D(0,0,40,45) mipmapLevel:0 withBytes:image bytesPerRow:sizeof(image[0])];
    MTL4LibraryFunctionDescriptor *f=[MTL4LibraryFunctionDescriptor new];
    f.library=lib;
    f.name=@"g3_exposure_tail";
    MTL4ComputePipelineDescriptor *p=[MTL4ComputePipelineDescriptor new];
    p.computeFunctionDescriptor=f;
    id<MTLComputePipelineState> pipeline=[compiler newComputePipelineStateWithDescriptor:p compilerTaskOptions:nil error:NULL];
    id<MTL4ComputeCommandEncoder> e=[cmd computeCommandEncoder];
    assert(pipeline && e);
    orderedCompute(e);
    [e setComputePipelineState:pipeline];
    [e setArgumentTable:args];
    [e dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(8,9,1)];
    [e endEncoding];
    [set commit];
    [cmd endCommandBuffer];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        assert(!feedback.error);
        dispatch_semaphore_signal(done);
    }];
    id<MTL4CommandBuffer> batch[]={cmd};
    [queue commit:batch count:1 options:options];
    assert(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    [t[1] getBytes:actual bytesPerRow:sizeof(actual[0]) fromRegion:MTLRegionMake2D(0,0,8,9) mipmapLevel:0];
    [t[2] getBytes:&result bytesPerRow:sizeof(Pixel) fromRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0];
    assert(!memcmp(actual,expected,sizeof(actual)));
    assert(result.peak==peak && result.mean==quantize(sum));
    puts("PASS: 73 exposure texels including subnormal values");
} }
