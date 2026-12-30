// SPDX-License-Identifier: GPL-2.0-or-later
// Replay-local argument tables and submission-owned data, following
// nxnative nvn_mtl.m:1548-1552,3771,16156-16173,16328 at 0c679a9.
// These byte offsets are the existing GNM post-shader ABI.
#pragma once
#import "MetalReplay.h"
#include "GuestAux.h"
#include <stddef.h>
#include <string.h>

typedef struct {
    G3GuestAux aux;
    uint32_t color[128], sizes[64];
    float vertices[20];
} G3PostData;

_Static_assert(offsetof(G3PostData,color)==768 && offsetof(G3PostData,sizes)==1280 &&
               offsetof(G3PostData,vertices)==1536 && sizeof(G3PostData)==1616,"post constants ABI");

// The single-input depth pass uses integer reads at the raster position.
// Its resolved source and output must share a physical pixel grid. The
// depth/stencil pass instead samples normalized UVs computed in guest space.
static inline bool g3PostDepthCoordinates(G3GuestAux *aux,bool stencil,
                                         size_t width,size_t height) {
    if (stencil) return true;
    if (width!=(aux->sceneSize&0xffffu) || height!=(aux->sceneSize>>16)) return false;
    return g3GuestScene(aux,width,height);
}

static inline void g3PostBind(id<MTL4ArgumentTable> table,MTLGPUAddress gpu,BOOL vertices) {
    [table setAddress:gpu atIndex:0];
    [table setAddress:gpu+offsetof(G3PostData,color) atIndex:1];
    [table setAddress:gpu+offsetof(G3PostData,color) atIndex:2];
    [table setAddress:gpu+offsetof(G3PostData,sizes) atIndex:25];
    if (vertices) [table setAddress:gpu+offsetof(G3PostData,vertices) atIndex:3];
}

static inline BOOL g3PostUpload(G3MetalReplay *replay,id<MTL4ArgumentTable> table,
                                const G3PostData *data,BOOL vertices) {
    if (!table) return NO;
    G3Range r=[replay allocate:sizeof(*data)];
    if (!r.contents || !r.gpuAddress || r.gpuAddress%G3_AUX_ALIGNMENT || r.length<sizeof(*data)) return NO;
    memcpy(r.contents,data,sizeof(*data));
    g3PostBind(table,r.gpuAddress,vertices);
    return YES;
}
