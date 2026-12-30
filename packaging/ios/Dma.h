// SPDX-License-Identifier: GPL-2.0-or-later
// Adapter for ps4-native-mac HandleDmaData, see third_party/ps4-native-mac.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    uintptr_t source,destination;
    uint32_t size,value;
    bool fill;
} G3Dma;

static inline bool g3DecodeDma(const uint32_t *p,unsigned count,G3Dma *result) {
    if (!p || count!=6 || !result) return false;
#include "third_party/ps4-native-mac/dma_decode.inc"
    // No GDS, register, address hold or endian conversion in the memory path.
    if (dst_gds || src_gds || sas || das || dst_sel==2 || p[3]==0x3022c ||
        (cmd&0xb3c00000u) || (src_sel==2 && (n&3))) return false;
    if (n && (!dst || dst>UINTPTR_MAX-n ||
              (src_sel!=2 && (!src || src>UINTPTR_MAX-n)))) return false;
    *result=(G3Dma){src_sel==2 ? 0 : src,dst,n,p[1],src_sel==2};
    return true;
}

// Called while the VM holds both mappings stable. sp is a snapshot, even
// when two non-overlapping virtual ranges alias the same physical pages.
static inline void g3ApplyDma(void *opaque,uint8_t *d,const uint8_t *sp) {
    const G3Dma *op=(const G3Dma *)opaque;
    uint32_t n=op->size;
    const bool dst_gds=false;
    if (op->fill) {
        const uint32_t p[]={0,op->value};
#include "third_party/ps4-native-mac/dma_fill.inc"
        return;
    }
#include "third_party/ps4-native-mac/dma_copy.inc"
}
