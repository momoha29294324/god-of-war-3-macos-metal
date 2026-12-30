// SPDX-License-Identifier: GPL-2.0-or-later
// Adapter for nxnative clear state and Metal 4 attachment lifetimes.
#pragma once
#import <Metal/Metal.h>
#import "SceneTexture.h"
#include "third_party/nxnative/dm/gfx/nvn/nvn_depth_clear.h"

typedef struct {
#include "third_party/nxnative/dm/gfx/nvn/pass_clear.inc"
} G3Clear;

static inline G3Clear g3ClearValues(float depth,uint32_t stencil) {
    struct { int depth_mask, stencil_mask; float depth; uint32_t stencil; } clear={1,255,depth,stencil};
    const __typeof__(clear) *c=&clear;
    G3Clear R={0};
#include "third_party/nxnative/dm/gfx/nvn/pass_record.inc"
    return R;
}

// Narrow GNM adaptation of shadPS4 GetEffectiveDepthStencilState
// (vk_depth_stencil_state.h, eccbeae3, Copyright 2026 shadPS4 Emulator
// Project). The fixed-function Z test must be disabled, so stencil zfail
// can never depend on it. Keep both planes for any maintenance, pending
// clear, supported depth bounds or nonstandard depth/color controls.
static inline BOOL g3StencilOnly(uint32_t control,uint32_t render,uint32_t overrideWord,
                                 BOOL boundsSupported,BOOL pending) {
    return (control & 1) && !(control & 0xc0000006u) &&
           (!(control & 8) || !boundsSupported) && !render && !overrideWord && !pending;
}

// nxnative rp_begin / rp_flush: a pending clear belongs to the attachment,
// not the first primitive's scissor. With only a depth/stencil attachment
// and no explicit renderTargetWidth/Height the Metal pass covers the full
// texture. Draw bounds are guest pixels, including when the backing store
// has been scaled. Mixed attachments must also match physically (checked
// by geometry before calling this helper).
static inline BOOL g3CanFoldDepth(id<MTLTexture> pending,id<MTLTexture> depth,
                                  BOOL depthOnly,BOOL samplesDepth,
                                  unsigned width,unsigned height) {
    if (!pending || depth!=pending || samplesDepth || !width || !height) return NO;
    return depthOnly ? g3Contains(depth,width,height) : g3Matches(depth,width,height);
}

static inline void g3LoadPlanes(MTL4RenderPassDescriptor *pd,id<MTLTexture> t,BOOL depth,BOOL stencil,G3Clear R) {
    MTLPixelFormat pf=t.pixelFormat;
    pd.depthAttachment.texture=t;
#include "third_party/nxnative/dm/gfx/nvn/pass_load.inc"
}

static inline void g3LoadDepth(MTL4RenderPassDescriptor *pd,id<MTLTexture> t,BOOL stencil,G3Clear R) {
    g3LoadPlanes(pd,t,YES,stencil,R);
}

// The late interleaved quad run is short in GPU work despite its draw
// count. Delay only the optional scheduling cut, never an attachment,
// visibility or ownership transition. Revisit the cut at 256 total draws.
static inline BOOL g3KeepQuadRun(unsigned draws,BOOL query,BOOL submit) {
    return draws<256 && !query && !submit;
}

// A cleared 2048-square shadow map is sampled as soon as its casters
// finish. Give a single encoder room for the observed 345-draw group.
// This bound only delays optional scheduling, never a visibility fence.
static inline BOOL g3KeepShadowRun(unsigned draws,BOOL query,BOOL submit) {
    return draws<512 && !query && !submit;
}

// Splitting a multisampled pass spills every sample. Avoid paying for a
// short prefix (earlier passes in the segment also count toward the cut)
// or a short tail. Keep visibility and single-sample scheduling unchanged.
static inline unsigned g3SplitTail(unsigned threshold,unsigned draws,NSUInteger samples,BOOL query) {
    if (!threshold) return 0;
    if (samples<=1 || query) return MAX(threshold/4,16u);
    return draws<threshold ? 0 : MAX(threshold/2,16u);
}

// Amortize a terminal command over at least one normal 64-draw segment.
// An interval without its closing snapshot stays with the original flight.
static inline BOOL g3SealQueryPrefix(unsigned splits,unsigned used,unsigned reported) {
    return !splits && used>=64 && used==reported;
}

// A verified full replacement immediately follows this encoder. That kills
// both planes even when this encoder itself began with a clear. Otherwise
// store every bound plane, including read-only data needed by guest aliases.
static inline void g3EndDepth(id<MTL4RenderCommandEncoder> encoder,BOOL depth,BOOL stencil,BOOL replaced) {
    MTLStoreAction action=replaced ? MTLStoreActionDontCare : MTLStoreActionStore;
    if (depth) [encoder setDepthStoreAction:action];
    if (stencil) [encoder setStencilStoreAction:action];
}
