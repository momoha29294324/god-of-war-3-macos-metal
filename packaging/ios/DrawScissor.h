// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include <stdbool.h>

// GOW3rehooked 1b226a9, renderer_impl.h and vk_gpu.cpp: intersect the
// guest scissors in logical coordinates before scaling to the host target.
// The screen BR remains separate: Submit uses it as an attachment size.
typedef struct { unsigned left,top,right,bottom; } G3Scissor;

static inline void g3ResetDrawScissors(uint32_t *c) {
    c[0x81]=c[0x90]=c[0x94]=0x80000000u;
    c[0x82]=c[0x91]=c[0x95]=0x40004000u;
}

static inline bool g3ScissorRegisters(unsigned first,unsigned end) {
    return (first<0xe && end>0xc) || (first<0x83 && end>0x80) ||
           (first<0x92 && end>0x90) || (first<0x96 && end>0x94) ||
           (first<=0x31e && end>0x31e);
}

static inline G3Scissor g3DrawScissor(const uint32_t *c,unsigned width,unsigned height) {
    G3Scissor r={c[0xc]&0x7fff,(c[0xc]>>16)&0x7fff,width,height};
    const unsigned pairs[]={0x81,0x90,0x94}; // window, generic, viewport 0
    for (unsigned i=0;i<3;i++) {
        uint32_t tl=c[pairs[i]],br=c[pairs[i]+1];
        // Only tighten bounds with a known screen-space rectangle. Never
        // interpret a translated rectangle as an absolute one.
        if (!(tl>>31) && (c[0x80]&0x7fff7fff)) continue;
        unsigned x=tl&0x7fff,y=(tl>>16)&0x7fff;
        unsigned endX=br&0x7fff,endY=(br>>16)&0x7fff;
        if (x>r.left) r.left=x;
        if (y>r.top) r.top=y;
        if (endX<r.right) r.right=endX;
        if (endY<r.bottom) r.bottom=endY;
    }
    if (r.left>r.right) r.left=r.right;
    if (r.top>r.bottom) r.top=r.bottom;
    return r;
}
