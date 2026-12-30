// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "PostCoverage.h"

// A fill can wait only for one unconditional auto draw in this
// immutable PM4 chunk. Cross register edits and padding, never even a
// cache event, a predicate, a label, an IB or an unrelated draw.
static inline bool g3PostSequence(const uint32_t *p,uint32_t count,unsigned vertices,bool prefix) {
    // The offscreen pair switches CB_COLOR0_INFO from UNorm to sRGB.
    // Do not delay an unrelated rectangle before a three-vertex draw.
    bool srgb=vertices==4;
    while (p && count) {
        uint32_t header=*p;
        if ((header>>30)==2) { ++p; --count; continue; }
        unsigned n=2+((header>>16)&0x3fff);
        if ((header>>30)!=3 || n>count || (header&1)) return false;
        switch ((header>>8)&255) {
            case 0x2d:
                if (n!=3 || p[1]!=vertices || p[2]!=2) return false;
                if (!prefix) return srgb;
                prefix=false;
                srgb=false;
                break;
            case 0x10: break;
            case 0x28: case 0x2a: case 0x2f:
                if (prefix || n!=2) return false;
                break;
            case 0x69: case 0x76: case 0x79:
                if (n<3 || p[1]>=0x400 || n-2>0x400-p[1]) return false;
                if (((header>>8)&255)==0x69 && p[1]<=0x31c && 0x31c-p[1]<n-2)
                    srgb=p[2+0x31c-p[1]]==0x28e28;
                break;
            default: return false;
        }
        p+=n;
        count-=n;
    }
    return false;
}

static inline bool g3PostDrawAhead(const uint32_t *p,uint32_t count,unsigned vertices) {
    return g3PostSequence(p,count,vertices,false);
}

// Two procedural strips with distinct offscreen destinations. Recheck
// physical ownership and allocation sizes on the Metal side before joining.
static inline bool g3FillPair(const G3Draw *first,const G3Draw *next) {
    return first->address && next->address && first->address!=next->address &&
        first->format==0x28828 && next->format==0x28e28 &&
        first->color_samples==1 && next->color_samples==1 &&
        first->width==next->width && first->height==next->height &&
        g3PostCoverage(first)==G3FillColor && g3PostCoverage(next)==G3FillColor;
}

// Limit the deferred depth launch to two unconditional strips in this
// immutable PM4 chunk. Nothing except register edits and padding can
// intervene. The ordinary decoder still validates both draws and colors.
static inline bool g3ParticleFillsAhead(const uint32_t *p,uint32_t count) {
    return g3PostSequence(p,count,3,true);
}

// g3FillPair already proved that the strip writes only its constant.
// Zero encodes identically through the sRGB and linear views of RT1.
static inline bool g3ParticleFill(const G3Draw *next) {
    return next->width==640 && next->height==360 && !next->color[0] &&
           !next->color[1] && !next->color[2] && !next->color[3];
}

static inline bool g3OutputPair(const G3Draw *fill,const G3Draw *strip) {
    return fill->address && fill->address==strip->address && fill->format==0x28e28 &&
        strip->format==fill->format && fill->color_samples==1 && strip->color_samples==1 &&
        fill->width==strip->width && fill->height==strip->height &&
        strip->color_source!=strip->address && g3PostCoverage(fill)==G3FillColor &&
        g3PostCoverage(strip)==G3OutputColor;
}
