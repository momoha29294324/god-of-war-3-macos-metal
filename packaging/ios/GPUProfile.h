// SPDX-License-Identifier: GPL-2.0-or-later
// Mac diagnostics only. GNM has one serial replay producer. A job (the CP
// submission), not a display tick, is the unit of the nxnative frame index.
#pragma once
static id<MTLDevice> g3ProfileDevice;
static id<MTLSharedEvent> g_ev;
static uint64_t g_fence;
static int g_seg_work;
#define g_dev g3ProfileDevice
#define MLOG(fmt,...) fprintf(stderr,"[dm] [nvn-mtl] " fmt "\n",##__VA_ARGS__)
// No NVN frame ledger. Keep its optional minimum filter on the measured
// span and encoder sum. Actual GPU feedback is reported by profileFrame.
#define mtl_gpu_ms(frame) 0.0
#include "third_party/nxnative/dm/gfx/nvn/gpuprof.inc"
#undef mtl_gpu_ms
#undef MLOG
#undef g_dev
#include "FrameGraph.inc"

// Start on the next whole GNM job after a real 720p/2x color+depth PSO
// was observed. No timestamp in the live encoder that triggered the probe.
static uint64_t g3TextureProbeFirst,g3TextureProbeLast;
static const void *g3TextureProbeEncoder;
static struct {
    uint64_t key,input,ps;
    unsigned begin,count,bytes,omitted,images;
} g3TextureProbeSpans[192];
static unsigned g3TextureProbeCount,g3TextureProbeDraws,g3TextureProbeDropped;
void g3TextureProbeArm(void) {
    if (!g3ProfileDevice || g3TextureProbeFirst || getenv("DM_NVN_GPUPROF")) return;
    g3TextureProbeFirst=atomic_load(&g_cur_frame)+1;
    g3TextureProbeLast=g3TextureProbeFirst+7;
    g_gp_f0=(long)g3TextureProbeFirst;
    g_gp_f1=(long)g3TextureProbeLast;
    g_gp_every=0;
    fprintf(stderr,"G3 texuse trigger next-jobs=%llu..%llu\n",g3TextureProbeFirst,g3TextureProbeLast);
}
BOOL g3TextureProbeWindow(void) {
    uint64_t j=atomic_load(&g_cur_frame);
    return g3TextureProbeFirst && j>=g3TextureProbeFirst && j<=g3TextureProbeLast;
}
static uint64_t g3TextureProbeMix(uint64_t a,uint64_t b) {
    return (a^b)*0x9e3779b97f4a7c15ull;
}
void g3TextureProbeBytes(G3TextureDrawProbe *draw,const void *data,size_t size) {
    // Bounded: hash private host bytes in place; never copy payload to logs.
    size_t n=MIN(size,MIN(1024u,4096u-draw->bytes));
    if (!data) n=0;
    if (n<size) ++draw->omitted;
    draw->input=g3TextureProbeMix(draw->input,size);
    if (n) {
        draw->input=g3TextureProbeMix(draw->input,nvn_hm_hash(data,(uint32_t)n));
        draw->bytes+=(unsigned)n;
    }
}
static void g3TextureProbeAttachment(const char *role,unsigned index,MTLRenderPassAttachmentDescriptor *a) {
    id<MTLTexture> view=a.texture,root=view;
    if (!view) return;
    NSUInteger level=a.level,slice=a.slice;
    while (root.parentTexture) {
        level+=root.parentRelativeLevel; slice+=root.parentRelativeSlice; root=root.parentTexture;
    }
    MTLResourceID base=root.gpuResourceID,v=view.gpuResourceID;
    uint64_t bid,vid;
    memcpy(&bid,&base,sizeof(bid)); memcpy(&vid,&v,sizeof(vid));
    fprintf(stderr,"G3 texuse attach F%llu e%d %s%u root=%llx view=%llx m=%lu s=%lu z=%lu pf=%lu use=%lu n=%lu load=%lu store=%lu resolve=%d\n",
            g_gp_frame,g_gp_cur,role,index,bid,vid,level,slice,a.depthPlane,(NSUInteger)view.pixelFormat,
            (NSUInteger)root.usage,view.sampleCount,(NSUInteger)a.loadAction,(NSUInteger)a.storeAction,a.resolveTexture!=nil);
}
void g3TextureProbeDraw(id encoder,G3TextureDrawProbe draw,uint64_t program) {
    if (g3TextureProbeEncoder!=(__bridge const void *)encoder) return;
    if (g3TextureProbeDropped) { ++g3TextureProbeDropped; ++g3TextureProbeDraws; return; }
    unsigned i=g3TextureProbeCount;
    if (!i || g3TextureProbeSpans[i-1].key!=draw.key) {
        if (i>=sizeof(g3TextureProbeSpans)/sizeof(*g3TextureProbeSpans)) {
            ++g3TextureProbeDropped; ++g3TextureProbeDraws; return;
        }
        g3TextureProbeSpans[i]=(__typeof__(g3TextureProbeSpans[0])){
            .key=draw.key,.ps=program,.begin=g3TextureProbeDraws};
        ++g3TextureProbeCount;
    } else --i;
    ++g3TextureProbeDraws;
    ++g3TextureProbeSpans[i].count;
    g3TextureProbeSpans[i].input=g3TextureProbeMix(g3TextureProbeSpans[i].input,draw.input);
    g3TextureProbeSpans[i].bytes+=draw.bytes;
    g3TextureProbeSpans[i].omitted+=draw.omitted;
    g3TextureProbeSpans[i].images+=draw.images;
}
void g3TextureProbeEnd(id encoder,G3Reason reason,unsigned draws,BOOL discardDepth) {
    if (g3TextureProbeEncoder!=(__bridge const void *)encoder) return;
    fprintf(stderr,"G3 texuse end F%llu e%d segment=%u reason=%u draws=%u dropped=%u depth_explicit_discard=%d\n",
            g_gp_frame,g_gp_cur,g_seg,reason,draws,g3TextureProbeDropped,discardDepth);
    for (unsigned i=0;i<g3TextureProbeCount;i++) {
        const __typeof__(g3TextureProbeSpans[0]) *s=&g3TextureProbeSpans[i];
        fprintf(stderr,"G3 texuse span F%llu e%d first=%u count=%u ps=%016llx key=%016llx input=%016llx bytes=%u limited=%u images_unread=%u\n",
                g_gp_frame,g_gp_cur,s->begin,s->count,s->ps,s->key,s->input,s->bytes,s->omitted,s->images);
    }
    g3TextureProbeEncoder=NULL;
}

void g3ProfileStart(id encoder, char kind, MTL4RenderPassDescriptor *desc) {
    if (!g3ProfileDevice) return;
    if (kind=='R') ++g_stat_pass;
    gp_begin(encoder,kind,desc);
    G3_GRAPH(g3GraphStart(kind,desc));
    id<MTLTexture> texture=desc.colorAttachments[0].texture;
    if (kind=='R' && g3TextureProbeWindow() && g_gp_cur>=0 &&
        texture.width==1280 && texture.height==720 && texture.sampleCount==2 &&
        (texture.pixelFormat==MTLPixelFormatBGRA8Unorm||texture.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB) &&
        desc.depthAttachment.texture) {
        g3TextureProbeEncoder=(__bridge const void *)encoder;
        g3TextureProbeCount=g3TextureProbeDraws=g3TextureProbeDropped=0;
        for (unsigned i=0;i<8;i++) g3TextureProbeAttachment("c",i,desc.colorAttachments[i]);
        g3TextureProbeAttachment("d",0,desc.depthAttachment);
        g3TextureProbeAttachment("s",0,desc.stencilAttachment);
    }
}
// Sideband labels use the exact job and encoder ordinal allocated by
// gp_begin. Never label a dropped encoder with the previous one's ordinal.
void g3ProfileProgram(id encoder,const char *op,uint64_t program,unsigned w,unsigned h,unsigned z) {
    if (!g3ProfileDevice || g_gp_cur<0 || g_gp_e!=(__bridge const void *)encoder) return;
    fprintf(stderr,"[gnm-program] F%llu %d %s %016llx %u %u %u\n",
            (unsigned long long)g_gp_frame,g_gp_cur,op,(unsigned long long)program,w,h,z);
}
void g3ProfileEnd(id encoder,unsigned draws,char kind) {
    if (!g3ProfileDevice) return;
    G3_GRAPH(fprintf(g3GraphFile,"end %d %u\n",g_gp_cur,draws));
    g_stat_draw+=draws;
    g_gp_disp+=kind=='C';
    g_gp_copies+=kind=='B';
    gp_end(encoder);
}

static void g3ProfileSeal(uint64_t fence) {
    if (!g3ProfileDevice) return;
    g_fence=fence;
    ++g_cur_frame;
#if defined(G3_HOST_EOP_PROBE)
    g3GraphBoundary(atomic_load(&g_cur_frame));
#endif
    // The original default range mode uses an NVN frame callback.
    // At a GNM job boundary use the same event path as periodic mode.
    long every=g_gp_every;
    if (!every) g_gp_every=1;
    gp_periodic_finish();
    g_gp_every=every;
    g_seg=0;
}
