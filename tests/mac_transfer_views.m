// SPDX-License-Identifier: GPL-2.0-or-later
// A real Metal 4 dispatch writing all 128 bits of each integer texel.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "TransferView.inc"
#include "../packaging/ios/TransferPlane.h"

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %d: %s\n",__LINE__,#x); return 1; } } while (0)

int main(int argc,const char **argv) { @autoreleasepool {
    CHECK(argc==2);
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (![d supportsFamily:MTLGPUFamilyMetal4]) return 77;
    id<MTL4Compiler> compiler=[d newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:NULL];
    MTL4LibraryFunctionDescriptor *f=[MTL4LibraryFunctionDescriptor new];
    f.library=[d newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:NULL];
    f.name=@"transfer";
    MTL4ComputePipelineDescriptor *pd=[MTL4ComputePipelineDescriptor new];
    pd.computeFunctionDescriptor=f;
    id<MTLComputePipelineState> p=[compiler newComputePipelineStateWithDescriptor:pd compilerTaskOptions:nil error:NULL];
    id<MTL4CommandQueue> q=[d newMTL4CommandQueue];
    id<MTLSharedEvent> done=[d newSharedEvent];
    CHECK(p && q && done);
    MTL4ArgumentTableDescriptor *td=[MTL4ArgumentTableDescriptor new];
    td.maxTextureBindCount=2;
    id<MTLBuffer> buffers[2]={nil,nil};
    G3TransferPlane plane={0};
    CHECK(!g3TransferPlanePrepare(&plane,d,2048,720,0));
    const unsigned sizes[][2]={{16,8},{4096,248},{64,8},{4096,208},{4096,248},
                               {1664,720},{1664,720},{1664,720},{1024,512}};
    for (unsigned k=0;k<sizeof(sizes)/sizeof(sizes[0]);++k) @autoreleasepool {
        BOOL flat=k>=5;
        unsigned w=sizes[k][0],h=sizes[k][1],row=w*(flat ? 4 : 16);
        id<MTL4ArgumentTable> table=[d newArgumentTableWithDescriptor:td error:NULL];
        id<MTLResidencySet> set=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
        id<MTL4CommandBuffer> cb=[d newCommandBuffer];
        id<MTL4CommandAllocator> allocator=[d newCommandAllocator];
        CHECK(table && set && cb && allocator);
        __attribute__((objc_precise_lifetime)) id<MTLTexture> views[2]={nil,nil};
        if (flat) {
            id<MTLTexture> prior=plane.input;
            CHECK(g3TransferPlanePrepare(&plane,d,w,h,k==5 ? 0 : 0x12345678u));
            if (k==6 || k==7) CHECK(plane.input==prior);
            views[0]=plane.input; views[1]=plane.output;
            for (unsigned i=0;i<2;i++) {
                buffers[i]=views[i].buffer;
                [set addAllocation:buffers[i]];
                [table setTexture:views[i].gpuResourceID atIndex:i];
            }
        } else for (unsigned i=0;i<2;i++) {
            MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA32Uint
                width:w height:h mipmapped:NO];
            desc.storageMode=MTLStorageModeShared;
            desc.usage=i ? MTLTextureUsageShaderWrite : MTLTextureUsageShaderRead;
            id<MTLBuffer> prior=buffers[i];
            views[i]=g3TransferView(d,desc,&buffers[i],row);
            CHECK(views[i] && views[i].buffer==buffers[i] && views[i].bufferBytesPerRow==row);
            CHECK(buffers[i].length>=row*h && buffers[i].length<=16*1024*1024);
            if (k>=2) CHECK(prior==buffers[i]);
            [set addAllocation:buffers[i]];
            [table setTexture:views[i].gpuResourceID atIndex:i];
        }
        CHECK(buffers[0]!=buffers[1]);
        uint32_t *src=buffers[0].contents,*dst=buffers[1].contents;
        if (!flat) for (unsigned j=0;j<w*h*4;j++) src[j]=j*2654435761u+k;
        memset(dst,0xcc,buffers[1].length);
        [set commit];
        [cb beginCommandBufferWithAllocator:allocator];
        [cb useResidencySet:set];
        id<MTL4ComputeCommandEncoder> e=[cb computeCommandEncoder];
        CHECK(e);
        [e setComputePipelineState:p];
        [e setArgumentTable:table];
        [e dispatchThreadgroups:MTLSizeMake(w/8,h/8,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
        [e endEncoding];
        [cb endCommandBuffer];
        id<MTL4CommandBuffer> batch[]={cb};
        [q commit:batch count:1];
        [q signalEvent:done value:k+1];
        CHECK([done waitUntilSignaledValue:k+1 timeoutMS:5000]);
        CHECK(!memcmp(src,dst,row*h));
        if (flat) {
            CHECK(dst[0]==(k==5 ? 0 : 0x12345678u));
            MTLRegion full=MTLRegionMake2D(0,0,w,h);
            MTLRegion clipped=MTLRegionMake2D(7,140,w-107,h-140);
            CHECK(g3TransferPlaneMatches(&plane,full));
            CHECK(!g3TransferPlaneMatches(&plane,MTLRegionMake2D(0,1,w,h)));
            dst[w*h-1]^=1;
            dst[w*140+6]^=1;
            CHECK(!g3TransferPlaneMatches(&plane,full));
            CHECK(g3TransferPlaneMatches(&plane,clipped));
            dst[w*(h-1)+w-101]^=1;
            CHECK(!g3TransferPlaneMatches(&plane,clipped));
            uint32_t found=0;
            [views[1] getBytes:&found bytesPerRow:4 fromRegion:MTLRegionMake2D(w-101,h-1,1,1) mipmapLevel:0];
            CHECK(found==(plane.pixel^1));
            continue;
        }
        for (NSUInteger j=w*h*4;j<buffers[1].length/4;j++) CHECK(dst[j]==0xccccccccu);
    }
    return 0;
} }
