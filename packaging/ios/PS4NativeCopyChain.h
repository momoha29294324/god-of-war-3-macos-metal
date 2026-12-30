// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include "QueueOrder.h"

// Intentional format reinterpretation: do not sample, swizzle, or invoke sRGB.
// Keep Metal's existing texture->buffer->texture byte semantics. The buffer
// dependency replaces the second encoder's queue-stage barrier, not either
// copy; all other destination consumers still use their original barriers.
static inline void g3CopyDisplayFirst(id<MTL4ComputeCommandEncoder> copy,id<MTLTexture> src,
        MTLRegion region,id<MTLBuffer> bytes,NSUInteger row) {
    [copy copyFromTexture:src sourceSlice:0 sourceLevel:0 sourceOrigin:region.origin
        sourceSize:region.size toBuffer:bytes destinationOffset:0
        destinationBytesPerRow:row destinationBytesPerImage:0];
}
static inline void g3CopyDisplaySecond(id<MTL4ComputeCommandEncoder> copy,id<MTLBuffer> bytes,
        NSUInteger row,MTLRegion region,id<MTLTexture> output) {
    [copy copyFromBuffer:bytes sourceOffset:0 sourceBytesPerRow:row sourceBytesPerImage:0
        sourceSize:region.size toTexture:output destinationSlice:0 destinationLevel:0
        destinationOrigin:region.origin];
}
static inline void g3PS4CopyChainBarrier(id<MTL4ComputeCommandEncoder> copy) {
    [copy barrierAfterEncoderStages:MTLStageBlit beforeEncoderStages:MTLStageBlit
        visibilityOptions:MTL4VisibilityOptionDevice|MTL4VisibilityOptionResourceAlias];
}
