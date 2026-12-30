// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>
#import "PlayAspect.h"
#import "PlayOutput.h"
#import "PlaySceneSettings.h"
#import "TouchPad.h"

static NSString *const G3OutputHeightKey=@"G3PrePlayOutputHeight";
static NSString *const G3MetalFXKey=@"G3SpatialMetalFX";

static NSString *const G3PictureAspectKey=@"G3PictureAspect";

typedef NS_ENUM(NSInteger,G3PictureAspect) {
    G3PictureFill, G3Picture16x9, G3Picture4x3
};

static inline G3PictureAspect g3MobileAspect(NSUserDefaults *defaults) {
    NSInteger value=[defaults integerForKey:G3PictureAspectKey];
    return value==G3Picture16x9 || value==G3Picture4x3 ? value : G3PictureFill;
}
static inline NSString *g3AspectLabel(G3PictureAspect aspect) {
    return @[@"铺满",@"16:9",@"4:3"][aspect];
}
static inline UIMenu *g3MobileAspectMenu(G3PictureAspect selected,void (^selectAspect)(G3PictureAspect)) {
    NSMutableArray *items=[NSMutableArray array];
    for (G3PictureAspect aspect=G3PictureFill;aspect<=G3Picture4x3;aspect++) {
        UIAction *item=[UIAction actionWithTitle:g3AspectLabel(aspect) image:nil identifier:nil handler:^(UIAction *action) {
            selectAspect(aspect);
        }];
        if (selected==aspect) item.state=UIMenuElementStateOn;
        [items addObject:item];
    }
    return [UIMenu menuWithTitle:[@"画面比例  ·  " stringByAppendingString:g3AspectLabel(selected)] children:items];
}

// The current viewport drives the live camera and scene presets. Only the
// launch value also determines the registered VideoOut allocation.
static inline CGSize g3PictureViewport(CGSize bounds,G3PictureAspect aspect) {
    if (aspect==G3PictureFill) return bounds;
    CGFloat ratio=aspect==G3Picture16x9 ? 16./9. : 4./3.;
    CGFloat h=MIN(bounds.height,bounds.width/ratio);
    return CGSizeMake(h*ratio,h);
}

static inline CGRect g3PictureFrame(CGRect bounds,UIEdgeInsets insets,G3PictureAspect aspect) {
    if (CGRectIsEmpty(bounds)) return CGRectZero;
    CGSize size=g3PictureViewport(bounds.size,aspect);
    if (bounds.size.width>=bounds.size.height)
        return CGRectMake(CGRectGetMidX(bounds)-size.width/2,CGRectGetMidY(bounds)-size.height/2,
                          size.width,size.height);

    // Keep the landscape picture above the portrait controls, even on tablets.
    CGRect upper=UIEdgeInsetsInsetRect(bounds,insets);
    if (CGRectIsEmpty(upper)) return CGRectZero;
    upper.size.height-=g3PortraitPadHeight(upper.size.height);
    G3PlayExtent game=g3PlayExtent(720,size.width,size.height);
    CGFloat scale=MIN(upper.size.width/game.width,upper.size.height/game.height);
    CGFloat w=game.width*scale,h=game.height*scale;
    return CGRectMake(CGRectGetMidX(upper)-w/2,upper.origin.y,w,h);
}

static inline unsigned g3MobileOutput(NSUserDefaults *defaults) {
    id height=[defaults objectForKey:G3OutputHeightKey];
    if (!height) return G3OutputDefaultHeight;
    for (unsigned i=0;i<G3OutputModeCount;++i)
        if ([@(g3OutputHeights[i]) isEqual:height]) return g3OutputHeights[i];
    return 0;
}

static inline NSInteger g3MobileScenePreset(NSUserDefaults *defaults) {
    return [defaults integerForKey:@"G3ScenePreset"] ?: G3SceneDefault;
}

static inline G3PlayExtent g3MobileSceneSize(UIView *view,G3PictureAspect aspect,NSInteger preset) {
    CGSize area=preset==G3SceneNative ? g3PictureFrame(view.bounds,view.safeAreaInsets,aspect).size :
                                       g3PictureViewport(view.bounds.size,aspect);
    return g3ScenePresetSize(preset,area,view.traitCollection.displayScale);
}

static inline UIMenu *g3MobileOutputMenu(unsigned selected,void (^selectHeight)(unsigned)) {
    NSMutableArray *items=[NSMutableArray array];
    for (unsigned i=0;i<G3OutputModeCount;++i) {
        unsigned height=g3OutputHeights[i];
        UIAction *item=[UIAction actionWithTitle:g3OutputLabel(height) image:nil identifier:nil handler:^(UIAction *action) {
            selectHeight(height);
        }];
        if (selected==height) item.state=UIMenuElementStateOn;
        [items addObject:item];
    }
    return [UIMenu menuWithTitle:[@"输出分辨率  ·  " stringByAppendingString:g3OutputLabel(selected)] children:items];
}
