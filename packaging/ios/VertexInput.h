// SPDX-License-Identifier: GPL-2.0-or-later
// ps4-native-mac 40062a1, ps4_gnm_draw.mm:12305-12313,12587-12599 and
// ps4_gnm_backend_metal4.mm:933-941. GNM draws use signed baseVertex when
// indexed, unsigned vertexStart otherwise. A different count is invalid
// if it would reference bytes beyond any bound guest vertex descriptor.
#pragma once
#include <stdint.h>
#include <stddef.h>

static inline unsigned g3VertexSlot(unsigned attribute) {
    // SPIRV-Cross stores buffer sizes in slot 25. Clip adjustment uses 28.
    static const uint8_t slots[12]={16,17,18,19,20,21,22,23,24,26,27,29};
    return slots[attribute];
}

typedef struct { uint32_t vertex,instance; } G3DrawOffsets;

static inline G3DrawOffsets g3DrawOffsets(uint32_t offset,const uint32_t *ud,int vertex,int instance) {
    if (!offset && vertex>=0 && vertex<16) offset=ud[vertex];
    return (G3DrawOffsets){offset,instance>=0 && instance<16 ? ud[instance] : 0};
}

#include "third_party/nxnative/dm/gfx/nvn/ix_minmax.inc"

static inline int g3LastVertex(const void *indices,uint32_t size,uint32_t count,uint32_t offset,uint32_t *last) {
    if (!count || !last) return 0;
    int64_t end;
    if (indices) {
        if (size!=2 && size!=4) return 0;
        if (count>INT32_MAX) return 0;
        uint32_t hi=0;
        // Unsigned indices cannot underflow a nonnegative base. Keep the
        // common 16-bit reduction narrow so each SIMD lane holds one index.
        // Scan live bytes on every draw, including reused guest addresses.
        if ((int32_t)offset<0) {
            uint32_t lo;
            ix_minmax(indices,(int)size,(int32_t)count,&lo,&hi);
            if ((int64_t)lo+(int32_t)offset<0) return 0;
        } else if (size==2) {
            const uint16_t *p=(const uint16_t *)indices;
            uint16_t peak=0;
            for (uint32_t i=0;i<count;i++) if (p[i]>peak) peak=p[i];
            hi=peak;
        } else {
            const uint32_t *p=(const uint32_t *)indices;
            for (uint32_t i=0;i<count;i++) if (p[i]>hi) hi=p[i];
        }
        end=(int64_t)hi+(int32_t)offset;
    } else end=(int64_t)offset+count-1;
    if (end>=0x100000) return 0;
    *last=(uint32_t)end;
    return 1;
}

// Compare the GCN specialization that the offline compiler actually baked
// into this variant (shadPS4 VsAttribSpecialization, RemapSwizzle and
// RemapNumberFormat). Only the four-bit V# data formats can occur here.
static inline int g3InputMatches(const uint8_t *record,uint32_t word) {
    uint32_t df=(word>>15)&15, nf=(word>>12)&7;
    if (record[0] || record[1] || record[2] || record[3]) return 0; // no step-rate path
    unsigned cls=(nf==2 || nf==4 || (nf==0 && (df==4 || df==11 || df==13 || df==14)) ||
                  (nf==7 && df==1)) ? 2 : (nf==3 || nf==5 || nf==6) ? 1 : 0;
    if (cls!=record[4]) return 0;
    for (unsigned i=0;i<4;i++) {
        unsigned component=df==7 && i<3 ? 2-i : df==8 ? 3-i : i;
        unsigned selector=(word>>(3*component))&7;
        if ((df==1 || df==2 || df==4) && selector==7) selector=4;
        if (record[5+i]!=selector) return 0;
    }
    return 1;
}
