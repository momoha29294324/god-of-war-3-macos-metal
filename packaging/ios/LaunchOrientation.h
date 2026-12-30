// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>

// As in TouchNX, a regular × regular phone window remains adaptive.
// A landscape phone commonly has regular width but compact height; checking
// just width would wrongly make support for portrait depend on rotation.
static inline BOOL g3CompactPhoneScene(UIWindowScene *scene) {
    UITraitCollection *traits = scene.traitCollection;
    UIUserInterfaceIdiom idiom = traits.userInterfaceIdiom;
    if (!scene || idiom == UIUserInterfaceIdiomUnspecified)
        idiom = UIDevice.currentDevice.userInterfaceIdiom;
    return idiom == UIUserInterfaceIdiomPhone &&
        !(traits.horizontalSizeClass == UIUserInterfaceSizeClassRegular &&
          traits.verticalSizeClass == UIUserInterfaceSizeClassRegular);
}

static inline UIInterfaceOrientationMask g3SceneOrientations(UIWindowScene *scene) {
    return g3CompactPhoneScene(scene) ? UIInterfaceOrientationMaskLandscape :
        (UIInterfaceOrientationMaskPortrait | UIInterfaceOrientationMaskLandscape);
}
