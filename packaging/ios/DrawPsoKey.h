// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>

// The immutable library and variant map belong to the screen. All other
// descriptor inputs are here. Fully initialize the bytes used by nvn_hmap.
typedef struct {
    uint64_t vs,ps;
    uint32_t variant;
    uint16_t clip,interleavedQuad;
    uint32_t format,second,samples,blend,blend2,mask;
    uint32_t liveVS,livePS; // zero for an offline function, unique per screen otherwise
    uint32_t type[12];
    uint16_t stride[12],meshField[12]; // byte offset + 1 in stream zero, or independent
} G3PipelineKey;
_Static_assert(sizeof(G3PipelineKey)==152,"pipeline key must have no padding");

typedef struct {
    uint64_t vs,ps;
    uint32_t format,textured,samples,second,vertices,blend,vertexData;
    uint16_t texture;
    uint8_t directDepth,mapped;
} G3PostKey;
_Static_assert(sizeof(G3PostKey)==48,"post-pipeline key must have no padding");
