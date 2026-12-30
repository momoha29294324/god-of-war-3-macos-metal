// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include <string.h>

// Same normal policy on both Apple hosts; only an exact opt-in takes
// pure-GPU resources away from the shared default.
static inline MTLStorageMode g3GPUTextureStorage(const char *value) {
    return value && !strcmp(value,"1") ? MTLStorageModePrivate : MTLStorageModeShared;
}

static inline NSUInteger g3ReadbackTexelSize(MTLPixelFormat f) {
    switch (f) {
        case MTLPixelFormatR8Unorm: case MTLPixelFormatR8Uint: return 1;
        case MTLPixelFormatBGRA8Unorm: case MTLPixelFormatBGRA8Unorm_sRGB:
        case MTLPixelFormatR32Float: case MTLPixelFormatRG16Float: return 4;
        default: return 0;
    }
}
