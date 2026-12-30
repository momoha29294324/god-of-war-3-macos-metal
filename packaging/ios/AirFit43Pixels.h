// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>
typedef enum { G3Fit43OK,G3Fit43Interior,G3Fit43Bars,G3Fit43Dim } G3Fit43Pixels;
static inline G3Fit43Pixels g3Fit43Pixels(const uint32_t *full,const uint32_t *inner,size_t *visible) {
    *visible=0;
    if(memcmp(full+1024*96,inner,1024*576*4u))return G3Fit43Interior;
    for(size_t i=0;i<1024*96;i++)
        if(full[i]!=0xff000000u || full[1024*672+i]!=0xff000000u)return G3Fit43Bars;
    for(size_t i=1024*96;i<1024*672;i++)*visible+=(full[i]&0xffffffu)!=0;
    return *visible>=1024*576/8 ? G3Fit43OK:G3Fit43Dim;
}

#define G3_FIT43_PIXEL_ERROR "G3AirFit43Pixels"
typedef struct { unsigned last, count; } G3Fit43Search;
static inline int g3Fit43Sample(G3Fit43Search *s,unsigned frame,int rendered,int triggered) {
    if (!rendered || s->count>=8 ||
        (s->count ? (frame<=s->last || frame-s->last<30) : !triggered))
        return 0;
    s->last=frame;
    ++s->count;
    return 1;
}
static inline int g3Fit43Defer(const G3Fit43Search *s,G3Fit43Pixels proof) {
    return proof==G3Fit43Dim && s->count>0 && s->count<8;
}
