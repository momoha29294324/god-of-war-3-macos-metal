// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "LiveShader.h"
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Resolved descriptors are snapshots for one synchronous dispatch. Written
// buffers and images retain their original GCN slots; no descriptor is inferred
// from the shader ID. The caller supplies matching Metal 4 resources.
typedef struct {
    uint32_t descriptors[G3LiveDescriptorWords], flat[1024];
    unsigned buffers, images, flatSlots, writtenBuffers, writtenImages, flatWords;
    unsigned bufferAt[12], imageAt[G3StageTextureLimit];
    uint32_t threads[3];
    uint64_t bufferAddress[12];
    uint32_t bufferBytes[12];
} G3ComputeStage;

#ifdef __cplusplus
extern "C" {
#endif

typedef struct G3ComputeCache G3ComputeCache;
G3ComputeCache *g3ComputeCreate(void);
void g3ComputeDestroy(G3ComputeCache *);
bool g3ComputePrebake(G3ComputeCache *, int fd, uint64_t offset, uint64_t size, const uint8_t *expectedIndex);
// Borrow only the verified directory. The renderer owns a separate file reference.
void g3VisitPrebakedLibraries(const G3ComputeCache *,void *context,
    void (*visit)(void *,const uint8_t *,uint64_t,uint32_t,unsigned,uint64_t));
bool g3ComputeResolve(G3ComputeCache *,uint64_t program,const uint32_t shader[1024],
                      G3LiveRead read,void *opaque,G3ComputeStage *,G3LiveResult *,
                      char *error,size_t capacity);
#ifdef __cplusplus
}
#endif
