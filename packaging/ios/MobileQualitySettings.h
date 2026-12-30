// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Foundation/Foundation.h>
#include "PrePlayGraphics.h"
#include "VideoColor.h"

static NSString *const G3SamplesKey=@"G3PrePlaySamples";
static NSString *const G3CameraShakeKey=@G3_CAMERA_SHAKE_KEY;

static inline NSArray<NSNumber *> *g3CameraShakeLevels(void) {
    return @[@0,@25,@50,@75,@100];
}

static inline G3PlayQuality g3MobileQuality(NSUserDefaults *defaults) {
    G3PlayQuality quality=g3LaunchQuality();
    id shake=[defaults objectForKey:G3CameraShakeKey];
    if ([shake isKindOfClass:NSNumber.class] &&
        CFGetTypeID((__bridge CFTypeRef)shake)!=CFBooleanGetTypeID() &&
        [g3CameraShakeLevels() containsObject:shake])
        quality.cameraShakePercent=[shake unsignedIntValue];
    id samples=[defaults objectForKey:G3SamplesKey];
    if ([samples isKindOfClass:NSNumber.class] &&
        CFGetTypeID((__bridge CFTypeRef)samples)!=CFBooleanGetTypeID() &&
        ([samples isEqual:@1] || [samples isEqual:@2]))
        quality.singleSample=[samples isEqual:@1];
    for (unsigned i=0;i<G3EffectCount;++i) {
        id value=[defaults objectForKey:@(g3EffectKeys[i])];
        if ([value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value)==CFBooleanGetTypeID())
            quality.enabled[i]=[value boolValue];
    }
    return quality;
}

static inline G3DisplaySettings g3MobileDisplay(NSUserDefaults *defaults) {
    G3DisplaySettings display=g3DisplayDefaults();
    for (unsigned i=0;i<G3ColorCount;++i) {
        id value=[defaults objectForKey:@(g3ColorOptions[i].key)];
        if ([value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value)!=CFBooleanGetTypeID() &&
            [value isEqual:@([value unsignedIntValue])] && g3ValidColor(i,[value unsignedIntValue]))
            display.value[i]=[value unsignedIntValue];
    }
    return display;
}

static inline void g3ResetMobileQuality(NSUserDefaults *defaults) {
    for (unsigned i=0;i<G3ColorCount;++i) [defaults removeObjectForKey:@(g3ColorOptions[i].key)];
    [defaults removeObjectForKey:G3SamplesKey];
    [defaults removeObjectForKey:G3CameraShakeKey];
    for (unsigned i=0;i<G3EffectCount;++i) [defaults removeObjectForKey:@(g3EffectKeys[i])];
}
