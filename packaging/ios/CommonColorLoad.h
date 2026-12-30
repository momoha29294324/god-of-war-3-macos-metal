// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>

// Full GPU coverage is not asserted from the name or rectangle topology.
// Blending, clipping, scissor, stencil/depth rejection and shader discard
// can leave holes. Preserve a valid existing target; deterministically
// initialize a new allocation. Never read uninitialized backing.
static inline void g3CommonColorLoad(MTLRenderPassColorAttachmentDescriptor *color, BOOL initialized) {
    color.loadAction=initialized ? MTLLoadActionLoad : MTLLoadActionClear;
    if (!initialized) color.clearColor=MTLClearColorMake(0,0,0,0);
}



// Visual/debug retreat used by both hosts: non-preserving legacy passes
// deliberately make missing coverage visible. The old DontCare variant did
// not define uncovered pixels and is no longer used on either host.
static inline void g3LegacyColorLoad(MTLRenderPassColorAttachmentDescriptor *color, BOOL preserve) {
    color.loadAction=preserve ? MTLLoadActionLoad : MTLLoadActionClear;
    if (!preserve) color.clearColor=MTLClearColorMake(1,0,1,1);
}
