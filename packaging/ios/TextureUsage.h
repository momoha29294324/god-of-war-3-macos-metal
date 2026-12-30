// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include <string.h>
#include "NativePlayDefaults.h"

// Verbatim MIT helper, seedds/nxnative 0c679a98; see third_party/nxnative/README.md.
#include "third_party/nxnative/dm/gfx/nvn/texture_pfv.inc"

typedef NS_ENUM(unsigned,G3TextureUsageMode) {
    G3TextureLegacy, G3TextureExactColor, G3TextureAdaptive,
};

static inline const char *g3TextureUsageName(G3TextureUsageMode mode) {
    return mode==G3TextureAdaptive ? "adaptive" : mode==G3TextureExactColor ? "exact-color" : "legacy";
}

// The Mac Play caller provides this default. Keep nil unchanged elsewhere.
static inline const char *g3MacPlayTextureRequest(const char *requested) {
    return requested ? requested : G3_NATIVE_PLAY_TEXTURE_DEFAULT;
}

static inline G3TextureUsageMode g3TextureUsageModeFor(const char *text,BOOL apple5,const char **reason) {
    *reason="none";
    if (!text || !strcmp(text,"legacy")) return G3TextureLegacy;
    if (strcmp(text,"exact-color") && strcmp(text,"adaptive")) {
        *reason="invalid-mode";
        return G3TextureLegacy;
    }
    if (!apple5) {
        *reason="requires-Apple5";
        return G3TextureLegacy;
    }
    return !strcmp(text,"adaptive") ? G3TextureAdaptive : G3TextureExactColor;
}

static inline BOOL g3BGRAColor(MTLPixelFormat format) {
    return format==MTLPixelFormatBGRA8Unorm || pf_srgb_linear(format)==MTLPixelFormatBGRA8Unorm;
}

static inline BOOL g3TextureSurfaceBytes(NSUInteger w,NSUInteger h,NSUInteger samples,NSUInteger *bytes) {
    NSUInteger pixels,slots;
    return w && h && samples && !__builtin_mul_overflow(w,h,&pixels) &&
           !__builtin_mul_overflow(pixels,samples,&slots) &&
           !__builtin_mul_overflow(slots,(NSUInteger)4,bytes);
}

// Private 2D GNM color surfaces only. This is not a hardware compression assertion.
static inline MTLTextureUsage g3TextureUsageForSurface(G3TextureUsageMode mode,BOOL apple5,
                                                         MTLTextureDescriptor *d,BOOL depth) {
    const MTLTextureUsage basic=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
    if (mode==G3TextureLegacy || !apple5 || depth || d.usage!=(basic|MTLTextureUsagePixelFormatView) ||
        d.storageMode!=MTLStorageModePrivate || d.mipmapLevelCount!=1 || d.arrayLength!=1 || d.depth!=1 ||
        !g3BGRAColor(d.pixelFormat) ||
        !((d.sampleCount==1 && d.textureType==MTLTextureType2D) ||
          (d.sampleCount==2 && d.textureType==MTLTextureType2DMultisample)))
        return d.usage;
    // Same native format, its linear/sRGB twin and read-swizzle-only bindings
    // need no PFV; legitimacy of a Metal texture view is a separate condition.
    return tex_need_pfv(d.pixelFormat,MTLPixelFormatBGRA8Unorm) ? d.usage : basic;
}
