// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#import <objc/runtime.h>
#include "SceneSize.h"

// Key logical dimensions by storage, never by a physical width that could
// coincide with an unrelated render target, shadow or material.
static const char g3SceneTag;
static inline void g3TagScene(id<MTLTexture> texture,G3PlayExtent logical) {
#if G3_PLAY_ASPECT
    if (texture.width!=logical.width || texture.height!=logical.height)
        objc_setAssociatedObject(texture,&g3SceneTag,@(g3PackScene(logical)),OBJC_ASSOCIATION_RETAIN_NONATOMIC);
#else
    (void)texture; (void)logical;
#endif
}
static inline G3PlayExtent g3LogicalSize(id<MTLTexture> texture) {
#if G3_PLAY_ASPECT
    if (!texture) return (G3PlayExtent){0};
    NSNumber *tag=objc_getAssociatedObject(texture,&g3SceneTag);
    if (tag) return g3UnpackScene(tag.unsignedLongLongValue);
#endif
    return (G3PlayExtent){(unsigned)texture.width,(unsigned)texture.height};
}
static inline BOOL g3Matches(id<MTLTexture> texture,unsigned width,unsigned height) {
    return g3SameSize(g3LogicalSize(texture),(G3PlayExtent){width,height});
}
static inline BOOL g3Contains(id<MTLTexture> texture,unsigned width,unsigned height) {
    G3PlayExtent logical=g3LogicalSize(texture);
    return logical.width>=width && logical.height>=height;
}
