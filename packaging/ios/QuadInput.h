// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "LiveShader.h"

// Seven GCN vertex descriptors address the same six records. The last
// two float4 attributes deliberately overlap the start of each record.
enum { G3QuadStride=48, G3QuadVertices=6, G3QuadAttributes=7 };
static const uint8_t g3QuadOffsets[G3QuadAttributes]={0,8,20,28,36,0,0};
static const uint8_t g3QuadWidths[G3QuadAttributes]={8,12,8,8,12,16,16};

static inline bool g3InterleavedQuad(const G3Stage *vertex) {
    if (vertex->attributeCount!=G3QuadAttributes) return false;
    uintptr_t base=0;
    for (unsigned i=0;i<G3QuadAttributes;++i) {
        const uint32_t *a=vertex->attributes[i];
        uintptr_t address=a[0]|((uintptr_t)(a[1]&255)<<32);
        if (!i) base=address;
        unsigned type=(((a[3]>>15)&15)<<4)|((a[3]>>12)&7);
        unsigned width=g3QuadWidths[i];
        if (!base || (base&3) || address!=base+g3QuadOffsets[i] ||
            (a[1]>>31) || ((a[1]>>16)&16383)!=G3QuadStride || a[2]!=G3QuadVertices ||
            type!=(width==8 ? 0xb7u : width==12 ? 0xd7u : 0xe7u)) return false;
    }
    return true;
}
