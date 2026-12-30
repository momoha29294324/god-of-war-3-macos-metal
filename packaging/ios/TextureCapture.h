// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#import "TextureTrace.h"

// Owned exclusively by the PM4 producer, for at most one frame.
@interface G3TextureCapture : NSObject
- (void)observe:(id<MTLTexture>)image descriptor:(const uint32_t *)t fragment:(BOOL)fragment slot:(NSUInteger)slot;
- (void)exportAfterDrain;
@end

void g3TraceBindingFailure(const uint32_t *t,BOOL fragment,NSUInteger slot,NSInteger expected,NSInteger actual,
                           id<MTLTexture> surface,BOOL rejectedOwner);
