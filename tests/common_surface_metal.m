// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import "CommonColorLoad.h"
#import "QueueOrder.h"
#import "GPUTextureStorage.h"

#define CHECK(expr) do { if (!(expr)) { fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); return NO; } } while(0)

typedef struct { BOOL initialized, blend, depth; unsigned width, clip, vertices; BOOL legacy, preserve; } Case;

static MTL4LibraryFunctionDescriptor * function(id<MTLLibrary> lib,NSString *name) {
    MTL4LibraryFunctionDescriptor *fn=[MTL4LibraryFunctionDescriptor new];
    fn.library=lib; fn.name=name; return fn;
}
static BOOL realCase(id<MTLDevice> d,id<MTLLibrary> lib,Case c,const uint8_t (*expected)[4],MTLStorageMode storage) {
    enum { Width=5,Height=3,Pitch=256 };
    NSError *err=nil;
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:Width height:Height mipmapped:NO];
    desc.storageMode=storage; desc.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead;
    id<MTLTexture> target=[d newTextureWithDescriptor:desc];
    desc.pixelFormat=MTLPixelFormatDepth32Float; desc.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> depth=c.depth ? [d newTextureWithDescriptor:desc] : nil;
    id<MTL4Compiler> compiler=[d newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&err];
    MTL4RenderPipelineDescriptor *rd=[MTL4RenderPipelineDescriptor new];
    rd.vertexFunctionDescriptor=function(lib,@"v");
    rd.fragmentFunctionDescriptor=function(lib,c.blend?@"halfRed":@"red");
    rd.colorAttachments[0].pixelFormat=MTLPixelFormatBGRA8Unorm;
    if (c.blend) {
        rd.colorAttachments[0].blendingState=MTL4BlendStateEnabled;
        rd.colorAttachments[0].sourceRGBBlendFactor=MTLBlendFactorSourceAlpha;
        rd.colorAttachments[0].destinationRGBBlendFactor=MTLBlendFactorOneMinusSourceAlpha;
        rd.colorAttachments[0].sourceAlphaBlendFactor=MTLBlendFactorOne;
        rd.colorAttachments[0].destinationAlphaBlendFactor=MTLBlendFactorZero;
    }
    id<MTLRenderPipelineState> pipeline=[compiler newRenderPipelineStateWithDescriptor:rd compilerTaskOptions:nil error:&err];
    if (!pipeline && err) NSLog(@"Pipeline: %@",err);
    id<MTL4CommandQueue> queue=[d newMTL4CommandQueue];
    id<MTL4CommandBuffer> cmd=[d newCommandBuffer];
    id<MTL4CommandAllocator> allocator=[d newCommandAllocator];
    id<MTLResidencySet> resident=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&err];
    id<MTLBuffer> bytes=[d newBufferWithLength:Pitch*Height options:MTLResourceStorageModeShared];
    CHECK(target && (!c.depth || depth) && pipeline && queue && cmd && allocator && resident && bytes);
    [resident addAllocation:target]; if(depth) [resident addAllocation:depth];
    [resident addAllocation:bytes]; [resident commit];
    [cmd beginCommandBufferWithAllocator:allocator]; [cmd useResidencySet:resident];
    MTL4RenderPassDescriptor *p=[MTL4RenderPassDescriptor new];
    p.colorAttachments[0].texture=target; p.colorAttachments[0].storeAction=MTLStoreActionStore;
    if (c.initialized) {
        p.colorAttachments[0].clearColor=MTLClearColorMake(0,1,0,1); p.colorAttachments[0].loadAction=MTLLoadActionClear;
        id<MTL4RenderCommandEncoder> init=[cmd renderCommandEncoderWithDescriptor:p]; CHECK(init);
        orderedRender(init); [init endEncoding];
    }
    if (c.legacy) g3LegacyColorLoad(p.colorAttachments[0],c.preserve);
    else g3CommonColorLoad(p.colorAttachments[0],c.initialized);
    if (depth) {
        p.depthAttachment.texture=depth; p.depthAttachment.loadAction=MTLLoadActionClear;
        p.depthAttachment.clearDepth=0;
    }
    id<MTL4RenderCommandEncoder> enc=[cmd renderCommandEncoderWithDescriptor:p]; CHECK(enc);
    orderedRender(enc); [enc setRenderPipelineState:pipeline];
    if (depth) {
        MTLDepthStencilDescriptor *ds=[MTLDepthStencilDescriptor new]; ds.depthCompareFunction=MTLCompareFunctionLess;
        [enc setDepthStencilState:[d newDepthStencilStateWithDescriptor:ds]];
    }
    [enc setViewport:(MTLViewport){0,0,c.width,Height,0,1}];
    if (c.clip) [enc setScissorRect:(MTLScissorRect){0,0,c.clip,Height}];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:c.vertices]; [enc endEncoding];
    if (storage==MTLStorageModePrivate) {
        id<MTL4ComputeCommandEncoder> copy=[cmd computeCommandEncoder]; CHECK(copy);
        orderedCompute(copy);
        [copy copyFromTexture:target sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                    sourceSize:MTLSizeMake(Width,Height,1) toBuffer:bytes destinationOffset:0
                    destinationBytesPerRow:Pitch destinationBytesPerImage:Pitch*Height];
        [copy endEncoding];
    }
    [cmd endCommandBuffer];
    id<MTL4CommandBuffer> batch[]={cmd};
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block NSError *failed=nil;
    MTL4CommitOptions *opt=[MTL4CommitOptions new];
    [opt addFeedbackHandler:^(id<MTL4CommitFeedback> fb){ failed=fb.error; dispatch_semaphore_signal(done); }];
    [queue commit:batch count:1 options:opt];
    CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    if(failed) NSLog(@"GPU error: %@",failed);
    CHECK(!failed);
    if (storage==MTLStorageModeShared)
        [target getBytes:bytes.contents bytesPerRow:Pitch fromRegion:MTLRegionMake2D(0,0,Width,Height) mipmapLevel:0];
    for (unsigned y=0;y<Height;y++) for (unsigned x=0;x<Width;x++) {
        const uint8_t *got=(const uint8_t *)bytes.contents+y*Pitch+x*4;
        for (unsigned k=0;k<4;k++) CHECK(abs(got[k]-expected[x][k])<=(c.blend?1:0));
    }
    return YES;
}

int main(void) { @autoreleasepool {
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (![d supportsFamily:MTLGPUFamilyMetal4]) return 77;
    NSString *code=@"#include <metal_stdlib>\nusing namespace metal;\n"
        @"vertex float4 v(uint i [[vertex_id]]) { const float2 p[3]={float2(-1,-1),float2(3,-1),float2(-1,3)}; return float4(p[i],0.5,1); }\n"
        @"fragment float4 red() {return float4(1,0,0,1); }\n"
        @"fragment float4 halfRed() {return float4(1,0,0,0.5); }";
    NSError *err=nil;
    id<MTLLibrary> lib=[d newLibraryWithSource:code options:nil error:&err];
    if (!lib) { NSLog(@"Fixture shader: %@",err); return 1; }
#define R {0,0,255,255}
#define G {0,255,0,255}
#define Z {0,0,0,0}
#define B {0,128,128,128}
#define M {255,0,255,255}
    const uint8_t full[5][4]={R,R,R,R,R}, fresh[5][4]={R,R,Z,Z,Z}, clip[5][4]={R,R,G,G,G},
        preserved[5][4]={G,G,G,G,G}, blended[5][4]={B,B,G,G,G},
        legacyFresh[5][4]={R,R,M,M,M}, legacyRejected[5][4]={M,M,M,M,M};
    if (g3GPUTextureStorage(NULL)!=MTLStorageModeShared || g3GPUTextureStorage("0")!=MTLStorageModeShared ||
        g3GPUTextureStorage("yes")!=MTLStorageModeShared || g3GPUTextureStorage("01")!=MTLStorageModeShared ||
        g3GPUTextureStorage("1")!=MTLStorageModePrivate) return 1;
    const MTLStorageMode modes[]={g3GPUTextureStorage(NULL),g3GPUTextureStorage("1")};
    for (unsigned i=0;i<2;i++) {
      MTLStorageMode storage=modes[i];
      if (!(realCase(d,lib,(Case){YES,NO,NO,5,0,3,NO,NO},full,storage) &&
          realCase(d,lib,(Case){NO,NO,NO,5,2,3,NO,NO},fresh,storage) &&
          realCase(d,lib,(Case){YES,NO,NO,5,2,3,NO,NO},clip,storage) &&
          realCase(d,lib,(Case){YES,NO,NO,2,0,3,NO,NO},clip,storage) &&
          realCase(d,lib,(Case){YES,YES,NO,5,2,3,NO,NO},blended,storage) &&
          realCase(d,lib,(Case){YES,NO,YES,5,0,3,NO,NO},preserved,storage) &&
          realCase(d,lib,(Case){YES,NO,NO,5,0,2,NO,NO},preserved,storage) &&
          realCase(d,lib,(Case){NO,NO,NO,5,2,3,YES,NO},legacyFresh,storage) &&
          realCase(d,lib,(Case){YES,NO,NO,5,2,3,YES,YES},clip,storage) &&
          realCase(d,lib,(Case){YES,NO,YES,5,0,3,YES,NO},legacyRejected,storage) &&
          realCase(d,lib,(Case){YES,NO,NO,5,0,2,YES,YES},preserved,storage))) return 1;
    }
    puts("PASS full, uninitialized and preserved scissor, viewport, blend, depth rejection, two vertices; legacy clear/preserve; exact shared direct and private staged BGRA");
    return 0;
} }
