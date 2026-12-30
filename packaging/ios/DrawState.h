// SPDX-License-Identifier: GPL-2.0-or-later
// GNM adapter for nxnative at 0c679a9. These globals belong to the one
// serial PM4 ring. The VideoOut queue uses independent tables and encoders.
#pragma once
#import <Metal/Metal.h>
#include "Bootstrap.h"
#import "SceneTexture.h"
#include "LiveShader.h"
#include "DrawPsoKey.h"
#include "DrawScissor.h"
#include "third_party/nxnative/dm/gfx/nvn/nvn_hmap.h"
#include "third_party/nxnative/dm/gfx/nvn/encoder.inc"

extern uint64_t runtime_memory_metal_generation(void);
static __unsafe_unretained id<MTL4ArgumentTable> g_vt, g_ft;
static uint32_t g_vbuf_dirty;
// PM4 has already been recorded. There are no deferred NVN mesh runs.
static inline void za_check(uint64_t gpu,const char *where,long slot) {
    if (__builtin_expect(!gpu,0)) gow3_ios_post_stop(where);
    (void)slot;
}
#define rec_on() 0
#define rec_table_op(op,t,gpu,i) __builtin_unreachable()
#define geo_mesh_ft_change() ((void)0)
#include "third_party/nxnative/dm/gfx/nvn/argument.inc"
#undef geo_mesh_ft_change
#undef rec_table_op
#undef rec_on

typedef struct {
    MTLResourceID textures[G3StageTextureLimit], samplers[G3StageTextureLimit];
    // batch.objects owns them until encoded; only compare identity in this pass.
    __unsafe_unretained id textureOwners[G3StageTextureLimit], samplerOwners[G3StageTextureLimit];
    uint32_t images, states;
} G3TableShadow;
_Static_assert(G3StageTextureLimit <= 32,"texture and sampler validity masks must fit");
static G3TableShadow g3Tables[2];
static uint64_t g3Generation;
static void g3PrepareDraw(BOOL newEncoder,id<MTL4ArgumentTable> v,id<MTL4ArgumentTable> f) {
    uint64_t generation=runtime_memory_metal_generation();
    if (newEncoder) {
        g_ed.ok=0;
        g_enc_pso=nil;
        g_enc_dss=nil;
    }
    // Metal snapshots table contents per draw. Switching pipelines in this
    // encoder leaves the same slots, owners and residency intact.
    if (newEncoder || g_vt!=v || g_ft!=f || (generation&1) || generation!=g3Generation) {
        g_vt=v;
        g_ft=f;
        g_vt_valid=g_vt_stride_valid=g_ft_valid=g_vbuf_dirty=0;
        g3Tables[0].images=g3Tables[0].states=g3Tables[1].images=g3Tables[1].states=0;
        g3Generation=generation;
    }
}
// Every new pass invalidates these bits before the first bind. A cache
// hit still has the original object and residency in the active flight.
static BOOL g3TableImage(id<MTL4ArgumentTable> table,NSUInteger i,MTLResourceID resource,BOOL sampler,id owner) {
    G3TableShadow *state=&g3Tables[table==g_ft];
    MTLResourceID *last=sampler ? state->samplers : state->textures;
    uint32_t *valid=sampler ? &state->states : &state->images;
    __unsafe_unretained id *owners=sampler ? state->samplerOwners : state->textureOwners;
    uint32_t bit=1u<<i;
    if ((*valid&bit) && !memcmp(&last[i],&resource,sizeof(resource))) {
        if (owners[i]==owner) return NO;
        // Different Objective-C wrapper for the same ID must be retained (and
        // its parent made resident); the table address itself is unchanged.
        owners[i]=owner;
        return YES;
    }
    if (sampler) [table setSamplerState:resource atIndex:i];
    else [table setTexture:resource atIndex:i];
    last[i]=resource;
    owners[i]=owner;
    *valid|=bit;
    return YES;
}

// DB_STENCIL_CONTROL has three distinct operations that use Metal Replace.
// A single Metal reference supplies both the comparison and every reachable
// write. Merge disjoint bits, and reject incompatible requirements.
static BOOL g3StencilReference(uint32_t control,uint32_t ops,uint32_t word,
                               unsigned compare,uint32_t *ref) {
    uint32_t test=word&255, write=(word>>16)&255;
    *ref=test;
    if (!write || !(ops&0xfff)) return YES;
    unsigned depth=control&2 ? (control>>4)&7 : MTLCompareFunctionAlways;
    BOOL fail=compare!=MTLCompareFunctionAlways, pass=compare!=MTLCompareFunctionNever;
    BOOL reachable[]={fail,pass && depth!=MTLCompareFunctionNever,pass && depth!=MTLCompareFunctionAlways};
    uint32_t used=(fail && pass) ? (word>>8)&255 : 0;
    for (unsigned i=0;i<3;i++,ops>>=4) {
        if (!reachable[i]) continue;
        uint32_t value;
        switch (ops&15) {
        case 2: value=255; break;      // Ones
        case 3: value=test; break;     // ReplaceTest
        case 4: value=word>>24; break; // ReplaceOp
        default: continue;
        }
        if ((*ref^value)&used&write) return NO;
        *ref=(*ref&~write)|(value&write);
        used|=write;
    }
    return YES;
}

static BOOL g3StencilReferences(const uint32_t *c,uint32_t refs[2]) {
    uint32_t control=c[0x200],ops=c[0x10b];
    refs[0]=refs[1]=0;
    if (!(control&1)) return YES;
    if (!g3StencilReference(control,ops,c[0x10c],(control>>8)&7,&refs[0])) return NO;
    refs[1]=refs[0];
    return !(control&128) || g3StencilReference(control,ops>>12,c[0x10d],(control>>20)&7,&refs[1]);
}

// PA_SU_SC_MODE_CNTL and PA_SU_POLY_OFFSET_CLAMP through BACK_OFFSET.
// GCN stores the slope factor scaled by 16. Reset it on the next unbiased
// draw even if it shares the shadow caster's encoder.
static void g3ApplyDepthBias(id<MTL4RenderCommandEncoder> en,const uint32_t *c) {
    float bias[3]={0};
    if (c[0x205]&0x3800) {
        unsigned scale=c[0x205]&0x800 ? 0x2e0 : 0x2e2;
        memcpy(&bias[0],c+scale+1,sizeof(float));
        memcpy(&bias[1],c+scale,sizeof(float));
        memcpy(&bias[2],c+0x2df,sizeof(float));
        bias[1]/=16.f;
    }
    if (!(g_ed.ok&ED_BIAS) || memcmp(g_ed.bias,bias,sizeof(bias))) {
        enc_r_depth_bias(en,bias[0],bias[1],bias[2]);
        memcpy(g_ed.bias,bias,sizeof(bias));
        g_ed.ok|=ED_BIAS;
    }
}

static BOOL g3ApplyDraw(id<MTL4RenderCommandEncoder> en,id<MTLRenderPipelineState> ps,
                        id<MTLDepthStencilState> cur_ds,const G3Draw *draw,const float *vp,BOOL symmetric,
                        id<MTLTexture> surface,G3PlayExtent logical) {
    const uint32_t *c=draw->context;
    struct { uint32_t st_ref[2]; float blend_color[4]; } S;
    if (!g3StencilReferences(c,S.st_ref)) return NO;
    memcpy(S.blend_color,c+0x105,sizeof S.blend_color);
    MTLViewport v={vp[1]-fabs(vp[0]),vp[3]-fabs(vp[2]),2*fabs(vp[0]),2*fabs(vp[2]),
                   vp[5]-(symmetric ? vp[4] : 0),vp[5]+vp[4]};
    MTLScissorRect sc=g_ed.sc;
    const BOOL updateScissor=!(g_ed.ok&ED_SC) || (draw->dirty&ED_SC);
    if (updateScissor) {
        G3Scissor rect=g3DrawScissor(c,draw->width,draw->height);
        sc=(MTLScissorRect){rect.left,rect.top,rect.right-rect.left,rect.bottom-rect.top};
    }
#if G3_PLAY_ASPECT
    unsigned w=(unsigned)surface.width,h=(unsigned)surface.height;
    if (w!=logical.width || h!=logical.height) {
        if (!logical.width || !logical.height) return NO;
        double sx=(double)w/logical.width,sy=(double)h/logical.height;
        v.originX*=sx; v.width*=sx;
        v.originY*=sy; v.height*=sy;
        if (updateScissor) {
            unsigned right=g3SceneEdge(sc.x+sc.width,logical.width,w);
            unsigned bottom=g3SceneEdge(sc.y+sc.height,logical.height,h);
            sc.x=g3SceneEdge(sc.x,logical.width,w);
            sc.y=g3SceneEdge(sc.y,logical.height,h);
            sc.width=right-sc.x;
            sc.height=bottom-sc.y;
        }
    }
#endif
    int wi=c[0x205]&4 ? MTLWindingClockwise : MTLWindingCounterClockwise;
    int cu=c[0x205]&1 ? MTLCullModeFront : c[0x205]&2 ? MTLCullModeBack : MTLCullModeNone;
    int cl=!(c[0x204]&(3u<<26));
    // The reference also depends on the opcodes and the back-face enable.
    g_ed_dirty=draw->dirty|ED_SREF;
#include "third_party/nxnative/dm/gfx/nvn/apply.inc"
    g3ApplyDepthBias(en,c);
    return YES;
}

static inline void g3DropPipeline(void *value) { CFRelease(value); }
