// SPDX-License-Identifier: GPL-2.0-or-later
// With an iOS simulator booted, from the repository root:
// xcrun -sdk iphonesimulator clang -target arm64-apple-ios26.0-simulator -fobjc-arc -fblocks tests/ios_launcher_controls.m -framework UIKit -framework Foundation -framework QuartzCore -framework CoreGraphics -framework MetalKit -o /tmp/g3-controls-test
// xcrun simctl spawn booted /tmp/g3-controls-test
#import "../packaging/ios/Launcher.h"
#import "../packaging/ios/MobileOutputSettings.h"
#import "../packaging/ios/OverlaySettings.h"
#import "../packaging/ios/MobilePerformanceSettings.h"
#include <assert.h>

@interface G3SettingsPresenter : UIViewController
@property(nonatomic,strong) UIAlertController *confirmation;
@end
@implementation G3SettingsPresenter
- (void)presentViewController:(UIViewController *)controller animated:(BOOL)animated completion:(void (^)(void))completion {
    self.confirmation=(UIAlertController *)controller;
    if (completion) completion();
}
@end

static unsigned strength;
void g3_pad_set_vibration_percent(unsigned percent) { strength=percent; }

// simctl spawn does not create a UIApplication to route target/action events.
// Invoke the actual registered selector, including the sender for showTab:.
static void fire(UIControl *control, UIControlEvents event) {
    assert(control.allTargets.count==1);
    id target=control.allTargets.anyObject;
    NSArray *actions=[control actionsForTarget:target forControlEvent:event];
    assert(actions.count==1);
    SEL selector=NSSelectorFromString(actions.firstObject);
    NSMethodSignature *signature=[target methodSignatureForSelector:selector];
    NSInvocation *call=[NSInvocation invocationWithMethodSignature:signature];
    call.selector=selector;
    if (signature.numberOfArguments==3) [call setArgument:&control atIndex:2];
    [call invokeWithTarget:target];
}

static G3Launcher *openControls(CGRect frame) {
    G3Launcher *launcher=[[G3Launcher alloc] initWithFrame:frame];
    [launcher openSettings];
    UIButton *tab=[launcher valueForKey:@"input"];
    fire(tab,UIControlEventTouchUpInside);
    // A standalone view has no window providing a safe area.
    [launcher layoutSettings:frame unit:MIN(7,MIN(frame.size.height/100,frame.size.width/120))];
    UIView *controls=[launcher valueForKey:@"controls"];
    [controls setNeedsLayout];
    [controls layoutIfNeeded];
    assert(!CGRectIsEmpty(controls.bounds));
    assert(tab.selected && ![[launcher valueForKey:@"controls"] isHidden]);
    UIButton *edit=[controls valueForKey:@"edit"];
    UISlider *opacity=[controls valueForKey:@"opacity"];
    UISlider *feedback=[controls valueForKey:@"feedback"];
    UISlider *strengthSlider=[controls valueForKey:@"slider"];
    assert(CGRectContainsRect(controls.bounds,feedback.frame));
    assert(CGRectGetMaxY(strengthSlider.frame)<=CGRectGetMinY(feedback.frame)+.01);
    assert(CGRectGetMaxY(feedback.frame)<=CGRectGetMinY(opacity.frame)+.01);
    assert(CGRectContainsRect(controls.bounds,opacity.frame));
    for (UIView *view in controls.subviews)
        assert(![view.accessibilityIdentifier isEqual:G3PadSkinKey]);
    assert(CGRectContainsRect(controls.bounds,edit.frame) && edit.bounds.size.height>=44);
    assert(CGRectGetMaxY(edit.frame)<=CGRectGetMinY(strengthSlider.frame));
    return launcher;
}

static void checkStep(UIButton *button,NSString *expectedTitle) {
    assert(button.enabled==(expectedTitle!=nil));
    __block NSUInteger handlers=0;
    [button enumerateEventHandlers:^(UIAction *action,id target,SEL selector,UIControlEvents events,BOOL *stop) {
        if (!(events&UIControlEventTouchUpInside)) return;
        assert([action.title isEqual:expectedTitle]);
        handlers++;
    }];
    assert(handlers==(expectedTitle ? 1 : 0));
}

static void checkPictureAspect(NSUserDefaults *prefs) {
    [prefs removeObjectForKey:G3PictureAspectKey];
    [prefs removeObjectForKey:@"G3ScenePreset"];
    assert(g3MobileAspect(prefs)==G3PictureFill);
    [prefs setInteger:G3Picture4x3 forKey:G3PictureAspectKey];
    UIMenu *menu=g3MobileAspectMenu(g3MobileAspect(prefs),^(G3PictureAspect aspect) {});
    NSArray *labels=@[@"铺满",@"16:9",@"4:3"];
    assert(menu.children.count==labels.count);
    for (NSUInteger i=0;i<labels.count;i++) {
        UIAction *item=(UIAction *)menu.children[i];
        assert([labels[i] isEqual:item.title]);
        assert((item.state==UIMenuElementStateOn)==(i==G3Picture4x3));
    }
    [prefs removeObjectForKey:G3PictureAspectKey];

    CGRect phone=CGRectMake(10,12,912,420);
    assert(CGRectEqualToRect(g3PictureFrame(phone,UIEdgeInsetsZero,G3PictureFill),phone));
    for (G3PictureAspect aspect=G3Picture16x9;aspect<=G3Picture4x3;aspect++) {
        CGSize view=g3PictureViewport(phone.size,aspect);
        G3PlayExtent game=g3PlayExtent(720,view.width,view.height);
        assert(game.width==1280 && game.height==(aspect==G3Picture16x9 ? 720 : 960));
        CGRect video=g3PictureFrame(phone,UIEdgeInsetsZero,aspect);
        assert(fabs(CGRectGetMidX(video)-CGRectGetMidX(phone))<.01);
        assert(video.origin.y==phone.origin.y && video.size.height==phone.size.height);
        assert(fabs(video.size.width*game.height/game.width-video.size.height)<.01);
    }
    CGRect tablet=CGRectMake(0,0,1024,768);
    assert(CGRectEqualToRect(g3PictureFrame(tablet,UIEdgeInsetsZero,G3Picture16x9),CGRectMake(0,96,1024,576)));
    CGRect portrait=CGRectMake(0,0,768,860);
    UIEdgeInsets insets=UIEdgeInsetsMake(40,0,20,0);
    CGRect video=g3PictureFrame(portrait,insets,G3Picture4x3);
    assert(video.origin.y==40 && CGRectGetMidX(video)==384);
    assert(fabs(video.size.width/video.size.height-4./3.)<.001);
    assert(CGRectGetMaxY(video)<=840-g3PortraitPadHeight(800));

    assert(g3MobileScenePreset(prefs)==G3SceneDefault);
    assert(G3SceneDefault==540 && g3MobileOutput(prefs)==1080);
    NSArray *renderOrder=@[@360,@432,@540,@720,@1080,@(G3SceneNative)];
    assert([g3ScenePresets() isEqual:renderOrder]);
    [prefs setInteger:G3SceneNative forKey:@"G3ScenePreset"];
    [prefs setBool:YES forKey:@"G3AdaptiveScene"];
    assert(g3MobileScenePreset(prefs)==G3SceneNative);
    CGSize area=CGSizeMake(912,420);
    assert(g3SameSize(g3ScenePresetSize(G3SceneNative,area,3),(G3PlayExtent){2736,1260}));
    assert(g3SameSize(g3ScenePresetSize(G3SceneNative,g3PictureViewport(area,G3Picture4x3),3),(G3PlayExtent){1680,1260}));
    assert(g3SameSize(g3ScenePresetSize(1080,g3PictureViewport(area,G3Picture16x9),3),(G3PlayExtent){1920,1080}));
    NSArray *outputOrder=@[@360,@432,@540,@720,@900,@1080,@0];
    G3Launcher *picker=[[G3Launcher alloc] initWithFrame:CGRectMake(0,0,844,390)];
    for (G3LauncherChoice *choice in @[picker.aspect,picker.scene,picker.output,picker.metalFX,picker.rate,picker.overlay])
        assert(((UIButton *)[choice valueForKey:@"value"]).preferredMenuElementOrder==UIContextMenuConfigurationElementOrderFixed);
    for (NSUInteger i=0;i<outputOrder.count;i++) {
        unsigned height=[outputOrder[i] unsignedIntValue];
        [prefs setInteger:height forKey:G3OutputHeightKey];
        assert(g3MobileOutput(prefs)==height);
        UIMenu *menu=g3MobileOutputMenu(height,^(unsigned h){});
        assert(menu.children.count==outputOrder.count);
        assert([menu.children[i].title isEqual:g3OutputLabel(height)]);
        [picker.output show:g3OutputLabel(height) menu:menu];
        UIButton *left=[picker.output valueForKey:@"previous"], *right=[picker.output valueForKey:@"next"];
        checkStep(left,i>0 ? g3OutputLabel([outputOrder[i-1] unsignedIntValue]) : nil);
        checkStep(right,i+1<outputOrder.count ? g3OutputLabel([outputOrder[i+1] unsignedIntValue]) : nil);
        assert(((UIButton *)[picker.output valueForKey:@"value"]).preferredMenuElementOrder==UIContextMenuConfigurationElementOrderFixed);
    }
    [prefs removeObjectForKey:G3OutputHeightKey];
    [prefs removeObjectForKey:@"G3ScenePreset"];
    [prefs removeObjectForKey:@"G3AdaptiveScene"];

    for (NSValue *value in @[[NSValue valueWithCGSize:CGSizeMake(320,568)],
                             [NSValue valueWithCGSize:CGSizeMake(568,320)],
                             [NSValue valueWithCGSize:CGSizeMake(568,270)],
                             [NSValue valueWithCGSize:CGSizeMake(844,390)],
                             [NSValue valueWithCGSize:CGSizeMake(1024,768)]]) {
        CGSize size=value.CGSizeValue;
        CGRect frame=(CGRect){CGPointZero,size};
        G3Launcher *launcher=[[G3Launcher alloc] initWithFrame:frame];
        [launcher openSettings];
        [launcher.aspect show:@"4:3" menu:menu];
        [launcher layoutSettings:frame unit:MIN(7,MIN(size.height/100,size.width/120))];
        UIScrollView *display=(UIScrollView *)launcher.aspect.superview;
        assert(!display.hidden && !launcher.aspect.hidden);
        assert([[launcher.aspect valueForKeyPath:@"value.accessibilityValue"] isEqual:@"4:3"]);
        assert(fabs(CGRectGetMinY(launcher.scene.frame)-CGRectGetMaxY(launcher.aspect.frame))<.01);
        assert(!CGRectIntersectsRect(launcher.rate.frame,launcher.frameGen.frame));
        assert(!launcher.adaptive.hidden && [launcher.adaptive.accessibilityLabel isEqual:@"动态分辨率"]);
        assert(!CGRectIntersectsRect(launcher.rate.frame,launcher.adaptive.frame));
        assert(!CGRectIntersectsRect(launcher.adaptive.frame,launcher.frameGen.frame));
        assert(!CGRectIntersectsRect(launcher.adaptive.frame,launcher.metalFX.frame));
        assert(!CGRectIntersectsRect(launcher.frameGen.frame,launcher.overlay.frame));
        assert(CGRectGetMaxY(launcher.overlay.frame)<=display.contentSize.height);
        assert(CGRectGetMinY(launcher.metalFX.frame)>=CGRectGetMaxY(launcher.output.frame)-.01);
        assert(CGRectGetMinY(launcher.rate.frame)>=CGRectGetMaxY(launcher.metalFX.frame)-.01);
        UIButton *reset=[launcher valueForKey:@"resetButton"],*start=[launcher valueForKey:@"start"];
        assert([reset.currentTitle isEqual:@"恢复本页默认"]);
        assert(reset.superview==display && CGRectGetMinY(reset.frame)>=CGRectGetMaxY(launcher.overlay.frame));
        assert(CGRectGetMaxY(reset.frame)<=display.contentSize.height);
        assert(CGRectGetMinY(reset.frame)>CGRectGetMaxY(start.frame)-display.frame.origin.y);
        assert(display.contentSize.height>=display.bounds.size.height);
        [start layoutIfNeeded];
        assert(start.configuration.imagePadding==8);
        assert(fabs(start.configuration.image.size.height-start.titleLabel.font.capHeight)<=1);
        CGRect image=[start.imageView convertRect:start.imageView.bounds toView:start];
        CGRect title=[start.titleLabel convertRect:start.titleLabel.bounds toView:start];
        assert(CGRectGetMinX(title)-CGRectGetMaxX(image)>=7.9);
        // Simulate changes from the floating gear while this page is hidden.
        [prefs setInteger:2 forKey:@(g3ColorOptions[G3ShadowBoost].key)];
        fire([launcher valueForKey:@"effects"],UIControlEventTouchUpInside);
        [launcher layoutSettings:frame unit:3];
        G3LauncherQuality *quality=launcher.quality;
        [quality layoutIfNeeded];
        UILabel *restart=[quality valueForKey:@"restart"],*brightness=[quality valueForKey:@"brightness"];
        assert([restart.text isEqual:@"重启生效"] && [brightness.text isEqual:@"立即生效"]);
        __block unsigned boost=99;
        quality.applyColor=^(G3DisplaySettings settings) { boost=settings.value[G3ShadowBoost]; };
        unsigned switches=0,colors=0;
        for (UIView *item in quality.subviews) {
            if ([item isKindOfClass:UISwitch.class]) {
                assert(CGRectGetMaxY(item.frame)<=CGRectGetMinY(brightness.frame));
                ++switches;
            } else if ([item isKindOfClass:G3LauncherChoice.class] &&
                       CGRectGetMinY(item.frame)>=CGRectGetMaxY(brightness.frame)-.01) {
                assert(CGRectGetMaxY(item.frame)<=CGRectGetHeight(quality.bounds)+.01);
                G3LauncherChoice *choice=(G3LauncherChoice *)item;
                assert(colors<G3ColorCount && [choice.menu.title isEqual:g3ColorNames[colors]]);
                if (!colors) {
                    assert([[choice valueForKeyPath:@"value.accessibilityValue"] isEqual:@"中"]);
                    [(UIAction *)choice.menu.children.lastObject performWithSender:choice target:nil];
                    assert(boost==3);
                }
                ++colors;
            }
        }
        assert(switches==G3EffectCount && colors==G3ColorCount);
        assert(CGRectGetMaxY(quality.frame)<=CGRectGetMinY(reset.frame));
        [quality reset];
        assert(boost==1);
        UIButton *general=[launcher valueForKey:@"general"];
        fire(general,UIControlEventTouchUpInside);
        [launcher layoutSettings:frame unit:3];
        assert(reset.hidden && ![[launcher valueForKey:@"about"] isHidden]);
        assert(launcher.rate.hidden && launcher.frameGen.hidden && launcher.overlay.hidden);
        UIView *about=[launcher valueForKey:@"about"];
        [about layoutIfNeeded];
        NSArray<UILabel *> *values=[about valueForKey:@"values"];
        NSArray *contacts=@[@"南方",@"1132973525",@"313469214",@"可不能太乐"];
        for (NSUInteger i=0;i<contacts.count;i++) {
            assert([values[i+3].text isEqual:contacts[i]]);
            assert(CGRectContainsRect(about.bounds,values[i+3].frame));
        }
        assert(CGRectGetMaxY(about.frame)<=display.contentSize.height);
        fire([launcher valueForKey:@"diagnostics"],UIControlEventTouchUpInside);
        [launcher layoutSettings:frame unit:3];
        assert(!launcher.exportLogs.superview.hidden);
        assert([launcher.exportLogs.currentTitle isEqual:@"导出日志"]);
        assert(CGRectGetMinY(launcher.exportLogs.frame)>=CGRectGetMaxY(launcher.audio.frame));
        assert(launcher.exportLogs.bounds.size.height>=44);
        assert(CGRectContainsRect(launcher.exportLogs.superview.bounds,launcher.exportLogs.frame));
        assert(CGRectGetMinY(reset.frame)>=CGRectGetMaxY(launcher.exportLogs.superview.frame));
    }
}

int main(void) { @autoreleasepool {
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    [prefs removeObjectForKey:@"ShowGameFPS"];
    [prefs removeObjectForKey:G3FPSOnlyKey];
    assert(g3OverlayMode(prefs)==G3OverlayFPS);
    for (G3OverlayMode mode=G3OverlayOff;mode<=G3OverlayPerformance;mode++) {
        g3SelectOverlay(prefs,mode);
        assert(g3OverlayMode(prefs)==mode);
    }
    [prefs removeObjectForKey:@"ShowGameFPS"];
    [prefs removeObjectForKey:G3FPSOnlyKey];
    assert([g3AboutCommit(@"123456abcdef") isEqual:@"123456"]);
    assert([g3AboutCommit(@"123456abcdef+dirty") isEqual:@"123456+dirty"]);
    assert([g3AboutBuildTime(nil) isEqual:@"—"]);
    assert(![g3AboutBuildTime(@"2026-12-28T09:00:00Z") isEqual:@"—"]);
    assert([g3AboutDevice() containsString:UIDevice.currentDevice.systemVersion]);
    for (NSString *key in @[G3PerformanceDiagnosticsKey,G3AudioDiagnosticsKey]) [prefs removeObjectForKey:key];
    setenv("G3_METAL_STATS","1",1);
    setenv("GOW3_AUDIO_STATS","1",1);
    assert(g3PerformanceDiagnosticsChoice(prefs)==0 && !g3PerformanceDiagnosticsOn(prefs));
    assert(g3AudioDiagnosticsChoice(prefs)==0 && !g3AudioDiagnosticsOn(prefs));
    [prefs setBool:YES forKey:G3PerformanceDiagnosticsKey];
    [prefs setBool:YES forKey:G3AudioDiagnosticsKey];
    assert(g3PerformanceDiagnosticsOn(prefs) && g3AudioDiagnosticsOn(prefs));
    for (NSString *key in @[G3PerformanceDiagnosticsKey,G3AudioDiagnosticsKey]) [prefs removeObjectForKey:key];
    unsetenv("G3_METAL_STATS"); unsetenv("GOW3_AUDIO_STATS");
    checkPictureAspect(prefs);
    [prefs removeObjectForKey:@"G3QuickOpacity"];
    [prefs removeObjectForKey:G3RumbleEnabledKey];
    [prefs removeObjectForKey:G3RumbleStrengthKey];
    [prefs removeObjectForKey:G3ButtonFeedbackKey];
    [prefs removeObjectForKey:G3PadSkinKey];
    [prefs setInteger:540 forKey:@"G3ScenePreset"];
    openControls(CGRectMake(0,0,568,270));
    G3Launcher *launcher=openControls(CGRectMake(0,0,320,568));
    assert(g3SavedSkin()==&g3PadSkins[2]);
    UISwitch *toggle=[launcher valueForKeyPath:@"controls.rumble"];
    UISlider *slider=[launcher valueForKeyPath:@"controls.slider"];
    UISlider *feedback=[launcher valueForKeyPath:@"controls.feedback"];
    assert(feedback.value==1 && [feedback.accessibilityValue isEqual:@"100%"]);
    feedback.value=.736f;
    fire(feedback,UIControlEventValueChanged);
    assert(fabs(g3ButtonFeedbackIntensity()-.74)<.0001 && [feedback.accessibilityValue isEqual:@"74%"]);
    assert(toggle.on && slider.enabled && slider.value==100 && strength==100);
    assert(CGRectContainsRect(slider.superview.bounds,slider.frame));
    UISlider *opacity=[launcher valueForKeyPath:@"controls.opacity"];
    assert(opacity.value==.4f && CGRectContainsRect(opacity.superview.bounds,opacity.frame));
    assert(!CGRectIntersectsRect(opacity.frame,slider.frame));
    opacity.value=.5;
    fire(opacity,UIControlEventValueChanged);
    assert([prefs floatForKey:@"G3QuickOpacity"]==.5);
    slider.value=37;
    fire(slider,UIControlEventValueChanged);
    assert(strength==37 && [slider.accessibilityValue isEqual:@"37%"]);
    toggle.on=NO;
    fire(toggle,UIControlEventValueChanged);
    assert(!slider.enabled && strength==0);

    launcher=openControls(CGRectMake(0,0,844,390));
    g3SaveSkin(&g3PadSkins[3]);
    [launcher openSettings];
    [launcher openControlSettings];
    assert(![[launcher valueForKey:@"controls"] isHidden]);
    assert(g3SavedSkin()==&g3PadSkins[3]);
    toggle=[launcher valueForKeyPath:@"controls.rumble"];
    slider=[launcher valueForKeyPath:@"controls.slider"];
    assert(!toggle.on && !slider.enabled && slider.value==37 && strength==0);
    feedback=[launcher valueForKeyPath:@"controls.feedback"];
    assert(feedback.enabled && feedback.value==.74f);
    feedback.value=0;
    fire(feedback,UIControlEventValueChanged);
    assert(g3ButtonFeedbackIntensity()==0 && [feedback.accessibilityValue isEqual:@"0%"]);
    toggle.on=YES;
    fire(toggle,UIControlEventValueChanged);
    assert(slider.enabled && strength==37);
    slider.value=0;
    fire(slider,UIControlEventValueChanged);
    assert(strength==0);
    launcher=openControls(CGRectMake(0,0,390,844));
    feedback=[launcher valueForKeyPath:@"controls.feedback"];
    assert(feedback.value==0);
    toggle=[launcher valueForKeyPath:@"controls.rumble"];
    slider=[launcher valueForKeyPath:@"controls.slider"];
    assert(toggle.on && slider.value==0 && strength==0);
    toggle.on=NO;
    fire(toggle,UIControlEventValueChanged);
    __block BOOL editRequested=NO;
    launcher.editLayout=^{ editRequested=YES; };
    fire([launcher valueForKeyPath:@"controls.edit"],UIControlEventTouchUpInside);
    assert(editRequested);
    G3SettingsPresenter *presenter=[G3SettingsPresenter new];
    presenter.view=launcher;
    [launcher reset];
    UIAlertController *confirmation=presenter.confirmation;
    assert([confirmation.title isEqual:@"恢复本页默认？"] && [confirmation.message containsString:@"操控"]);
    assert(confirmation.actions.count==2 && confirmation.actions[0].style==UIAlertActionStyleCancel &&
           confirmation.actions[1].style==UIAlertActionStyleDestructive);
    assert(!toggle.on && feedback.value==0 && slider.value==0);
    [launcher restorePage:[launcher valueForKey:@"input"]];
    assert(feedback.value==1 && g3ButtonFeedbackIntensity()==1);
    assert(g3SavedSkin()==&g3PadSkins[3]); // This page no longer owns the skin setting.
    assert(toggle.on && slider.enabled && slider.value==100 && strength==100);
    assert([prefs integerForKey:@"G3ScenePreset"]==540);
    assert([prefs floatForKey:@"G3QuickOpacity"]==.4f);
    __block BOOL resumed=NO;
    launcher.returnToGame=^{ resumed=YES; };
    [launcher openSettings];
    UIButton *start=[launcher valueForKey:@"start"];
    assert(start.enabled && start.configuration.image && [start.currentTitle isEqual:@"继续游戏"]);
    fire(start,UIControlEventTouchUpInside);
    assert(resumed && !launcher.returnToGame);
    [prefs removeObjectForKey:@"G3ScenePreset"];
    return 0;
} }
