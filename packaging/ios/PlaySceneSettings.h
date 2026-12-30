// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include "SceneSize.h"

// The preset describes the limit when dynamic sizing is enabled.
enum { G3SceneNative=-1, G3SceneDefault=540 };

static inline NSArray<NSNumber *> *g3ScenePresets(void) {
    return @[@360,@432,@540,@720,@1080,@(G3SceneNative)];
}

static inline NSString *g3SceneLabel(NSInteger preset) {
    if (preset==G3SceneNative) return @"原生";
    return [NSString stringWithFormat:@"%ldp",(long)preset];
}

// The display area is in points. Use its backing scale, never a drawable
// already scaled by the independent output resolution selector.
static inline G3PlayExtent g3ScenePresetSize(NSInteger preset,CGSize area,CGFloat scale) {
    if (preset!=G3SceneNative) return g3PlayExtent((unsigned)preset,area.width,area.height);
    double w=round(area.width*scale),h=round(area.height*scale);
    if (!(w>=1 && h>=1 && w<=16384 && h<=16384)) return (G3PlayExtent){0};
    return (G3PlayExtent){(unsigned)w,(unsigned)h};
}
