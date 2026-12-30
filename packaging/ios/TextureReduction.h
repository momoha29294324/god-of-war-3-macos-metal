// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "LiveShader.h"
#include "TileLayout.h"
#include <stdlib.h>
#include <string.h>

// DEPTH counts cubes for a cube array and individual slices for a 2D array.
// The converted cube shaders index all six faces of each cube as 2D slices.
static inline unsigned g3MaterialLayers(const uint32_t *t) {
    unsigned type=t[3]>>28, count=1+(t[4]&8191);
    return type==11 ? 6*count : type==13 ? count : 1;
}

// Full guest footprint, including skipped levels and slice padding.
// Zero rejects an unknown layout.
static inline size_t g3OverlayMaterialBytes(const uint32_t *t) {
    unsigned type=t[3]>>28,fmt=(t[1]>>20)&63;
    unsigned w=(t[2]&16383)+1,h=((t[2]>>14)&16383)+1,pitch=((t[4]>>13)&16383)+1;
    unsigned levels=1+((t[3]>>16)&15);
    if ((type!=9 && type!=11) || (type==11 && w!=h) || ((t[3]>>20)&31)!=13 ||
        (t[3]&0xf000) || (fmt!=35 && fmt!=37) || pitch<w || pitch>8192 || h>8192 ||
        levels>32u-__builtin_clz(w|h)) return 0;
    unsigned layers=g3MaterialLayers(t);
    if (layers>64) return 0;
    size_t bytes=g3_thin_layout(pitch,h,fmt==35 ? 8 : 16,1,levels,(t[3]>>25)&1,NULL);
    return bytes*g3_padded_extent(layers,t[3]);
}

// The late quad program uses two uncompressed 8x8-tiled planes and
// one BC1 chain. Match each slot before using its full guest footprint.
static inline size_t g3OverlayQuadBytes(const uint32_t *t,unsigned slot) {
    if (slot>=3 || (t[3]>>28)!=9 || ((t[3]>>20)&31)!=13 || (t[3]&0xf000)) return 0;
    unsigned fmt=(t[1]>>20)&63,num=(t[1]>>26)&15;
    unsigned edge=slot==0 ? 8 : slot==1 ? 32 : 256;
    if ((num!=0 && num!=9) || fmt!=(slot==0 ? 10u : slot==1 ? 35u : 1u) ||
        (t[2]&16383)+1!=edge || ((t[2]>>14)&16383)+1!=edge ||
        ((t[4]>>13)&16383)+1!=edge || ((t[3]>>16)&15)!=(slot==1 ? 4u : 0u)) return 0;
    if (slot==1) return g3OverlayMaterialBytes(t);
    return edge*edge*(slot==0 ? 4 : 1);
}

// Restrict reduced uploads to immutable, tiled, mipmapped 2D BC materials.
// Base mip zero and both dimensions >= 512 match the guest layout we can skip.
static inline bool g3ReducibleBC(const uint32_t *t) {
    const unsigned fmt=(t[1]>>20)&63;
    return (t[3]>>28)==9 && ((t[3]>>20)&31)==13 && !(t[3]&0xf000) &&
           (t[3]&0xf0000) && (t[2]&16383)>=511 && ((t[2]>>14)&16383)>=511 &&
           ((fmt>=35 && fmt<=39) || fmt==41);
}

static inline bool g3NormalizedSamplers(const G3Stage *stage) {
    for (unsigned i=0;i<stage->samplers;i++)
        if (stage->descriptors[stage->samplerAt[i]]&(1u<<15)) return false;
    return stage->samplers!=0;
}

// Run once on PSO creation. Inspect *every* dword, including literals, so
// ambiguous encodings can only veto reduction. GCN MIMG opcode bits 24:18
// follow the frontend decoder. Only normalized SAMPLE, SAMPLE_B and SAMPLE_LZ
// are eligible. Loads, size queries, offsets and explicit mip indices veto
// the entire stage, regardless of which resource the shader selects.
static inline bool g3FilteredFragment(const uint32_t *regs,uint64_t program,
                                      BOOL (*read)(uintptr_t,void *,size_t)) {
    if (!program || regs[1]>255) return false;
    const uintptr_t address=((uintptr_t)regs[1]<<40)|((uintptr_t)regs[0]<<8);
    uint32_t head[2];
    if (!read(address,head,sizeof head) || head[0]!=0xbeeb03ff || head[1]>=8192) return false;
    const unsigned span=(head[1]+1)*8;
    uint32_t *code=malloc(span+24);
    if (!code) return false;
    const uint32_t *footer=code+span/4;
    bool sampled=false;
    if (read(address,code,span+24) && !memcmp(code,head,sizeof head) &&
        !memcmp(footer,"OrbShdr\7",8) && !(footer[2]&0x3c) &&
        (((uint64_t)footer[5]<<32)|footer[4])==program) {
        const unsigned size=footer[2]>>8;
        if (size<=span && !(size&3)) {
            for (unsigned i=2;i<size/4;i++) {
                if (code[i]>>26!=0x3c) continue;
                unsigned op=(code[i]>>18)&127;
                if (i+1==size/4 || (code[i]&(1u<<12)) || (op!=32 && op!=37 && op!=39)) {
                    sampled=false;
                    break;
                }
                sampled=true;
            }
        }
    }
    free(code);
    return sampled;
}
