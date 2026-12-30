// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <string.h>
#include "Bootstrap.h"

// Both passes use normalized nearest sampling of RG16Float, swapping G/R.
// These programs ignore fragment constants. Each identity triangle maps
// exact texel centers with inverted Y. Even an incomplete list is distinct.
static inline bool g3ExposureStage(const G3Draw *d,bool last) {
    static const float triangle[15]={-1,3,1,0,2, 3,-1,1,2,0, -1,-1,1,0,0};
    static const float identity[16]={1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1};
    return d->format==0x61714 && d->color_samples==1 && d->tex_format==0x1c5 &&
        d->address && d->color_source && d->address!=d->color_source && d->point_sample &&
        d->width==(last ? 1 : 8) && d->height==(last ? 1 : 9) &&
        d->tex_width==(last ? 8 : 40) && d->tex_height==(last ? 9 : 45) &&
        d->vs==(last ? 0x7c0bee175087a0e7ULL : 0xd0e33fa65087a0e7ULL) &&
        d->ps==(last ? 0x7c0bee17cbe29a81ULL : 0xd0e33fa6e9381f8fULL) &&
        !d->context && !d->post_blend && !d->second && !d->output_z &&
        d->vertex_count==3 && d->vertex_bytes==sizeof(identity) &&
        !memcmp(d->vertices,triangle,sizeof(triangle)) && !memcmp(d->vertex_params,identity,sizeof(identity));
}

static inline bool g3ExposurePair(const G3Draw *blocks,const G3Draw *last) {
    return g3ExposureStage(blocks,false) && g3ExposureStage(last,true) &&
        last->color_source==blocks->address && blocks->color_source!=last->address;
}

// Only a cache event and its acquire can separate the two reductions.
// The compute kernel communicates the rounded values via threadgroup
// memory. An ordinary queue barrier orders every earlier device writer.
// No ZPASS completion, label, predicate, wait, dispatch or IB may intervene.
static inline bool g3ExposureAhead(const uint32_t *p,unsigned left) {
    unsigned phase=0;
    for (unsigned i=0;p && left && i<128;i++) {
        if ((*p>>30)==2) { ++p; --left; continue; }
        unsigned n=2+((*p>>16)&0x3fff);
        if ((*p>>30)!=3 || (*p&1) || n>left) return false;
        switch ((*p>>8)&255) {
            case 0x10: break;
            case 0x69: case 0x76:
                if (n<3 || p[1]>=0x400 || n-2>0x400-p[1]) return false;
                break;
            case 0x46:
                if (phase || n!=2 || p[1]!=0x716) return false;
                phase=1;
                break;
            case 0x58:
                if (phase!=1 || n!=7 || p[1]!=0x86c47fc0) return false;
                phase=2;
                break;
            case 0x2f:
                if (n!=2 || p[1]!=1) return false;
                break;
            case 0x2d: return phase==2 && n==3 && p[1]==3 && p[2]==2;
            default: return false;
        }
        left-=n;
        p+=n;
    }
    return false;
}
