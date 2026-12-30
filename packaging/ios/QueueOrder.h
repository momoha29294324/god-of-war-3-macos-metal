// SPDX-License-Identifier: GPL-2.0-or-later
// PS4 Native ordering, adapted to the active Objective-C encoder. See
// third_party/ps4-native-mac/README.md for source ranges and attribution.
#pragma once
#import <Metal/Metal.h>
#define constexpr static const
#include "third_party/ps4-native-mac/ordering_types.inc"
#undef constexpr

static inline void orderedRender(id<MTL4RenderCommandEncoder> encoder) {
    struct { __unsafe_unretained id<MTL4RenderCommandEncoder> renc; } x={encoder};
#include "third_party/ps4-native-mac/ordering_render.inc"
}
static inline void orderedCompute(id<MTL4ComputeCommandEncoder> encoder) {
    struct { __unsafe_unretained id<MTL4ComputeCommandEncoder> cenc; } x={encoder};
#include "third_party/ps4-native-mac/ordering_compute.inc"
}

// GOW3rehooked's draw hazards distinguish vertex sampling from attachment
// loads. Metal 4 queue barriers apply to prior encoders. Maintain full guest
// visibility at the fragment stage, including untracked physical aliases.
// Fullscreen vertices use vertex_id or private uploads. Indexed draws also
// read guest buffers that earlier compute/blit encoders may have written.
static inline void g3OrderDraw(id<MTL4RenderCommandEncoder> encoder,BOOL indexed) {
    [encoder barrierAfterQueueStages:kAllStages beforeStages:MTLStageFragment
                  visibilityOptions:kGuestVisibility];
    if (indexed)
        [encoder barrierAfterQueueStages:MTLStageDispatch|MTLStageBlit beforeStages:MTLStageVertex
                      visibilityOptions:kGuestVisibility];
}

// A later draw in the same batch may be the first vertex texture reader.
static inline void g3OrderVertexImages(id<MTL4RenderCommandEncoder> encoder,BOOL *ordered) {
    if (*ordered) return;
    [encoder barrierAfterQueueStages:MTLStageVertex|MTLStageFragment beforeStages:MTLStageVertex
                  visibilityOptions:kGuestVisibility];
    *ordered=YES;
}
