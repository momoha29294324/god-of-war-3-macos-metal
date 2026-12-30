// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include "PlayQuality.h"
#include "PlayFrameRate.h"
#include "RenderOptions.h"

static const char *const g3EffectKeys[G3EffectCount]={
    [G3Shadows]="G3_DYNAMIC_SHADOWS", [G3SSAO]="G3_SSAO",
    [G3MotionBlur]="G3_MOTION_BLUR", [G3DepthOfField]="G3_DEPTH_OF_FIELD",
    [G3Bloom]="G3_BLOOM", [G3SoftParticles]="G3_SOFT_PARTICLES",
    [G3ReduceTextures]="G3_REDUCE_TEXTURES"
};

#define G3_CAMERA_SHAKE_KEY "G3_CAMERA_SHAKE_PERCENT"
static inline unsigned g3CameraShakePercent(const char *value) {
    if (value) {
        if (!strcmp(value,"0")) return 0;
        if (!strcmp(value,"25")) return 25;
        if (!strcmp(value,"50")) return 50;
        if (!strcmp(value,"75")) return 75;
    }
    return 100;
}

static inline G3PlayQuality g3LaunchQuality(void) {
    G3PlayQuality quality={.singleSample=g3RenderSwitch("GOW3_NO_MSAA",true),
                           .cameraShakePercent=g3CameraShakePercent(getenv(G3_CAMERA_SHAKE_KEY))};
    for (unsigned i=0;i<G3EffectCount;++i)
        quality.enabled[i]=g3RenderSwitch(g3EffectKeys[i],i==G3Shadows || i==G3SSAO || i==G3ReduceTextures);
    return quality;
}

// fxDoF also composites the scene. Keep the draw and its color/depth
// inputs. Only zero the focus terms on a private copy of its constants.
static inline bool g3DisableFocus(void *bytes,size_t size) {
    if (size!=80) return false;
    float f[9];
    memcpy(f,bytes,sizeof(f));
    if (!(f[4]<0 && f[5]<0 && f[6]<0 && f[7]>0 && f[8]>.99f && f[8]<1.01f))
        return false;
    memset(bytes,0,2*sizeof(float));
    memset((unsigned char *)bytes+4*sizeof(float),0,4*sizeof(float));
    return true;
}
