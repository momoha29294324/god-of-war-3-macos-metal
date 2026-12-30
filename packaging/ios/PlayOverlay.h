// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "PlayAspect.h"
#include <stdbool.h>
#include <string.h>

// The movie, menu vignette and fades are separate indexed quads.
// Keep the authored 16:9 projection for text and all other UI.
typedef enum { G3OverlayNone, G3OverlayCover, G3OverlayMovie } G3PlayOverlay;

static inline bool g3PlayMoviePair(uint64_t vs,uint64_t ps) {
    return vs==UINT64_C(0x389ff359a6600ae9) && ps==UINT64_C(0x389ff35920ae10eb);
}

static inline G3PlayOverlay g3PlayApplyOverlay(uint64_t vs,uint64_t ps,G3PlayExtent screen,G3PlayExtent picture,
                                              const void *positions,float vp[6]) {
    const bool movie=g3PlayMoviePair(vs,ps);
    const bool menu=vs==UINT64_C(0x042f13b5d3f8b18c) && ps==UINT64_C(0x042f13b53cf97b6a);
    const bool fade=vs==UINT64_C(0x4aec30af299c282c) && ps==UINT64_C(0x4aec30af92955845);
    const bool reveal=vs==UINT64_C(0x076e84f91d7d292e) && ps==UINT64_C(0x076e84f998e69113);
    if (!movie && !menu && !fade && !reveal) return G3OverlayNone;
    if (!g3PlayBaseHeight(screen.width,screen.height) ||
        !g3PlayBaseHeight(picture.width,picture.height) ||
        (picture.width==1280 && picture.height==720) ||
        vp[0]!=vp[1] || vp[2]!=-vp[3] ||
        2*vp[1]!=screen.width || 2*vp[3]!=screen.height) return G3OverlayNone;

    // Match the complete canvas, including the small overscan on the masks.
    // Most layers use the 32 x 18 canvas at X=400. The title reveal
    // uses a smaller origin-centered quad with a separate model matrix.
    const float center=reveal ? 0.f : 400.f;
    const float halfWidth=reveal ? 8.6245f : 16.f;
    const float halfHeight=reveal ? 4.8513f : 9.f;
    for (unsigned i=0;i<4;i++) {
        float xy[2];
        memcpy(xy,(const uint8_t *)positions+20*i,sizeof(xy));
        float x=center+((i==1 || i==2) ? halfWidth : -halfWidth);
        float y=(i&1) ? halfHeight : -halfHeight;
        if (!(fabsf(xy[0]-x)<0.05f && fabsf(xy[1]-y)<0.03f)) return G3OverlayNone;
    }
    // The guest centers the movie horizontally. The full-height world
    // composite on taller screens would stretch its 720 lines vertically.
    // Keep the center and restore the authored height before scene scaling.
    if (movie) {
        vp[2]*=720.f/picture.height;
        return G3OverlayMovie;
    }

    // Scale around the viewport center before logical -> physical mapping.
    // The original scissor crops the excess without changing the UVs.
    float scale=fmaxf(picture.width/1280.f,picture.height/720.f);
    vp[0]*=scale;
    vp[2]*=scale;
    return G3OverlayCover;
}
