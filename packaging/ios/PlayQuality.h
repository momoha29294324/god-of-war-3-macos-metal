// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef G3_PLAY_QUALITY_H
#define G3_PLAY_QUALITY_H
#include <stdbool.h>

// Shared by the Play host and the qualified AOT units. Publish once before
// starting guest threads. The renderer never filters individual shaders.
typedef enum {
    G3Shadows, G3SSAO, G3MotionBlur, G3DepthOfField, G3Bloom, G3SoftParticles, G3ReduceTextures,
    G3EffectCount
} G3Effect;

typedef struct {
    bool singleSample;
    bool enabled[G3EffectCount];
    unsigned cameraShakePercent;
} G3PlayQuality;

extern G3PlayQuality g3ActiveQuality;
#endif
