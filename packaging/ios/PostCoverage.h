// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "Bootstrap.h"
#include "DrawScissor.h"
#include <string.h>
#include <stdbool.h>

// Screen.m's dedicated post path always sets the whole target viewport
// except for textured opening cards. Only the program pairs below write
// every color component without discard, sample masks or framebuffer reads.
typedef enum {
    G3PreserveColor, G3FillColor, G3MotionColor, G3DepthColor, G3OutputColor,
    G3CompositeColor, G3RayColor, G3FilterColor, G3CoverageCount
} G3PostCoverage;

// The two depth conversions pass through XY, with Z=0 and W=1. Accept
// the oversized triangle in any winding, reflected about either axis.
static inline bool g3PostTriangle(const float *v) {
    for (unsigned i=0;i<3;++i) {
        const float *a=v+2*i,*b=v+2*((i+1)%3),*c=v+2*((i+2)%3);
        if ((a[0]!=1 && a[0]!=-1) || (a[1]!=1 && a[1]!=-1)) continue;
        if (b[0]==a[0]) { const float *swap=b; b=c; c=swap; }
        if (b[0]==-3*a[0] && b[1]==a[1] && c[0]==a[0] && c[1]==-3*a[1]) return true;
    }
    return false;
}

static inline G3PostCoverage g3PostCoverage(const G3Draw *d) {
    if (d->context || d->texture || d->second || d->post_inputs || d->post_blend ||
        d->vertex_bytes || d->fragment_bytes || d->samples_passed || d->gpu_predicate ||
        d->depth_samples || !d->width || !d->height) return G3PreserveColor;
    if (d->input_z) {
        if (d->vertex_count || !d->output_z || !g3PostTriangle(d->vertices)) return G3PreserveColor;
        // Both Metal depth/stencil compare functions are Always.
        if (d->input_stencil && d->vs==UINT64_C(0x29966d1b47a9adb1) &&
            d->ps==UINT64_C(0x29966d1be34790b4)) return G3MotionColor;
        if (!d->input_stencil && d->vs==UINT64_C(0x782d705b3a537165) &&
            d->ps==UINT64_C(0x782d705bc1c01219)) return G3DepthColor;
        return G3PreserveColor;
    }
    if (d->output_z || d->input_stencil) return G3PreserveColor;
    // Procedural vertex IDs 0..3 produce an exact clip-space strip.
    if (!d->vertex_count && !d->color_source && d->vs==UINT64_C(0x2bde139b2d7fe5be) &&
        d->ps==UINT64_C(0x2bde139bde4ef56e)) return G3FillColor;
    if (d->vertex_count==4 && d->color_source && d->vs==UINT64_C(0x6d2dc8a4d84593a1) &&
        d->ps==UINT64_C(0x6d2dc8a47f6d9c23)) {
        // Check positions after aspect adjustment. A fitted strip leaves bars.
        for (unsigned i=0;i<4;++i) {
            const float *p=d->vertices+5*i;
            if (p[0]!=(i>=2 ? 1 : -1) || p[1]!=(i&1 ? 1 : -1) ||
                !(p[2]>=0 && p[2]<=1)) return G3PreserveColor;
        }
        return G3OutputColor;
    }
    return G3PreserveColor;
}

// Only collapsed single-sample inputs can use the two native depth2d
// fragments. Preserve a snapshot for in-place writes and startup readback.
static inline bool g3DirectDepth(const G3Draw *draw,bool singleSample,bool readback) {
    if (!singleSample || readback || !draw->input_z || draw->input_z==draw->output_z) return false;
    G3PostCoverage kind=g3PostCoverage(draw);
    return kind==G3MotionColor || kind==G3DepthColor;
}

static inline bool g3SceneComposite(const G3Draw *d) {
    return d->vs==UINT64_C(0x475a41468b1a1fbc) && d->ps==UINT64_C(0x475a4146e3a74097);
}

// Packaged vertex programs take XY directly from attribute zero. The
// composite also passes through Z. None of these fragment programs
// discard or export a sample mask. Blend and channel masks remain dynamic.
static inline G3PostCoverage g3GeometryCoverage(const G3Draw *d,const float *vp,bool dual) {
    const uint32_t *c=d->context;
    // For back-face culling accept only the clockwise oversized triangle
    // checked in g3PostPositions, with no X/Y reflection by the clip variant.
    if ((c[0x205]&3) && ((c[0x205]&7)!=6 || !(vp[0]>0 && vp[2]<0))) return G3PreserveColor;
    if (d->index_address || d->index_count!=3 || d->instances!=1 || d->gpu_predicate ||
        d->samples_passed || ((c[0x8e]&c[0x8f])&(dual ? 255 : 15))!=(dual ? 255 : 15) ||
        (c[0x1e0]&(1u<<30)) || (dual && (c[0x1e1]&(1u<<30)))) return G3PreserveColor;
    G3Scissor r=g3DrawScissor(c,d->width,d->height);
    if (r.left || r.top || r.right!=d->width || r.bottom!=d->height ||
        vp[1]*2!=d->width || vp[3]*2!=d->height ||
        (vp[0]!=vp[1] && vp[0]!=-vp[1]) || (vp[2]!=vp[3] && vp[2]!=-vp[3])) return G3PreserveColor;
    if (dual) return g3SceneComposite(d)
        ? G3CompositeColor : G3PreserveColor;
    static const struct { uint64_t vs,ps; G3PostCoverage kind; } pairs[]={
        {0x06a65fa677985107,0x06a65fa6ddab4a1a,G3RayColor},
        {0x4047d5f777985107,0x4047d5f72ed88f23,G3RayColor},
        {0xf69be37a77985107,0xf69be37a6077859a,G3RayColor},
        {0x6bd6064f77985107,0x6bd6064f26080ea8,G3RayColor},
        {0x94f82d5575f4333a,0x94f82d5549b0d549,G3FilterColor},
        {0xadd59d26ffeb3bf4,0xadd59d26c4ddc295,G3FilterColor},
        {0x877f989d56d7530b,0x877f989d3a1f489e,G3FilterColor},
        {0xa709983046853cfc,0xa7099830749f13d2,G3FilterColor},
        {0x1b4f84d156d7530b,0x1b4f84d1cc5f5f9e,G3FilterColor},
    };
    for (unsigned i=0;i<sizeof(pairs)/sizeof(*pairs);++i)
        if (d->vs==pairs[i].vs && d->ps==pairs[i].ps) return pairs[i].kind;
    return G3PreserveColor;
}

static inline bool g3PostPositions(const void *data,unsigned stride,bool dual,bool culled) {
    if (stride<(dual ? 3 : 2)*sizeof(float)) return false;
    float xy[6];
    for (unsigned i=0;i<3;++i) {
        const uint8_t *p=(const uint8_t *)data+i*stride;
        memcpy(xy+2*i,p,2*sizeof(float));
        if (dual) {
            float z;
            memcpy(&z,p+2*sizeof(float),sizeof(float));
            if (!(z>=0 && z<=1)) return false;
        }
    }
    if (culled) {
        const float clockwise[6]={-1,3,3,-1,-1,-1};
        return !memcmp(xy,clockwise,sizeof(xy));
    }
    return g3PostTriangle(xy);
}
