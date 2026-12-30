// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef enum { G3WideUnknown, G3WideDepthClear, G3WideDualColor, G3WideDepthReduce,
               G3WideDepthMask, G3WideHalfColor, G3WideLayoutCopy, G3WideOtherCompute } G3WideRole;
typedef struct {
    uint32_t width,height,pitch,tiles,format,attrib,mask,mask2,depth_control,clear,db_info,
      db_pitch_rows,primitive,vertices,instances,indexed,scissor,user_blend,texture_format,
      texture_word,texture_word8,texture_word10,stencil_info;
    uint64_t color,color2,depth_read,stencil_read,depth_write,stencil_write,vs,ps,cs;
} G3WideBoundary;
static inline G3WideRole g3WideBoundaryRole(G3WideBoundary b) {
    if(b.cs)return b.cs==UINT64_C(0x2bde139b09d577bc)?G3WideLayoutCopy:G3WideOtherCompute;
    if(b.instances!=1 || b.indexed || b.scissor || !b.width || !b.height)return G3WideUnknown;
    const unsigned db=b.depth_control&255;
    if(!b.mask && !b.ps && b.primitive==17 && b.vertices==3 && (b.clear&3)==3 &&
        (b.db_info&3)==3 && (b.stencil_info&1) && b.depth_write && b.stencil_write)return G3WideDepthClear;
    if(!b.vs || !b.ps || !b.color || (b.attrib&0x7000))return G3WideUnknown;
    if(b.primitive==4 && b.mask==255 && b.mask2==255 && b.color2 && b.color2!=b.color &&
        b.format==0x28e28 && db==0x30 && !(b.user_blend&0x40000000))return G3WideDualColor;
    if(b.primitive!=4 || b.mask!=15 || b.mask2!=15)return G3WideUnknown;
    if(!(b.user_blend&0x40000000) && b.texture_word==0xe4110204 && b.depth_write) {
        if(b.format==0x60710 && db==0x76)return G3WideDepthReduce;
        if(db==0xf7 && b.stencil_write)return G3WideDepthMask;
    }
    if(b.width==780 && b.height==360 && b.width<=b.pitch && b.format==0x28e28 &&
       (db==0x30 || db==0x10) && b.texture_format==10 && (b.texture_word==0x94a00f2e ||
         b.texture_word==0x94e00f2e) && b.texture_word8==0x100012 && b.texture_word10==0x2500000)
        return G3WideHalfColor;
    return G3WideUnknown;
}
