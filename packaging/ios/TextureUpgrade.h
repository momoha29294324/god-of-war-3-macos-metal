// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "TextureUsage.h"
#import "QueueOrder.h"
#import "FrameGraph.h"

// Adapted from nxnative tex_upgrade and own_upgrade, 0c679a98.
// The GNM producer is serial. Allocate all replacement views before copying,
// retain old/new references to completion, then publish all names together.
// Failure is explicit and leaves old names untouched; never zero-fill.
typedef BOOL (^G3UsageValidate)(void);
typedef BOOL (^G3UsageEncode)(id<MTLTexture>,id<MTLTexture>,NSArray *);
typedef void (^G3UsagePublish)(id<MTLTexture>,NSArray *);
typedef id<MTLTexture> (^G3UsageAllocate)(MTLTextureDescriptor *);
typedef id<MTLTexture> (^G3UsageRequestedView)(id<MTLTexture>,MTLPixelFormat);

static inline id<MTLTexture> g3TextureRoot(id<MTLTexture> texture) {
    while (texture.parentTexture) texture=texture.parentTexture;
    return texture;
}

// GNM currently supplies only the BGRA8 layout pair for optimized render
// targets. The explicitly allowed RGBA8 reinterpretation is used by the
// host-only fixture and is not synthesized from a guest texture descriptor.
static inline BOOL g3TextureKnownUsageView(MTLPixelFormat base,MTLPixelFormat view) {
    return !tex_need_pfv(base,view) ||
        (base==MTLPixelFormatRGBA8Unorm && view==MTLPixelFormatRGBA8Uint);
}

static inline BOOL g3TextureUpgradeEligible(id<MTLTexture> base) {
    return base && (base.textureType==MTLTextureType2D || base.textureType==MTLTextureType2DArray) &&
        base.sampleCount==1 && base.storageMode==MTLStorageModePrivate &&
        !base.isSparse && !base.buffer && !base.iosurface &&
        !(base.usage&~(MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget|MTLTextureUsagePixelFormatView)) &&
        base.usage!=MTLTextureUsageUnknown;
}

static inline MTLTextureDescriptor *g3TextureUpgradeDescriptor(id<MTLTexture> base) {
    MTLTextureDescriptor *d = [MTLTextureDescriptor new];
    // nxnative tex_upgrade descriptor prefix, excluding its atomic special case.
    d.textureType = base.textureType; d.pixelFormat = base.pixelFormat; d.width = base.width; d.height = base.height; d.depth = base.depth;
    d.arrayLength = base.arrayLength; d.mipmapLevelCount = base.mipmapLevelCount; d.sampleCount = base.sampleCount;
    d.storageMode = base.storageMode; d.cpuCacheMode = base.cpuCacheMode; d.hazardTrackingMode = base.hazardTrackingMode;
    d.resourceOptions = base.resourceOptions; d.usage = base.usage | MTLTextureUsagePixelFormatView;
    d.allowGPUOptimizedContents=base.allowGPUOptimizedContents;
    d.swizzle=base.swizzle;
    return d;
}

static inline id<MTLTexture> g3TextureRebuildAlias(id<MTLTexture> view,id<MTLTexture> base,id<MTLTexture> next) {
    if (view==base) return next;
    // A nested storage-sharing swizzle can compose across two view objects.
    // Like the upstream immediate-parent rename, do not flatten unproven
    // channel mappings. A nested name blocks the transaction before copying.
    if (view.parentTexture!=base) return nil;
    NSUInteger level=view.parentRelativeLevel,slice=view.parentRelativeSlice;
    if (level>next.mipmapLevelCount || view.mipmapLevelCount>next.mipmapLevelCount-level ||
        slice>next.arrayLength || view.arrayLength>next.arrayLength-slice ||
        (view.textureType!=MTLTextureType2D && view.textureType!=MTLTextureType2DArray) ||
        !g3TextureKnownUsageView(next.pixelFormat,view.pixelFormat)) return nil;
    // Preserve the actual directly selected subresources and swizzle.
    return [next newTextureViewWithPixelFormat:view.pixelFormat textureType:view.textureType
                                        levels:NSMakeRange(level,view.mipmapLevelCount)
                                        slices:NSMakeRange(slice,view.arrayLength) swizzle:view.swizzle];
}

static inline id<MTLTexture> g3TextureUpgradeView(id<MTLTexture> asked,MTLPixelFormat format,NSArray *aliases,
    G3UsageAllocate allocate,G3UsageRequestedView requested,G3UsageValidate validate,G3UsageEncode encode,
    G3UsagePublish publish) {
    id<MTLTexture> old=g3TextureRoot(asked);
    if (!old || !g3TextureKnownUsageView(old.pixelFormat,format) || !validate()) return nil;
    if (!tex_need_pfv(old.pixelFormat,format) || (old.usage&MTLTextureUsagePixelFormatView))
        return requested(asked,format);
    if (!g3TextureUpgradeEligible(old) || !aliases.count) return nil;
    id<MTLTexture> next=allocate(g3TextureUpgradeDescriptor(old));
    if (!next) return nil;
    id<MTLTexture> requestedBase=g3TextureRebuildAlias(asked,old,next);
    id<MTLTexture> result=requestedBase ? requested(requestedBase,format) : nil;
    if (!result) return nil;
    NSMutableArray *rebuilt=[NSMutableArray arrayWithCapacity:aliases.count];
    for (id<MTLTexture> alias in aliases) {
        id<MTLTexture> v=g3TextureRebuildAlias(alias,old,next);
        if (!v) return nil;
        [rebuilt addObject:v];
    }
    NSArray *oldPins=[@[asked,old,next,requestedBase,result] arrayByAddingObjectsFromArray:aliases];
    NSArray *pins=[oldPins arrayByAddingObjectsFromArray:rebuilt];
    if (!validate() || !encode(old,next,pins) || !validate()) return nil;
    publish(next,rebuilt);
    return result;
}

static inline BOOL g3TextureCopyUsageUpgrade(id<MTL4CommandBuffer> cmds,id<MTLResidencySet> residency,
                                              id<MTLTexture> old,id<MTLTexture> next) {
    if (!cmds || !residency) return NO;
    [residency addAllocation:old];
    [residency addAllocation:next];
    id<MTL4ComputeCommandEncoder> b=[cmds computeCommandEncoder];
    if (!b) return NO;
    orderedCompute(b);
    G3_GRAPH(g3ProfileStart(b,'B',nil); g3GraphImage("copy",0,old); g3GraphImage("write",0,next));
    // nxnative tex_upgrade's slice×mip order. Only complete private 2D/2D-array
    // single-sample contents are admitted; no resolve, 3D, sparse or backing copy.
    for (NSUInteger l=0;l<old.mipmapLevelCount;++l)
        for (NSUInteger s=0;s<old.arrayLength;++s)
            [b copyFromTexture:old sourceSlice:s sourceLevel:l sourceOrigin:MTLOriginMake(0,0,0)
                    sourceSize:MTLSizeMake(MAX(old.width>>l,1u),MAX(old.height>>l,1u),1)
                     toTexture:next destinationSlice:s destinationLevel:l destinationOrigin:MTLOriginMake(0,0,0)];
    G3_GRAPH(g3ProfileEnd(b,0,'B'));
    [b endEncoding];
    return YES;
}
