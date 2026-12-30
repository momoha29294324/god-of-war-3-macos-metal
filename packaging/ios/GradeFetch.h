// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "Bootstrap.h"
#include <stdbool.h>
#include <string.h>

// Only this single triangle maps every shaded sample to its own pixel
// exactly once. No overlapping primitives or later reads of the snapshot.
static inline bool g3GradeDraw(const G3Draw *d,const float *vp,const uint32_t *scene,
                               const uint32_t *sampler,const uint32_t *lut) {
    if (d->vs!=UINT64_C(0xa8c2265f3167b1ca) || d->ps!=UINT64_C(0xa8c2265fd27a6203) ||
        d->index_address || d->index_count!=3 || d->instances!=1 || d->strip || d->gpu_predicate ||
        d->samples_passed || d->width!=1280 || d->height!=720 ||
        (d->context[0x1e0]&(1u<<30)) || vp[0]!=640 || vp[1]!=640 || vp[2]!=-360 || vp[3]!=360)
        return false;
    const uint32_t clampLinear[]={0x12,0,0x2500000,0};
    return (((uintptr_t)scene[0]|((uintptr_t)(scene[1]&63)<<32))<<8)==d->address &&
        (scene[1]&~63u)==0xa00000 && scene[2]==0xb3c4ff && scene[3]==0x94a00f2e &&
        scene[4]==0x9fe000 && !scene[5] && !scene[6] && !scene[7] &&
        !memcmp(sampler,clampLinear,sizeof(clampLinear)) &&
        (lut[1]&~63u)==0xa00000 && lut[2]==0x7c01f && lut[3]==0xa4800fac && lut[4]==0x3e01f;
}

static inline bool g3GradeStream(const void *data,unsigned stride,unsigned attr) {
    static const float position[3][3]={{-1,3,1},{3,-1,1},{-1,-1,1}};
    static const float uv[3][2]={{0,-1},{2,1},{0,1}};
    if (attr>1 || stride!=20) return false;
    for (unsigned i=0;i<3;++i) {
        const void *p=(const uint8_t *)data+i*stride;
        if (attr ? memcmp(p,uv[i],sizeof(uv[i])) : memcmp(p,position[i],sizeof(position[i]))) return false;
    }
    return true;
}

static inline bool g3GradeTransform(const void *data,size_t size) {
    // z=1, w=z. The clip variant leaves both x and y unchanged.
    static const float matrix[]={1,0,0,0, 0,1,0,0, 0,0,1,1, 0,0,0,0};
    return size==sizeof(matrix) && !memcmp(data,matrix,sizeof(matrix));
}
