// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <MetalKit/MetalKit.h>
#include <math.h>

// Only the presentation drawable follows this setting. Zero uses the
// native pixel dimensions supplied by MetalKit for the current view.
static const unsigned g3OutputHeights[]={360,432,540,720,900,1080,0};
enum { G3OutputModeCount=sizeof(g3OutputHeights)/sizeof(g3OutputHeights[0]) };
enum { G3OutputDefaultHeight=1080 };

static inline NSString *g3OutputLabel(unsigned height) {
    return height ? [NSString stringWithFormat:@"%up",height] : @"原生";
}

static inline CGSize g3OutputPixels(CGSize rect,unsigned height,CGFloat scale) {
    if (rect.width<=0 || rect.height<=0) return CGSizeZero;
    if (!height) return CGSizeMake(round(rect.width*scale),round(rect.height*scale));
    return CGSizeMake(round(height*rect.width/rect.height),height);
}

static inline void g3ApplyOutput(MTKView *view,unsigned height) {
    if (!height) {
        if (view.autoResizeDrawable) return;
        // Re-enabling automatic sizing need not resize an unchanged view.
#if TARGET_OS_IOS
        // UIKit can report a zero preferredDrawableSize while the view
        // has an explicit drawable. Use the screen scale, not the scaled layer.
        CGSize rect=view.bounds.size;
        CGFloat scale=view.traitCollection.displayScale;
        view.drawableSize=g3OutputPixels(rect,0,scale);
#else
        view.drawableSize=view.preferredDrawableSize;
#endif
        view.autoResizeDrawable=YES;
        return;
    }
    if (view.autoResizeDrawable) view.autoResizeDrawable=NO;
    CGSize rect=view.bounds.size;
    if (rect.width<=0 || rect.height<=0) return;
    CGSize pixels=g3OutputPixels(rect,height,1);
    if (!CGSizeEqualToSize(view.drawableSize,pixels)) view.drawableSize=pixels;
}
