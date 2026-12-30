// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <math.h>
#include <stdint.h>

typedef struct { unsigned width, height; } G3PlayExtent;

#if G3_PLAY_ASPECT
G3PlayExtent g3PlayBoundExtent(void);
void g3PublishProjection(G3PlayExtent picture);
float g3CameraProjection(float *focalScale);
#endif

// Fit a preset to the current camera. Exact custom scene sizes bypass this
// calculation and retain the same projection and UI layout.
static inline G3PlayExtent g3PlayExtent(unsigned baseHeight, double w, double h) {
    if (!baseHeight || baseHeight>16384 || !isfinite(w) || !isfinite(h) || w<=0 || h<=0)
        return (G3PlayExtent){0};
    const double aspect=fmin(21.0/9.0,fmax(4.0/3.0,w>=h ? w/h : h/w));
    const unsigned baseWidth=baseHeight*16/9;
    if (aspect>16.0/9.0)
        return (G3PlayExtent){4u*(unsigned)round(baseHeight*aspect/4),baseHeight};
    return (G3PlayExtent){baseWidth,4u*(unsigned)round(baseWidth/aspect/4)};
}

static inline unsigned g3PlayBaseHeight(unsigned w,unsigned h) {
    // This checks the fixed logical VideoOut only, never a Metal scene size.
    if ((w|h)&3) return 0;
    if ((w==1280 && h>=720 && h<=960) || (h==720 && w>=1280 && w<=1680)) return 720;
    return 0;
}

static inline unsigned g3PlayPitch(unsigned width) { return (width+127u)&~127u; }

static inline float g3PlayFocalScale(unsigned width,unsigned height) {
    return fmaxf(1.0f,(float)(width*9)/(height*16));
}

static inline unsigned g3PlayOutputHeight(unsigned width,double viewWidth,double viewHeight) {
    if (!width || !(viewWidth>0 && viewHeight>0)) return 0;
    return (unsigned)round(width*(viewHeight/viewWidth));
}
