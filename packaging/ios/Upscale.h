// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <MetalFX/MetalFX.h>
#include "PlayAspect.h"

typedef NS_ENUM(unsigned,G3UpscaleMode) {
    G3UpscaleOff, G3UpscaleSpatial, G3UpscaleTemporal, G3UpscaleHybrid
};
static const G3UpscaleMode G3UpscaleDefault=G3UpscaleSpatial;

static inline NSString *g3UpscaleLabel(G3UpscaleMode mode) {
    return @[@"关闭",@"空间超分",@"时域超分",@"混合超分"][mode];
}

static inline BOOL g3SupportsUpscale(id<MTLDevice> device,G3UpscaleMode mode) {
    if (mode>G3UpscaleHybrid) return NO;
    if ((mode==G3UpscaleSpatial || mode==G3UpscaleHybrid) &&
        ![MTLFXSpatialScalerDescriptor supportsMetal4FX:device]) return NO;
    return mode<G3UpscaleTemporal || [MTLFXTemporalScalerDescriptor supportsMetal4FX:device];
}

typedef struct { G3PlayExtent temporal; BOOL spatial; } G3UpscalePlan;

// Use the current scene width for the hybrid split, never the registered
// VideoOut size or the frame generator's working resolution.
static inline G3UpscalePlan g3UpscalePlan(G3UpscaleMode mode,unsigned iw,unsigned ih,unsigned w,unsigned h) {
    if (!iw || !ih || !w || !h || mode==G3UpscaleOff) return (G3UpscalePlan){0};
    if (mode==G3UpscaleSpatial) return (G3UpscalePlan){.spatial=YES};
    if (w<=iw) return (G3UpscalePlan){0};
    if (mode==G3UpscaleHybrid && w>2ull*iw) {
        return (G3UpscalePlan){{iw*2,ih*2},YES};
    }
    // An unusual custom aspect may only enlarge the horizontal axis.
    return (G3UpscalePlan){{w,MAX(h,ih)},NO};
}
