// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "TextureUpgrade.h"
#import "SceneTexture.h"
#import <objc/runtime.h>

enum { G3SurfacePreserve=0, G3SurfaceDiscardStale=1, G3SurfaceReplace=2 };
@interface G3TextureContent : NSObject { @public uint64_t epoch; }
@end
@implementation G3TextureContent
@end
static const char g3TextureContentTag;
static G3TextureContent *g3TextureContent(id<MTLTexture> texture) {
    return texture ? objc_getAssociatedObject(g3TextureRoot(texture),&g3TextureContentTag) : nil;
}
