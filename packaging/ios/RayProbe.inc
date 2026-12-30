// SPDX-License-Identifier: GPL-2.0-or-later
// Diagnostic replay only. Original tables, vertices, samplers, loads and E42 blend.
#if defined(G3_HOST_EOP_PROBE)
#include "VertexInput.h"
static const uint64_t rayFilter=0xf69be37a6077859aULL,rayRadial=0x6bd6064f26080ea8ULL;
static const uint64_t rayComposite=0x2d5c1472b60ec3ccULL;
static id<MTLLibrary> rayLibrary;
static unsigned rayStep,rayChecked;
static uint64_t rayLast;
static BOOL rayValidate(void) {
    return rayChecked<20 && g3WorkerIngressJob()>=3800 && g3WorkerIngressJob()>=rayLast+11 && getenv("G3_RAY_CHECK")!=NULL;
}
static uint64_t rayJob;
static id<MTLTexture> rayPrevious,rayOutput,rayExpected;

static void rayRequire(BOOL ok,int line) {
    if (!ok) {
        fprintf(stderr,"G3 ray probe rejected job=%llu step=%u line=%d\n",rayJob,rayStep,line);
        abort();
    }
}
#define RAY_CHECK(x) rayRequire(!!(x),__LINE__)

static id<MTLTexture> rayClone(G3Pass *batch,id<MTLTexture> t) {
    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:t.pixelFormat
                    width:t.width height:t.height mipmapped:NO];
    d.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget|MTLTextureUsagePixelFormatView;
    d.storageMode=MTLStorageModePrivate;
    id<MTLTexture> dst=[t.device newTextureWithDescriptor:d];
    RAY_CHECK(dst);
    [batch.set addAllocation:dst];
    [batch.objects addObject:dst];
    id<MTL4ComputeCommandEncoder> e=[batch.commands computeCommandEncoder];
    RAY_CHECK(e);
    orderedCompute(e);
    [e copyFromTexture:t sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
            sourceSize:MTLSizeMake(t.width,t.height,1) toTexture:dst destinationSlice:0
            destinationLevel:0 destinationOrigin:MTLOriginMake(0,0,0)];
    [e endEncoding];
    return dst;
}

// Repeat the original quad in an isolated target. Feed only the previous
// candidate output into this chain, including the full-resolution composite.
// A fresh copy preserves the untouched alpha, scissor and blend destination.
static void rayMirror(G3Pass *batch,const G3Draw *draw,id<MTLRenderPipelineState> alt,
                      id<MTLDepthStencilState> depthState,const float *vp,BOOL symmetric,G3DrawOffsets offsets) {
    id<MTLTexture> target=batch.targetView;
    id<MTL4ArgumentTable> v=g_vt,f=g_ft;
    id<MTL4CommandBuffer> commands=batch.commands;
    NSMutableArray *objects=batch.objects;
    id<MTLResidencySet> set=batch.set;
    if (!rayStep) { rayJob=g3WorkerIngressJob(); rayStep=36; }
    ++rayStep;
    RAY_CHECK(rayJob==g3WorkerIngressJob() && rayStep<=42);
    RAY_CHECK(draw->ps==(rayStep<=38 ? rayFilter : rayStep<=41 ? rayRadial : rayComposite));
    RAY_CHECK(draw->instances==1 && draw->index_count==4 && target.sampleCount==1 &&
              target.width==(rayStep==42 ? 1280 : 640) && target.height==(rayStep==42 ? 720 : 360) &&
              target.pixelFormat==(rayStep==42 ? MTLPixelFormatBGRA8Unorm : MTLPixelFormatBGRA8Unorm_sRGB));
    id<MTLTexture> src=g3Tables[1].textureOwners[0];
    RAY_CHECK(src.pixelFormat==MTLPixelFormatBGRA8Unorm && src.width==640 && src.height==360);
    if (rayPrevious) {
        RAY_CHECK((src.parentTexture ?: src)==rayExpected);
        id<MTLTexture> view=[rayPrevious newTextureViewWithPixelFormat:src.pixelFormat textureType:MTLTextureType2D
            levels:NSMakeRange(0,1) slices:NSMakeRange(0,1) swizzle:src.swizzle];
        RAY_CHECK(view);
        [objects addObjectsFromArray:@[rayPrevious,view]];
        [set addAllocation:rayPrevious];
        [f setTexture:view.gpuResourceID atIndex:0];
    }
    rayExpected=target;
    rayOutput=rayClone(batch,target);
    MTL4RenderPassDescriptor *mirror=[MTL4RenderPassDescriptor new];
    mirror.colorAttachments[0].texture=rayOutput;
    mirror.colorAttachments[0].loadAction=MTLLoadActionLoad;
    mirror.colorAttachments[0].storeAction=MTLStoreActionStore;
    id<MTL4RenderCommandEncoder> en=[commands renderCommandEncoderWithDescriptor:mirror];
    RAY_CHECK(en);
    g3OrderDraw(en,YES);
    [en setArgumentTable:v atStages:MTLRenderStageVertex];
    [en setArgumentTable:f atStages:MTLRenderStageFragment];
    RAY_CHECK(alt);
    [objects addObject:alt];
    RAY_CHECK(g3ApplyDraw(en,alt,depthState,draw,vp,symmetric,batch.base,batch->logicalColor));
    MTLPrimitiveType prim=draw->strip ? MTLPrimitiveTypeTriangleStrip : MTLPrimitiveTypeTriangle;
    [en drawPrimitives:prim vertexStart:offsets.vertex vertexCount:draw->index_count
         instanceCount:1 baseInstance:offsets.instance];
    [en endEncoding];
    [f setTexture:src.gpuResourceID atIndex:0];
    g_ed.ok=0;
    g_enc_pso=nil;
    g_enc_dss=nil;
}

static void rayCompare(G3MetalReplay *r,G3Pass *batch) {
    id<MTLTexture> t=batch.targetView;
    RAY_CHECK(batch.draws==1 && rayExpected==t);
    NSUInteger n=t.width*t.height;
    id<MTLBuffer> b=[t.device newBufferWithLength:8*n options:MTLResourceStorageModeShared];
    RAY_CHECK(b);
    [batch.set addAllocation:b];
    [batch.objects addObject:b];
    id<MTL4ComputeCommandEncoder> e=[batch.commands computeCommandEncoder];
    RAY_CHECK(e);
    orderedCompute(e);
    for(unsigned i=0;i<2;i++)
        [e copyFromTexture:i ? rayOutput : t sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
            sourceSize:MTLSizeMake(t.width,t.height,1) toBuffer:b destinationOffset:4*n*i
            destinationBytesPerRow:4*t.width destinationBytesPerImage:4*n];
    [e endEncoding];
    const uint64_t job=rayJob;
    const unsigned step=rayStep;
    [r onHorReadback:^{
        const uint8_t *p=b.contents,*q=p+4*n;
        unsigned changed=0,peak=0,black=0,grey=0;
        for(unsigned i=0;i<n;i++,p+=4,q+=4) {
            changed+=memcmp(p,q,4)!=0;
            for(unsigned j=0;j<4;j++) {
                unsigned diff=abs(p[j]-q[j]);
                peak=MAX(peak,diff);
            }
            black+=!(p[0]|p[1]|p[2]);
            grey+=p[0]==p[1] && p[1]==p[2];
        }
        fprintf(stderr,"G3 ray check job=%llu step=%u pixels=%lu changed=%u peak=%u black=%u grey=%u\n",
                job,step,n,changed,peak,black,grey);
        RAY_CHECK(!changed);
    }];
    rayPrevious=step==42 ? nil : rayOutput;
    rayOutput=nil;
    if (step==42) { rayStep=0; rayExpected=nil; ++rayChecked; rayLast=rayJob; }
}
#endif
