// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "../../gpu/shadps4/shader_recompiler/aux_layout.h"

// The guest block owns a full 768-byte upload slice. Metal only consumes
// the first G3_AUX_SCENE_SIZE bytes, including its own trailing alignment.
typedef struct {
    float viewport[4];
    uint32_t userData[16], bufferOffsets[10], motionParam;
    uint32_t sceneSize, logicalSceneSize, logicalImageSizes[128];
    uint32_t padding[31];
} G3GuestAux;

// C view of PS4Recomp's gcn_push_data. The C++ adapters check the imported
// header too. No dependency on the external compiler for a replay-only host.
typedef struct {
    float viewport[4];
    uint8_t buf_offsets[40];
    uint32_t buf_sizes[56];
} G3GcnAux;

#define CHECK_SCENE(index, name, type, offset, count, member) \
    _Static_assert(offsetof(G3GuestAux,member)==offset && \
        (!(count) || sizeof(((G3GuestAux *)0)->member)==(count)*sizeof(uint32_t)), #name);
G3_AUX_SCENE_FIELDS(CHECK_SCENE)
#undef CHECK_SCENE
#define CHECK_GCN(index, name, type, offset, count, member) \
    _Static_assert(offsetof(G3GcnAux,member)==offset && \
        (!(count) || sizeof(((G3GcnAux *)0)->member)==(count)*sizeof(uint32_t)), #name);
G3_AUX_GCN_FIELDS(CHECK_GCN)
#undef CHECK_GCN
_Static_assert(offsetof(G3GuestAux,padding)<=G3_AUX_SCENE_SIZE &&
               G3_AUX_SCENE_SIZE - offsetof(G3GuestAux,padding)<G3_AUX_ALIGNMENT &&
               G3_AUX_GCN_SIZE-sizeof(G3GcnAux)<G3_AUX_ALIGNMENT,"AUX trailing padding");
_Static_assert(sizeof(G3GuestAux)==768 && sizeof(G3GuestAux)>=G3_AUX_SCENE_SIZE &&
               sizeof(G3GcnAux)<=G3_AUX_GCN_SIZE, "AUX upload capacity");

static inline bool g3GcnBufferSize(G3GcnAux *aux, unsigned slot, size_t bytes) {
    if (slot>=sizeof(aux->buf_sizes)/sizeof(aux->buf_sizes[0]) || bytes>UINT32_MAX) return false;
    aux->buf_sizes[slot]=(uint32_t)bytes;
    return true;
}

// The shader indexes logicalImageSizes by unified descriptor binding, which
// can differ from the Metal texture slot. Zero requests the physical view.
static inline bool g3GuestDimensions(G3GuestAux *aux, size_t width, size_t height,
                                     size_t logicalWidth, size_t logicalHeight) {
    if (!width || !height || !logicalWidth || !logicalHeight ||
        width>UINT16_MAX || height>UINT16_MAX || logicalWidth>UINT16_MAX || logicalHeight>UINT16_MAX) return false;
    aux->sceneSize=(uint32_t)(width | (height<<16));
    aux->logicalSceneSize=(uint32_t)(logicalWidth | (logicalHeight<<16));
    return true;
}

// Unit-ratio helper for unscaled targets.
static inline bool g3GuestScene(G3GuestAux *aux, size_t width, size_t height) {
    return g3GuestDimensions(aux,width,height,width,height);
}
