// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "PlayAspect.h"

typedef struct {
    unsigned width,height,source_width,source_height,vertices,slot,format,source_format;
    uint64_t vs,ps;
    bool sceneAuthorized;
} G3AirVertPlusComposite;

static inline bool g3AirVertPlusExpandComposite(G3AirVertPlusComposite a,float vertices[20]) {
    const unsigned base=g3PlayBaseHeight(a.width,a.height);
    if (!a.sceneAuthorized || !vertices || !base || a.height<=base ||
        a.source_width!=a.width || a.source_height!=a.height || a.vertices!=4 || a.slot>=3 ||
        a.format!=0x28e28 || a.source_format!=10 ||
        a.vs!=UINT64_C(0x6d2dc8a4d84593a1) || a.ps!=UINT64_C(0x6d2dc8a47f6d9c23)) return false;
    // The guest fits its final world strip into the original 16:9 height.
    // Allow half a pixel for rounding on non-4:3 tablet displays.
    const float y=(float)base/a.height;
    const float z=vertices[2];
    if (!isfinite(z) || z<0.98f || z>1.0f) return false;
    for (unsigned k=0;k<4;++k) {
        const float *p=vertices+5*k;
        const bool right=k>=2, top=k&1;
        if (p[0]!=(right?1.0f:-1.0f) || !isfinite(p[1]) || fabsf(p[1]-(top?y:-y))*a.height>1.0f ||
            p[2]!=z || p[3]!=(right?(float)a.width:0.0f) || p[4]!=(top?0.0f:(float)a.height))
            return false;
    }
    // Guest already rendered the sampled full surface. Do not crop,
    // change UV, adjust game camera, scale an old image or touch UI passes.
    for (unsigned k=0;k<4;++k) vertices[5*k+1]=k&1?1.0f:-1.0f;
    return true;
}
