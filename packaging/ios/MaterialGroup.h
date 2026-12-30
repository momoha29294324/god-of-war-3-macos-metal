// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include "LiveShader.h"
#include "third_party/nxnative/dm/gfx/nvn/nvn_hmap.h"

// Store the *resolution plan*, never the sampled texture or a guest pointer.
// A matching T# must still pass the surface, alias and physical-write checks.
enum { G3GroupWidth=8, G3GroupCount=64 };
typedef struct {
    NSData *plan;
    uint32_t words[G3GroupWidth*12];
    unsigned images,samplers;
    NSData *keys[G3GroupWidth];
    id<MTLSamplerState> states[G3GroupWidth];
} G3MaterialGroup;
typedef struct {
    G3MaterialGroup slots[G3GroupCount];
    uint64_t hits,lookups,reused;
} G3MaterialGroups;

static inline G3MaterialGroup *g3MaterialGroup(G3MaterialGroups *groups, NSData *plan,
                                               const G3Stage *s) {
    if (!s->images || s->images>G3GroupWidth || s->samplers>G3GroupWidth) return NULL;
    uint32_t key[12*G3GroupWidth];
    for (unsigned i=0;i<s->images;i++)
        memcpy(key+i*8,s->descriptors+s->imageAt[i],32);
    for (unsigned i=0;i<s->samplers;i++)
        memcpy(key+s->images*8+i*4,s->descriptors+s->samplerAt[i],16);
    unsigned bytes=s->images*32+s->samplers*16;
    G3MaterialGroup *entry=&groups->slots[nvn_hm_hash(key,bytes)%G3GroupCount];
    ++groups->lookups;
    if (entry->plan==plan && entry->images==s->images && entry->samplers==s->samplers &&
        !memcmp(entry->words,key,bytes)) {
        ++groups->hits;
        return entry;
    }
    entry->plan=plan;
    entry->images=s->images;
    entry->samplers=s->samplers;
    memcpy(entry->words,key,bytes);
    for (unsigned i=0;i<s->samplers;i++) entry->states[i]=nil;
    for (unsigned i=0;i<s->images;i++) {
        const uint32_t *t=key+8*i;
        // Only 2D tiled RGBA and tiled block formats can use the immutable
        // material cache. Exclude linear video/LUT, resolve and depth planes.
        unsigned tile=(t[3]>>20)&31, type=t[3]>>28, num=(t[1]>>26)&15;
        BOOL tile2D=(tile==10 || tile==14) && ((t[1]>>20)&63)==10 && !(t[3]&0xff000);
        entry->keys[i]=(type==9 && (num==0 || num==9) && (tile==13 || tile2D))
            ? [NSData dataWithBytes:t length:32] : nil;
    }
    return entry;
}
