// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "TextureUpgrade.h"

// One pair of scratch planes per screen. A hit must name the exact source
// view, but a write through any sibling view invalidates the same storage.
typedef struct {
    __strong id<MTLTexture> source;
    BOOL mask;
} G3DepthResolve;

static inline BOOL g3DepthResolved(const G3DepthResolve *state,id<MTLTexture> source,BOOL mask) {
    return source && state->source==source && (!mask || state->mask);
}

static inline void g3DepthWritten(G3DepthResolve *state,id<MTLTexture> target,BOOL stencilOnly) {
    if (!state->source || g3TextureRoot(state->source)!=g3TextureRoot(target)) return;
    state->mask=NO;
    if (!stencilOnly) state->source=nil;
}
