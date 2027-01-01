// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <TargetConditionals.h>

enum {
    G3StageTextureLimit = 16,
    // Twelve four-word buffers, sixteen eight-word images and sixteen
    // four-word samplers can all be present in the same stage.
    G3LiveDescriptorWords = 12 * 4 + G3StageTextureLimit * (8 + 4),
};

// One nibble per color target, shared by the shader resolver and Metal pass.
static inline uint32_t g3ColorWriteMask(const uint32_t *context) {
    return context[0x8e] & context[0x8f]; // CB_TARGET_MASK & CB_SHADER_MASK
}

// Live and packaged programs feed the same argument-table encoder. Descriptors
// belong to one synchronous replay call and are never retained in the cache.
typedef struct {
    uint32_t descriptors[G3LiveDescriptorWords];
    bool mapped, textureMismatch, clipDisabled;
    uint32_t viewport[4];
    uint32_t attributes[12][4];
    unsigned attributeCount, buffers, images, samplers, base, incompatible;
    int8_t vertexSGPR,instanceSGPR;
    // Scratch storage is separate per stage and consumed in this draw.
    const uint32_t *flat, *clipPlanes;
    unsigned flatSlots, flatWords, planeSlots;
    unsigned bufferAt[12], imageAt[G3StageTextureLimit], samplerAt[G3StageTextureLimit];
} G3Stage;

// ps4_gnm_draw.mm BindResources. The translated loads account for
// address & 3 themselves. Allocate whole dwords but expose the exact limit.
static inline bool g3LiveBufferRange(uintptr_t *address,size_t *bytes,uint32_t *limit) {
    size_t offset=*address&3u;
    if (*bytes>UINT32_MAX-offset) return false;
    *limit=(uint32_t)(*bytes+offset);
    *address-=offset;
    if (offset) *bytes=(*limit+3ull)&~3ull;
    return true;
}

#ifdef __cplusplus
extern "C" {
#endif
#if TARGET_OS_OSX
enum { G3LiveCacheLimit = 4096 };
#else
enum { G3LiveCacheLimit = 512 };
#endif
// A cache probe must not translate a different specialization just because
// the same program once needed a live variant.
typedef enum { G3LiveLookupOnly, G3LiveCompileIfMissing } G3LiveMode;
typedef struct G3LiveCache G3LiveCache;
typedef bool (*G3LiveRead)(void *,uint64_t,void *,uint64_t);
typedef struct {
    uint32_t token;
    const char *source; // valid until the next call on this serial worker
    bool translated;
    const void *library; // borrowed for this call, like source
    size_t librarySize;
    void *entry;
    uint64_t program;
    unsigned slot; // bounded by G3LiveCacheLimit, reused only on LRU eviction
    const void *record; // borrowed; publish only after the corresponding draw is encoded
    size_t recordSize;
    bool restoredFromDisk;
    bool singleSampleLibrary;
} G3LiveResult;

G3LiveCache *g3LiveCreate(void);
// Set once, before resolving the first draw on the serial worker.
void g3LiveSingleSample(G3LiveCache *,bool enabled);
void g3LiveRecordCaching(G3LiveCache *,bool enabled);
bool g3LiveAddRecord(G3LiveCache *,const void *,size_t);
void g3LiveDestroy(G3LiveCache *);
bool g3LivePrebake(G3LiveCache *, int fd, uint64_t fileOffset, uint64_t size, const uint8_t *expectedIndex);
const char *g3LiveFallbackSource(G3LiveResult result);
bool g3LiveReemitForSingleSample(G3LiveCache *,G3LiveResult *);
bool g3LiveResolve(G3LiveCache *,G3LiveMode mode,bool vertex,uint64_t id,const uint32_t context[1024],
                   const uint32_t shader[1024],G3LiveRead read,void *opaque,G3Stage *stage,
                   G3LiveResult *result,char *error,size_t capacity);
#ifdef __cplusplus
}
#endif
