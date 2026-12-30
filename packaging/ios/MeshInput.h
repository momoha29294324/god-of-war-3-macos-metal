// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>

// Position is the start of an indexed mesh record. The GNM fetch program
// may expose several views of this same array, including float4 aliases
// of the position. Only fold fields entirely contained in every record.
static inline unsigned g3MeshField(uintptr_t base,unsigned stride,unsigned count,
                                  uintptr_t address,unsigned fieldStride,unsigned fieldCount,
                                  MTLVertexFormat type) {
    if (!base || (base&3) || address<base || stride!=fieldStride || count!=fieldCount ||
        !count || (stride!=20 && stride!=28 && stride!=32 && stride!=40)) return 0;
    uintptr_t offset=address-base;
    // Zero means an independent binding. Offset zero is a real alias.
    switch (type) {
        case MTLVertexFormatFloat4:
            return !offset ? 1 : 0;
        case MTLVertexFormatShort4Normalized:
            return offset==12 || (offset==20 && stride>=28) ? offset+1 : 0;
        case MTLVertexFormatUChar4Normalized:
            return (stride==32 || stride==40) && offset==stride-12 ? offset+1 : 0;
        case MTLVertexFormatShort4:
            return (stride==32 || stride==40) && offset==stride-8 ? offset+1 : 0;
        default:
            return 0;
    }
}
