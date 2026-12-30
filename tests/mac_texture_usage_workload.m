// SPDX-License-Identifier: GPL-2.0-or-later
// Same-binary native Metal 4 control. No game resources, window or screenshots.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "QueueOrder.h"
#if __has_include("TextureUsage.h")
#import "TextureUsage.h"
#define G3_PRODUCTION_USAGE 1
#else
#define G3_PRODUCTION_USAGE 0
#endif
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { W=1280,H=720, PASSES=4, DRAWS=8, INSTANCES=24, SLOTS=3 };
static const MTLPixelFormat linearFormat=MTLPixelFormatBGRA8Unorm;
static const MTLPixelFormat srgbFormat=MTLPixelFormatBGRA8Unorm_sRGB;
static void need(BOOL ok,NSString *message) {
    if (!ok) { fprintf(stderr,"%s\n",message.UTF8String); exit(2); }
}

@interface G3Targets : NSObject
@property (nonatomic,strong) NSArray<id<MTLTexture>> *roots, *linear, *srgb, *resolve, *swizzled;
@property (nonatomic,strong) id<MTLBuffer> output;
@property (nonatomic,strong) id<MTLResidencySet> residency;
@property (nonatomic,strong) id<MTL4ArgumentTable> postTable, verifyTable;
@end
@implementation G3Targets
@end

@interface G3Workload : NSObject
@property (nonatomic,strong) id<MTLDevice> device;
@property (nonatomic,strong) id<MTL4CommandQueue> queue;
@property (nonatomic,strong) id<MTL4CommandAllocator> allocator;
@property (nonatomic,strong) id<MTL4CommandBuffer> cmd;
@property (nonatomic,strong) NSArray<id<MTLRenderPipelineState>> *render;
@property (nonatomic,strong) id<MTLComputePipelineState> post, verify;
@property (nonatomic) NSUInteger samples;
@end
@implementation G3Workload
@end

static MTL4LibraryFunctionDescriptor *function(id<MTLLibrary> library,NSString *entry) {
    MTL4LibraryFunctionDescriptor *f=[MTL4LibraryFunctionDescriptor new];
    f.library=library; f.name=entry;
    return f;
}

static id<MTLComputePipelineState> compute(id<MTL4Compiler> c,id<MTLLibrary> lib,NSString *entry) {
    MTL4ComputePipelineDescriptor *p=[MTL4ComputePipelineDescriptor new];
    p.computeFunctionDescriptor=function(lib,entry);
    NSError *error=nil;
    id<MTLComputePipelineState> state=[c newComputePipelineStateWithDescriptor:p compilerTaskOptions:nil error:&error];
    need(state!=nil,[NSString stringWithFormat:@"compile %@: %@",entry,error]);
    return state;
}

static G3Workload *workload(id<MTLDevice> d,id<MTLLibrary> lib,NSUInteger samples) {
    G3Workload *w=[G3Workload new];
    w.device=d; w.samples=samples;
    w.queue=[d newMTL4CommandQueue]; w.allocator=[d newCommandAllocator]; w.cmd=[d newCommandBuffer];
    NSError *error=nil;
    id<MTL4Compiler> c=[d newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    need(w.queue && w.allocator && w.cmd && c,[NSString stringWithFormat:@"Metal 4 setup: %@",error]);
    NSMutableArray *psos=[NSMutableArray new];
    for (unsigned i=0;i<2;i++) {
        MTL4RenderPipelineDescriptor *p=[MTL4RenderPipelineDescriptor new];
        p.vertexFunctionDescriptor=function(lib,@"mesh");
        p.fragmentFunctionDescriptor=function(lib,samples==2 ? @"rasterMS" : @"raster1");
        p.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
        p.rasterSampleCount=samples;
        for (unsigned j=0;j<2;j++) {
            MTL4RenderPipelineColorAttachmentDescriptor *a=p.colorAttachments[j];
            a.pixelFormat=i ? linearFormat : srgbFormat;
            a.blendingState=MTL4BlendStateEnabled;
            a.sourceRGBBlendFactor=MTLBlendFactorSourceAlpha;
            a.destinationRGBBlendFactor=MTLBlendFactorOneMinusSourceAlpha;
            a.sourceAlphaBlendFactor=MTLBlendFactorOne;
            a.destinationAlphaBlendFactor=MTLBlendFactorZero;
        }
        id<MTLRenderPipelineState> pso=[c newRenderPipelineStateWithDescriptor:p compilerTaskOptions:nil error:&error];
        need(pso!=nil,[NSString stringWithFormat:@"compile render pipeline: %@",error]);
        [psos addObject:pso];
    }
    w.render=psos;
    w.post=compute(c,lib,@"postRead");
    w.verify=compute(c,lib,samples==2 ? @"verifyMS" : @"verify1");
    return w;
}

static id<MTLTexture> makeTexture(G3Workload *w,MTLPixelFormat format,NSUInteger samples,BOOL modeB) {
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:W height:H mipmapped:NO];
    d.storageMode=MTLStorageModePrivate;
    d.textureType=samples>1 ? MTLTextureType2DMultisample : MTLTextureType2D;
    d.sampleCount=samples;
    d.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
#if G3_PRODUCTION_USAGE
    d.usage=g3TextureUsageForSurface(modeB ? G3TextureExactColor : G3TextureLegacy,
                                    [w.device supportsFamily:MTLGPUFamilyApple5],d,NO);
#else
    if (modeB) d.usage&=~MTLTextureUsagePixelFormatView;
#endif
    MTLTextureUsage expected=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead|
                             (modeB ? 0 : MTLTextureUsagePixelFormatView);
    id<MTLTexture> t=[w.device newTextureWithDescriptor:d];
    need(t && t.usage==expected && t.pixelFormat==format && t.storageMode==MTLStorageModePrivate &&
         t.width==W && t.height==H && t.sampleCount==samples && t.textureType==d.textureType &&
         !t.parentTexture && !t.buffer && t.mipmapLevelCount==1 && t.arrayLength==1,@"incorrect created texture");
    return t;
}

static id<MTLTexture> view(id<MTLTexture> parent,MTLPixelFormat format,BOOL swap) {
    id<MTLTexture> t;
    if (swap) {
        t=[parent newTextureViewWithPixelFormat:format textureType:parent.textureType
          levels:NSMakeRange(0,1) slices:NSMakeRange(0,1)
          swizzle:MTLTextureSwizzleChannelsMake(MTLTextureSwizzleBlue,MTLTextureSwizzleGreen,
                                                MTLTextureSwizzleRed,MTLTextureSwizzleAlpha)];
    } else if (parent.pixelFormat==format) {
        return parent;
    } else t=[parent newTextureViewWithPixelFormat:format];
    // A component-swizzled view is read-side only: Metal drops RenderTarget
    // while keeping any PFV provisioned by its owner. Test each exact mask.
    MTLTextureUsage viewUsage=swap ? parent.usage&~MTLTextureUsageRenderTarget : parent.usage;
    need(t && t.parentTexture==parent && t.width==W && t.height==H && t.usage==viewUsage &&
         t.storageMode==parent.storageMode && t.sampleCount==parent.sampleCount &&
         t.textureType==parent.textureType && t.pixelFormat==format && !t.parentRelativeLevel &&
         !t.parentRelativeSlice,[NSString stringWithFormat:
        @"bad linear/sRGB/swap view: swap=%u parent=%u created=%u extent=%lux%lu usage=%lu/%lu storage=%lu/%lu samples=%lu/%lu type=%lu/%lu format=%lu/%lu mip=%lu slice=%lu",
        (unsigned)swap,(unsigned)(t.parentTexture==parent),(unsigned)(t!=nil),(unsigned long)t.width,
        (unsigned long)t.height,(unsigned long)t.usage,(unsigned long)parent.usage,
        (unsigned long)t.storageMode,(unsigned long)parent.storageMode,(unsigned long)t.sampleCount,
        (unsigned long)parent.sampleCount,(unsigned long)t.textureType,(unsigned long)parent.textureType,
        (unsigned long)t.pixelFormat,(unsigned long)format,(unsigned long)t.parentRelativeLevel,
        (unsigned long)t.parentRelativeSlice]);
    return t;
}

static id<MTL4ArgumentTable> table(G3Workload *w,id<MTLBuffer> out,NSArray<id<MTLTexture>> *textures) {
    MTL4ArgumentTableDescriptor *d=[MTL4ArgumentTableDescriptor new];
    d.maxBufferBindCount=1; d.maxTextureBindCount=textures.count;
    NSError *error=nil;
    id<MTL4ArgumentTable> t=[w.device newArgumentTableWithDescriptor:d error:&error];
    need(t!=nil,[NSString stringWithFormat:@"argument table: %@",error]);
    [t setAddress:out.gpuAddress atIndex:0];
    for (NSUInteger i=0;i<textures.count;i++) [t setTexture:textures[i].gpuResourceID atIndex:i];
    return t;
}

static G3Targets *targets(G3Workload *w,BOOL modeB,BOOL verify) {
    G3Targets *t=[G3Targets new];
    t.roots=@[makeTexture(w,srgbFormat,w.samples,modeB), makeTexture(w,linearFormat,w.samples,modeB)];
    t.linear=@[view(t.roots[0],linearFormat,NO),view(t.roots[1],linearFormat,NO)];
    t.srgb=@[view(t.roots[0],srgbFormat,NO),view(t.roots[1],srgbFormat,NO)];
    t.resolve=w.samples==2 ? @[makeTexture(w,linearFormat,1,modeB),makeTexture(w,linearFormat,1,modeB)] : t.roots;
    t.swizzled=@[view(t.resolve[0],linearFormat,YES),view(t.resolve[1],linearFormat,YES)];
    NSUInteger length=verify ? W*H*(2*w.samples+2)*sizeof(uint32_t) : (W/2)*(H/2)*2*sizeof(uint32_t);
    t.output=[w.device newBufferWithLength:length options:MTLResourceStorageModeShared];
    NSError *error=nil;
    t.residency=[w.device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    need(t.output && t.residency,[NSString stringWithFormat:@"output and residency: %@",error]);
    [t.residency addAllocation:t.output];
    for (id<MTLTexture> r in t.roots) [t.residency addAllocation:r];
    if (w.samples==2) for (id<MTLTexture> r in t.resolve) [t.residency addAllocation:r];
    [t.residency commit];
    if (verify) t.verifyTable=table(w,t.output,[t.linear arrayByAddingObjectsFromArray:t.swizzled]);
    else t.postTable=table(w,t.output,t.swizzled);
    return t;
}

static double frame(G3Workload *w,G3Targets *t,BOOL verify,BOOL dropLoad) {
    // Same descriptor shape, PSO instances, geometry, ordering and readback
    // dispatch in A/B. dropLoad is a separate correctness-only negative control.
    [w.allocator reset];
    [w.cmd beginCommandBufferWithAllocator:w.allocator];
    [w.cmd useResidencySet:t.residency];
    for (unsigned pass=0;pass<PASSES;pass++) {
        MTL4RenderPassDescriptor *pd=[MTL4RenderPassDescriptor new];
        NSArray<id<MTLTexture>> *colors=(pass&1) ? t.linear : t.srgb;
        for (unsigned i=0;i<2;i++) {
            MTLRenderPassColorAttachmentDescriptor *a=pd.colorAttachments[i];
            a.texture=colors[i];
            a.loadAction=(!pass || (dropLoad && pass==PASSES-1)) ? MTLLoadActionClear : MTLLoadActionLoad;
            a.clearColor=i ? MTLClearColorMake(0.69,0.31,0.11,0.48) : MTLClearColorMake(0.16,0.29,0.51,0.71);
            if (w.samples==2 && pass==PASSES-1) {
                a.resolveTexture=t.resolve[i];
                a.storeAction=MTLStoreActionStoreAndMultisampleResolve;
            } else a.storeAction=MTLStoreActionStore;
        }
        id<MTL4RenderCommandEncoder> e=[w.cmd renderCommandEncoderWithDescriptor:pd];
        need(e!=nil,@"render encoder");
        orderedRender(e);
        if (pass==PASSES-1) [e setScissorRect:(MTLScissorRect){W/4,H/4,W/2,H/2}];
        [e setRenderPipelineState:w.render[pass&1]];
        for (unsigned d=0;d<DRAWS;d++)
            [e drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3 instanceCount:INSTANCES
                 baseInstance:INSTANCES*(d+DRAWS*pass)];
        [e endEncoding];
    }
    id<MTL4ComputeCommandEncoder> e=[w.cmd computeCommandEncoder];
    need(e!=nil,@"readback encoder");
    orderedCompute(e);
    [e setComputePipelineState:verify ? w.verify : w.post];
    [e setArgumentTable:verify ? t.verifyTable : t.postTable];
    [e dispatchThreads:MTLSizeMake(verify ? W : W/2,verify ? H : H/2,1)
        threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    [e endEncoding];
    [w.cmd endCommandBuffer];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    __block double start=0,end=0;
    __block NSError *failure=nil;
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> fb) {
        failure=fb.error; start=fb.GPUStartTime; end=fb.GPUEndTime;
        dispatch_semaphore_signal(done);
    }];
    id<MTL4CommandBuffer> list[]={w.cmd};
    [w.queue commit:list count:1 options:options];
    need(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,30*NSEC_PER_SEC))==0,@"GPU feedback timeout");
    need(!failure,[NSString stringWithFormat:@"GPU feedback error: %@",failure]);
    need(start>0 && end>start && isfinite(end-start),@"missing/invalid GPU timing");
    return (end-start)*1000;
}

static uint32_t swizzleRB(uint32_t rgba) {
    return (rgba&UINT32_C(0xff00ff00))|((rgba&255)<<16)|((rgba>>16)&255);
}

static void validateContents(const uint32_t *p,NSUInteger samples,unsigned *distinct0,unsigned *distinct1) {
    for (NSUInteger i=0;i<W*H;i++,p+=2*samples+2) for (unsigned j=0;j<2;j++) {
        if (samples==1) {
            need(swizzleRB(p[j])==p[j+2],@"1× post-read swizzle mismatch");
        } else {
            uint32_t a=swizzleRB(p[j]), b=swizzleRB(p[j+2]), r=p[j+4];
            if (a!=b) ++*(j ? distinct1 : distinct0);
            for (unsigned c=0;c<32;c+=8) {
                int sum=(int)((a>>c)&255)+(int)((b>>c)&255);
                need(abs(2*(int)((r>>c)&255)-sum)<=2,@"2× resolve differs from both stored samples");
            }
        }
    }
}

static void correctness(id<MTLDevice> d,id<MTLLibrary> lib) {
    for (NSUInteger s=1;s<=2;s++) @autoreleasepool {
        G3Workload *w=workload(d,lib,s);
        G3Targets *a=targets(w,NO,YES), *b=targets(w,YES,YES);
        frame(w,a,YES,NO); frame(w,b,YES,NO);
        need(a.output.length==b.output.length && memcmp(a.output.contents,b.output.contents,a.output.length)==0,
             @"A/B whole output differs");
        unsigned distinct0=0,distinct1=0;
        validateContents(b.output.contents,s,&distinct0,&distinct1);
        if (s==2) need(distinct0>1024 && distinct1>1024,@"collapsed or lost multisample coverage");
        frame(w,b,YES,YES);
        const uint32_t *left=a.output.contents,*right=b.output.contents;
        unsigned negative=0;
        for (NSUInteger n=0;n<a.output.length/sizeof(*left);n++) negative+=left[n]!=right[n];
        need(negative>1024,@"negative Load→Clear failed to change enough output");
        printf("{\"check\":\"pixels\",\"samples\":%lu,\"pixels\":%u,\"compared_words\":%lu,"
               "\"distinct_samples\":[%u,%u],\"negative_words\":%u}\n",
               (unsigned long)s,W*H,(unsigned long)(a.output.length/sizeof(*left)),distinct0,distinct1,negative);
    }
}

static void benchmark(id<MTLDevice> d,id<MTLLibrary> lib,unsigned warm,unsigned count,const char *pattern) {
    G3Workload *w=workload(d,lib,2);
    NSMutableArray<G3Targets *> *modes[2]={[NSMutableArray new],[NSMutableArray new]};
    for (unsigned mode=0;mode<2;mode++)
        for (unsigned i=0;i<SLOTS;i++) [modes[mode] addObject:targets(w,mode!=0,NO)];
    NSData *reference=nil;
    for (unsigned block=0;pattern[block];block++) {
        unsigned mode=pattern[block]=='B';
        G3Targets *t=nil;
        for (unsigned k=0;k<warm+count;k++) @autoreleasepool {
            t=modes[mode][k%SLOTS];
            double ms=frame(w,t,NO,NO);
            if (k>=warm)
                printf("{\"block\":%u,\"mode\":\"%c\",\"sample\":%u,\"gpu_ms\":%.6f}\n",
                       block,pattern[block],k-warm,ms);
        }
        NSData *current=[NSData dataWithBytes:t.output.contents length:t.output.length];
        if (!reference) reference=current;
        need([current isEqualToData:reference],@"benchmark post-read differs across A/B blocks");
        printf("{\"complete\":%u,\"mode\":\"%c\",\"warm\":%u,\"measured\":%u,"
               "\"post_words\":%lu,\"root_usage\":%lu,\"resolve_usage\":%lu}\n",
               block,pattern[block],warm,count,(unsigned long)(t.output.length/sizeof(uint32_t)),
               (unsigned long)t.roots[0].usage,(unsigned long)t.resolve[0].usage);
    }
}

static unsigned countArg(const char *s,unsigned cap) {
    need(s && *s && strspn(s,"0123456789")==strlen(s) && strlen(s)<=4,@"invalid count");
    unsigned n=(unsigned)strtoul(s,NULL,10);
    need(n>0 && n<=cap,@"count out of bounds");
    return n;
}

int main(int argc,const char **argv) { @autoreleasepool {
    setvbuf(stdout,NULL,_IOLBF,0);
    need(argc==3 || argc==6,@"usage: fixture metallib check | fixture metallib bench WARM COUNT ABBA|BAAB");
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (!d || ![d supportsFamily:MTLGPUFamilyMetal4] || ![d supportsFamily:MTLGPUFamilyApple5] ||
        ![d supportsTextureSampleCount:2]) {
        fputs("SKIP: Apple5/Metal4 native 2× unavailable\n",stderr);
        return 77;
    }
    NSError *error=nil;
    id<MTLLibrary> lib=[d newLibraryWithURL:[NSURL fileURLWithPath:@(argv[1])] error:&error];
    need(lib!=nil,[NSString stringWithFormat:@"precompiled test shader: %@",error]);
    printf("{\"workload\":\"mrt-load-store-swizzle-v1\",\"width\":%u,\"height\":%u,\"passes\":%u,"
           "\"draws\":%u,\"instances\":%u,\"slots\":%u,\"production_policy\":%s}\n",
           W,H,PASSES,PASSES*DRAWS,INSTANCES,SLOTS,G3_PRODUCTION_USAGE ? "true" : "false");
    if (argc==3 && !strcmp(argv[2],"check")) correctness(d,lib);
    else if (argc==6 && !strcmp(argv[2],"bench")) {
        need(!strcmp(argv[5],"ABBA") || !strcmp(argv[5],"BAAB"),@"expected a balanced block");
        benchmark(d,lib,countArg(argv[3],120),countArg(argv[4],240),argv[5]);
    } else need(NO,@"invalid operation");
    return 0;
} }
