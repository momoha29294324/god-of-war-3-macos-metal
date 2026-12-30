// SPDX-License-Identifier: GPL-2.0-or-later
// Fixed-byte-key maps use nxnative's unmodified nvn_hmap.h. Object ownership
// follows nxnative dm/gfx/nvn/nvn_mtl.m:1929-1931 at ae275e9e054fa902:
// each stored object is retained once and released on replacement or clear.
// The GNM worker is serial; these maps do not require a lock. A texture key
// interns descriptor bytes only: MetalReplay still checks every texture hit.
// Screen.m integration: add zero-initialized nvn_hmap ivars
// _materialKeys and _samplerStates. In dealloc, for each map call
// nvn_hm_clear(&map,g3DropPipeline), then free(map.keys) and free(map.vals).
#pragma once
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "third_party/nxnative/dm/gfx/nvn/nvn_hmap.h"

enum { G3MaterialKeyLimit=4096, G3MaterialSamplerLimit=1024 };

static inline void g3MaterialRelease(void *p) { if (p) CFRelease(p); }

static inline NSData *g3MaterialKey(nvn_hmap *cache,const uint32_t descriptor[8]) {
    if (!cache->klen) nvn_hm_init(cache,8*sizeof(uint32_t));
    NSData *key=(__bridge NSData *)nvn_hm_get(cache,descriptor);
    if (key) return key;
    key=[NSData dataWithBytes:descriptor length:8*sizeof(uint32_t)];
    if (!key) return nil;
    if (cache->n>=G3MaterialKeyLimit) nvn_hm_clear(cache,g3MaterialRelease);
    void *old=nvn_hm_put(cache,descriptor,(__bridge_retained void *)key);
    g3MaterialRelease(old);
    return key;
}

static inline id<MTLSamplerState> g3MaterialSampler(nvn_hmap *cache,const uint32_t descriptor[4]) {
    if (!cache->klen) nvn_hm_init(cache,4*sizeof(uint32_t));
    return (__bridge id<MTLSamplerState>)nvn_hm_get(cache,descriptor);
}

static inline void g3MaterialKeepSampler(nvn_hmap *cache,const uint32_t descriptor[4],id<MTLSamplerState> sampler) {
    if (!sampler) return;
    if (!cache->klen) nvn_hm_init(cache,4*sizeof(uint32_t));
    if (cache->n>=G3MaterialSamplerLimit) nvn_hm_clear(cache,g3MaterialRelease);
    void *old=nvn_hm_put(cache,descriptor,(__bridge_retained void *)sampler);
    g3MaterialRelease(old);
}
