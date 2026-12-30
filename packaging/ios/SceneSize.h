// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "PlayAspect.h"
#include <stdbool.h>
#include <string.h>

// The game retains its authored layout. Only the full and half
// scene surfaces follow the player's request. Preserve odd pixel counts.
static inline bool g3ValidScene(G3PlayExtent size) {
    return size.width && size.height && size.width<=16384 && size.height<=16384;
}
static inline unsigned g3SceneComponent(const char **cursor) {
    const char *text=*cursor;
    unsigned value=0;
    if (!text) return 0;
    for (;*text>='0' && *text<='9';++text) {
        value=value*10+(*text-'0');
        if (value>16384) return 0;
    }
    *cursor=text;
    return value;
}
static inline unsigned g3ScenePixels(const char *text) {
    unsigned value=g3SceneComponent(&text);
    return value && !*text ? value : 0;
}
static inline bool g3ParseScene(const char *text,G3PlayExtent *size) {
    unsigned w=g3SceneComponent(&text);
    if (!w || *text++!='x') return false;
    unsigned h=g3ScenePixels(text);
    if (!h) return false;
    *size=(G3PlayExtent){w,h};
    return true;
}
static inline uint64_t g3PackScene(G3PlayExtent size) {
    return ((uint64_t)size.width<<32)|size.height;
}
static inline G3PlayExtent g3UnpackScene(uint64_t bits) {
    return (G3PlayExtent){(unsigned)(bits>>32),(unsigned)bits};
}
static inline bool g3SameSize(G3PlayExtent a,G3PlayExtent b) {
    return a.width==b.width && a.height==b.height;
}
static inline G3PlayExtent g3SceneTarget(G3PlayExtent guest,G3PlayExtent scene,G3PlayExtent logical) {
    if (!guest.width || !scene.width) return logical;
    if (g3SameSize(guest,logical)) return scene;
    if (logical.width==guest.width/2 && logical.height==guest.height/2)
        return (G3PlayExtent){(scene.width+1)/2,(scene.height+1)/2};
    return logical;
}
static inline unsigned g3SceneEdge(unsigned edge,unsigned logical,unsigned physical) {
    return (unsigned)(((uint64_t)edge*physical+logical/2)/logical);
}
static inline void g3ScalePixelUV(float *vertices,unsigned count,G3PlayExtent logical,G3PlayExtent physical) {
    if (g3SameSize(logical,physical)) return;
    for (unsigned i=0;i<count;++i) {
        vertices[5*i+3]*=(float)physical.width/logical.width;
        vertices[5*i+4]*=(float)physical.height/logical.height;
    }
}
// Direct three-vertex draws can use the same pixel-addressed resolve
// triangle as the post encoder. Leave normalized and material UVs alone.
static inline bool g3PixelTriangle(const void *data,unsigned stride,G3PlayExtent extent) {
    if (stride<2*sizeof(float)) return false;
    const float w=extent.width,h=extent.height;
    const float expected[][2]={{0,-h},{2*w,h},{0,h}};
    for (unsigned i=0;i<3;++i) {
        float uv[2];
        memcpy(uv,(const uint8_t *)data+i*stride,sizeof(uv));
        if (uv[0]!=expected[i][0] || uv[1]!=expected[i][1]) return false;
    }
    return true;
}
