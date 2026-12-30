// SPDX-License-Identifier: GPL-2.0-or-later
#if defined(G3_HOST_EOP_PROBE)
#include <limits.h>
FILE *g3GraphFile;
uint64_t g3GraphAfterPS;
static uint64_t g3GraphMinimum;

// On the serial GNM worker. Leave the current draw and its encoder
// unprofiled. The next boundary opens both timestamps and the graph.
void g3GraphMatch(void) {
    uint64_t job=atomic_load(&g_cur_frame);
    if (job<g3GraphMinimum) return;
    if (!g3GraphAfterPS || g3GraphFile || g_gp_every || job>LONG_MAX-6) abort();
    fprintf(stderr,"[graph-trigger] ps=%016llx job=%llu\n",g3GraphAfterPS,job);
    g_gp_f0=(long)job+1;
    g_gp_f1=(long)job+6;
    g3GraphAfterPS=0;
}
static NSMapTable *g3GraphBuffers;
static unsigned g3GraphSerial;

// Give visibility buffers trace-local names without retaining them or logging addresses.
unsigned g3GraphBuffer(id<MTLBuffer> buffer) {
    NSNumber *number=[g3GraphBuffers objectForKey:buffer];
    if (!number) {
        number=@(++g3GraphSerial);
        [g3GraphBuffers setObject:number forKey:buffer];
    }
    return number.unsignedIntValue;
}

// Use the profiler's finite range only. Never start halfway through a job.
static void g3GraphBoundary(uint64_t next) {
    if (next==2) {
        const char *after=getenv("G3_FRAME_GRAPH_AFTER_PS");
        if (after) {
            char extra;
            if (!getenv("G3_FRAME_GRAPH") || !g3EopTraceEnabled || g_gp_every ||
                sscanf(after,"%llu:%16llx%c",&g3GraphMinimum,&g3GraphAfterPS,&extra)!=2 ||
                g3GraphMinimum<2 || !g3GraphAfterPS) abort();
        }
    }
    if (g3GraphFile) {
        fprintf(g3GraphFile,"seal %llu\n",(unsigned long long)g3WorkerIngressJob());
        if (ferror(g3GraphFile) || fflush(g3GraphFile)) abort();
        if (next>(uint64_t)g_gp_f1) {
            if (fclose(g3GraphFile)) abort();
            g3GraphFile=NULL;
            g3GraphBuffers=nil;
        }
    }
    if (next==(uint64_t)g_gp_f0 && getenv("G3_FRAME_GRAPH")) {
        if (g_gp_every || g_gp_f1<g_gp_f0 || g_gp_f1-g_gp_f0>7 || !g3EopTraceEnabled) abort();
        g3GraphBuffers=[NSMapTable mapTableWithKeyOptions:NSPointerFunctionsWeakMemory|NSPointerFunctionsObjectPointerPersonality
                                             valueOptions:NSPointerFunctionsStrongMemory];
        g3GraphFile=fopen("frame-graph.trace","wx");
        if (!g3GraphFile) { perror("frame-graph.trace"); abort(); }
    }
    if (g3GraphFile) fprintf(g3GraphFile,"job %llu\n",(unsigned long long)next);
}

void g3GraphImage(const char *role,unsigned slot,id<MTLTexture> view) {
    if (!view) return;
    id<MTLTexture> root=view;
    NSUInteger m=0,s=0;
    while (root.parentTexture) {
        m+=root.parentRelativeLevel;
        s+=root.parentRelativeSlice;
        root=root.parentTexture;
    }
    fprintf(g3GraphFile,"image %s %u %llx %llx %lu %lu %lu %lu %lu %lu %lu %lu\n",
            role,slot,(unsigned long long)root.gpuResourceID._impl,(unsigned long long)view.gpuResourceID._impl,
            m,s,view.width,view.height,view.depth,view.sampleCount,(NSUInteger)view.pixelFormat,view.mipmapLevelCount);
}

static void g3GraphAttachment(const char *role,unsigned slot,MTLRenderPassAttachmentDescriptor *a) {
    if (!a.texture) return;
    g3GraphImage(role,slot,a.texture);
    fprintf(g3GraphFile,"actions %lu %lu %lu %lu\n",a.level,a.slice,(NSUInteger)a.loadAction,(NSUInteger)a.storeAction);
    g3GraphImage("resolve",slot,a.resolveTexture);
}

static void g3GraphStart(char kind,MTL4RenderPassDescriptor *desc) {
    fprintf(g3GraphFile,"begin %d %c %u\n",g_gp_cur,kind,g_seg);
    if (kind!='R') return;
    for (unsigned i=0;i<8;i++) g3GraphAttachment("color",i,desc.colorAttachments[i]);
    g3GraphAttachment("depth",0,desc.depthAttachment);
    g3GraphAttachment("stencil",0,desc.stencilAttachment);
}
#endif
