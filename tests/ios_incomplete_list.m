// SPDX-License-Identifier: GPL-2.0-or-later
// Native Metal 4: detect non-rasterizing draws that could elide vertex effects.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include "BindingPlan.h"

#define REQUIRE(c) do { if (!(c)) { fprintf(stderr, "failed at %d: %s\n",__LINE__,#c); return 1; } } while(0)
int main(void) {
    @autoreleasepool {
        const NSUInteger w=16,h=12;
        uint16_t seed[16*12*2],pixels[16*12*2];
        for (unsigned i=0;i<sizeof(seed)/sizeof(*seed);++i)
            seed[i]=0x3400u+(i&0x1ffu);
        id<MTLDevice> dev=MTLCreateSystemDefaultDevice();
        NSError *err=nil;
        NSString *msl=@"#include <metal_stdlib>\n"
          "using namespace metal;\n"
          "vertex float4 v(uint iid [[vertex_id]], device atomic_uint *seen [[buffer(0)]]) {\n"
          "  const float2 p[3]={{-1,-1},{3,-1},{-1,3}}; atomic_fetch_or_explicit(seen,1u<<iid,memory_order_relaxed); return float4(p[iid],0,1); }\n"
          "vertex float4 pure(uint iid [[vertex_id]], constant uint *source [[buffer(0)]]) {\n"
          " const float2 p[3]={{-1,-1},{3,-1},{-1,3}}; return float4(p[iid]*(source[0]==0 ? 1.0f : -1.0f),0,1); }\n"
          "fragment half2 f() {return half2(0.75h,1.0h);}";
        id<MTLLibrary> lib=[dev newLibraryWithSource:msl options:nil error:&err];
        if (!lib) NSLog(@"%@",err);
        REQUIRE(lib);
        id<MTL4Compiler> compiler=[dev newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&err];
        MTL4LibraryFunctionDescriptor *vs=[MTL4LibraryFunctionDescriptor new], *fs=[MTL4LibraryFunctionDescriptor new];
        vs.library=fs.library=lib; vs.name=@"v"; fs.name=@"f";
        MTL4RenderPipelineDescriptor *p=[MTL4RenderPipelineDescriptor new];
        p.vertexFunctionDescriptor=vs; p.fragmentFunctionDescriptor=fs;
        p.colorAttachments[0].pixelFormat=MTLPixelFormatRG16Float;
        MTL4PipelineOptions *options=[MTL4PipelineOptions new];
        options.shaderReflection=MTL4ShaderReflectionBindingInfo;
        p.options=options;
        id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:p compilerTaskOptions:nil error:&err];
        if (!pipeline) NSLog(@"%@",err);
        REQUIRE(pipeline && pipeline.reflection);
        REQUIRE(!g3IncompleteVertexReadOnly(nil));
        REQUIRE(!g3IncompleteVertexReadOnly(pipeline.reflection));
        vs.name=@"pure";
        p.vertexFunctionDescriptor=vs;
        id<MTLRenderPipelineState> pure=[compiler newRenderPipelineStateWithDescriptor:p compilerTaskOptions:nil error:&err];
        REQUIRE(pure && g3IncompleteVertexReadOnly(pure.reflection));
        puts("actual PSO vertex reflection: nil and writable reject, read-only accepts");
        id<MTL4CommandQueue> queue=[dev newMTL4CommandQueue];
        for (unsigned n=1;n<=3;n++) {
            MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRG16Float
                                                                                         width:w height:h mipmapped:NO];
            td.storageMode=MTLStorageModeShared; td.usage=MTLTextureUsageRenderTarget;
            id<MTLTexture> output=[dev newTextureWithDescriptor:td];
            MTLRegion region=MTLRegionMake2D(0,0,w,h);
            [output replaceRegion:region mipmapLevel:0 withBytes:seed bytesPerRow:w*4];
            id<MTL4CommandAllocator> allocator=[dev newCommandAllocator];
            id<MTL4CommandBuffer> cb=[dev newCommandBuffer];
            id<MTLSharedEvent> marker=[dev newSharedEvent];
            id<MTLResidencySet> residency=[dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&err];
            REQUIRE(output && allocator && cb && marker && residency && queue);
            id<MTLBuffer> receipt=[dev newBufferWithLength:4 options:MTLResourceStorageModeShared];
            MTL4ArgumentTableDescriptor *tableDescriptor=[MTL4ArgumentTableDescriptor new];
            tableDescriptor.maxBufferBindCount=1;
            id<MTL4ArgumentTable> table=[dev newArgumentTableWithDescriptor:tableDescriptor error:&err];
            REQUIRE(table && receipt);
            *(uint32_t *)receipt.contents=0;
            [table setAddress:receipt.gpuAddress atIndex:0];
            [residency addAllocation:output]; [residency addAllocation:receipt]; [residency commit];
            [cb beginCommandBufferWithAllocator:allocator]; [cb useResidencySet:residency];
            MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
            pass.colorAttachments[0].texture=output;
            pass.colorAttachments[0].loadAction=MTLLoadActionLoad;
            pass.colorAttachments[0].storeAction=MTLStoreActionStore;
            id<MTL4RenderCommandEncoder> enc=[cb renderCommandEncoderWithDescriptor:pass];
            REQUIRE(enc);
            [enc setRenderPipelineState:pipeline];
            [enc setArgumentTable:table atStages:MTLRenderStageVertex];
            [enc setViewport:(MTLViewport){0,0,w,h,0,1}];
            [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:n instanceCount:1 baseInstance:0];
            [enc endEncoding]; [cb endCommandBuffer];
            id<MTL4CommandBuffer> batch[]={cb};
            [queue commit:batch count:1]; [queue signalEvent:marker value:1];
            REQUIRE([marker waitUntilSignaledValue:1 timeoutMS:5000]);
            [output getBytes:pixels bytesPerRow:w*4 fromRegion:region mipmapLevel:0];
            unsigned changed=0;
            for (unsigned i=0;i<w*h;i++) if (memcmp(seed+2*i,pixels+2*i,4)) ++changed;
            printf("%s vertices=%u exact pixel changes=%u/%lu\n",dev.name.UTF8String,n,changed,(unsigned long)(w*h));
            printf("synthetic vertex atomic observation vertices=%u receipt=0x%x expected-visible=0x%x\n",
                   n,*(uint32_t *)receipt.contents,(1u<<n)-1);
            REQUIRE(n<3 ? changed==0 : changed==w*h);
            uint32_t actual=*(uint32_t *)receipt.contents, possible=(1u<<n)-1;
            REQUIRE((actual&~possible)==0 && (n<3 || actual==possible));
        }
    }
    return 0;
}
