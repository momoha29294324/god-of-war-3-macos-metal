// SPDX-License-Identifier: GPL-2.0-or-later
// With an iOS simulator booted, from the repository root:
// xcrun -sdk iphonesimulator clang -target arm64-apple-ios26.0-simulator -fobjc-arc -fblocks tests/ios_touch_editor.m -framework UIKit -framework CoreGraphics -framework QuartzCore -framework Foundation -framework GameController -o /tmp/g3-pad-test
// xcrun simctl spawn booted /tmp/g3-pad-test
#import "../packaging/ios/QuickMenu.h"
#import "../packaging/ios/TouchPad.m"
#import "../packaging/ios/FPSHUD.h"
#import "ios_touch_keys.h"
#include <assert.h>

static uint32_t buttons;
static unsigned inputs;
void g3_queue_pad_tap(uint32_t mask) { assert(mask==BTN_CROSS); }
void g3_clear_pad_taps(uint32_t mask) {}
void g3_queue_pad_swipe(uint8_t x,uint8_t y) { assert(0 && "unexpected swipe"); }
void g3_clear_pad_swipe(void) {}
void g3_set_pad(uint32_t mask,uint8_t lx,uint8_t ly,uint8_t rx,uint8_t ry) {
    buttons=mask;
    if (mask || lx!=128 || ly!=128 || rx!=128 || ry!=128) inputs++;
}

@interface TestFinger : UITouch
@property(nonatomic) CGPoint point;
@end
@implementation TestFinger
- (CGPoint)locationInView:(UIView *)view { return self.point; }
@end

@interface TestDrag : UIPanGestureRecognizer
@property(nonatomic) UIGestureRecognizerState phase;
@property(nonatomic) CGPoint delta;
@end
@implementation TestDrag
- (UIGestureRecognizerState)state { return _phase; }
- (CGPoint)translationInView:(UIView *)view { return _delta; }
@end

static void checkOverlayIcon(G3PerformanceHUDView *view,CGFloat scale) {
    UILabel *label=[view valueForKey:@"metrics"];
    NSTextAttachment *icon=[label.attributedText attribute:NSAttachmentAttributeName atIndex:0 effectiveRange:NULL];
    assert(icon);
    // Render the actual row, including its narrow-screen transform, without the dark backing.
    UIColor *background=view.backgroundColor;
    view.backgroundColor=nil;
    UIGraphicsImageRendererFormat *format=[UIGraphicsImageRendererFormat defaultFormat];
    format.scale=scale;
    UIGraphicsImageRenderer *renderer=[[UIGraphicsImageRenderer alloc] initWithSize:view.bounds.size format:format];
    UIImage *image=[renderer imageWithActions:^(UIGraphicsImageRendererContext *context) {
        [view.layer renderInContext:context.CGContext];
    }];
    view.backgroundColor=background;
    size_t width=CGImageGetWidth(image.CGImage),height=CGImageGetHeight(image.CGImage);
    CGColorSpaceRef color=CGColorSpaceCreateDeviceRGB();
    CGContextRef bitmap=CGBitmapContextCreate(NULL,width,height,8,width*4,color,
        kCGImageAlphaPremultipliedLast|kCGBitmapByteOrder32Big);
    assert(bitmap);
    CGContextDrawImage(bitmap,CGRectMake(0,0,width,height),image.CGImage);
    const uint8_t *pixels=CGBitmapContextGetData(bitmap);
    size_t top[]={height,height},bottom[]={0,0};
    CGFloat space=[@" " sizeWithAttributes:@{NSFontAttributeName:label.font}].width;
    CGFloat split=[label convertPoint:CGPointMake(icon.bounds.size.width+space/2,0) toView:view].x*image.scale;
    NSRange thermal=NSMakeRange(0,[label.text rangeOfString:@"  "].location);
    CGFloat end=[[label.attributedText attributedSubstringFromRange:thermal] size].width;
    CGFloat limit=[label convertPoint:CGPointMake(end,0) toView:view].x*image.scale;
    assert(limit<width);
    for (size_t y=0;y<height;y++) for (size_t x=0;x<limit;x++) {
        if (pixels[(y*width+x)*4+3]<128) continue;
        NSUInteger part=x<split ? 0 : 1;
        top[part]=MIN(top[part],y); bottom[part]=MAX(bottom[part],y+1);
    }
    assert(bottom[0]>top[0] && bottom[1]>top[1]);
    // Compare visible pixels, including baseline, rather than attachment boxes.
    assert(labs((long)top[0]-(long)top[1])<=1);
    assert(labs((long)bottom[0]-(long)bottom[1])<=1);
    assert(labs((long)(bottom[0]-top[0])-(long)(bottom[1]-top[1]))<=1);
    CGContextRelease(bitmap); CGColorSpaceRelease(color);
}

static void checkOverlay(void) {
    G3PerformanceHUDView *view=[G3PerformanceHUDView new];
    [view setValue:@NO forKey:@"chinese"];
    G3HUDFrame frame={.displayPrimary=true,.displayFPS=59.9,.originalFPS=30,.frameGen=true,
        .slowPercent=1.2,.gpu={56,15.25,3.5},
        .size=g3VideoOutSize(960,540),.drawableSize=g3VideoOutSize(1920,1080)};
    G3HUDSystemMetrics metrics={.cpu=22,.memoryGiB=1.25};
    [view setFrameSample:frame system:metrics];
    CGSize size=[view fitWithinWidth:700];
    assert(size.height<=30);
    NSString *body=[view valueForKeyPath:@"metrics.text"];
    for (NSString *part in @[@"30➞60 FPS",@"1.2%",@"CPU 22%  GPU 56%",@"3.50 ms",@"GPU 15.25 ms"]) {
        assert([body containsString:part] && [view.accessibilityLabel containsString:part]);
    }
    assert(![body containsString:@"\n"] && [body containsString:@"540p➞1080p"]);
    assert(((UILabel *)[view valueForKey:@"metrics"]).numberOfLines==1);
    G3HUDFrame partial=frame;
    partial.drawableSize=0;
    assert([g3HUDResolutionText(partial) isEqual:@"--"]);
    partial.originalFPS=29.6;
    partial.displayFPS=59.2;
    assert([g3HUDFPSText(partial) isEqual:@"30➞60 FPS"]);
    view.fpsOnly=YES;
    [view setFrameSample:frame system:metrics];
    assert([[view valueForKeyPath:@"metrics.text"] isEqual:@"30➞60"]);
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    [prefs registerDefaults:@{@"ShowGameFPS":@YES}];
    for (NSString *key in @[@"ShowGameFPS",G3FPSOnlyKey,G3MetalHUDKey]) [prefs removeObjectForKey:key];
    assert(g3OverlayMode(prefs)==G3OverlayFPS);
    [prefs setBool:YES forKey:G3MetalHUDKey];
    g3SelectOverlay(prefs,G3OverlayFPS);
    assert([prefs boolForKey:@"ShowGameFPS"] && g3OverlayMode(prefs)==G3OverlayFPS);
    g3SelectOverlay(prefs,G3OverlayOff);
    assert(![prefs boolForKey:@"ShowGameFPS"] && [prefs boolForKey:G3MetalHUDKey]);
    [prefs setBool:YES forKey:@"ShowGameFPS"];
    assert(g3OverlayMode(prefs)==G3OverlayFPS);
    G3FPSHUD *hud=[[G3FPSHUD alloc] initWithSample:^G3HUDFrame {
        return (G3HUDFrame){.displayPrimary=true,.displayFPS=42.8};
    }];
    [hud setFPSOnly:YES];
    [hud setVisible:YES];
    assert(!hud.label.hidden && [hud.label.accessibilityLabel isEqual:@"43 FPS"]);
    assert([[hud.label valueForKeyPath:@"metrics.text"] isEqual:@"43"]);
    assert(![hud valueForKey:@"system"]);
    [hud setFPSOnly:NO];
    assert([hud valueForKey:@"system"]);
    for (NSValue *value in @[[NSValue valueWithCGSize:CGSizeMake(320,568)],
                             [NSValue valueWithCGSize:CGSizeMake(390,844)],
                             [NSValue valueWithCGSize:CGSizeMake(568,320)],
                             [NSValue valueWithCGSize:CGSizeMake(635,390)],
                             [NSValue valueWithCGSize:CGSizeMake(636,390)],
                             [NSValue valueWithCGSize:CGSizeMake(844,390)],
                             [NSValue valueWithCGSize:CGSizeMake(1024,768)]]) {
        UIView *parent=[[UIView alloc] initWithFrame:(CGRect){CGPointZero,value.CGSizeValue}];
        G3TouchPad *pad=[[G3TouchPad alloc] initWithFrame:parent.bounds];
        [parent addSubview:pad]; [parent addSubview:hud.label];
        CGFloat available=parent.bounds.size.width-16;
        UILabel *label=[hud.label valueForKey:@"metrics"];
        for (NSNumber *chinese in @[@NO,@YES]) {
            [hud.label setValue:chinese forKey:@"chinese"];
            for (NSInteger state=0;state<=NSProcessInfoThermalStateCritical;state++) {
                metrics.thermal=state;
                [hud.label setFrameSample:frame system:metrics];
                [hud layoutInPad:pad];
                [hud.label layoutIfNeeded];
                assert(CGRectContainsRect(parent.bounds,hud.label.frame));
                assert(hud.label.frame.origin.y==4 && hud.label.frame.size.height<=30);
                assert([label.text containsString:@"  ·  "]==(available>=620));
                CGFloat natural=[label sizeThatFits:CGSizeMake(CGFLOAT_MAX,CGFLOAT_MAX)].width;
                assert(hud.label.frame.size.width==MIN(available,ceil(natural)+16));
                assert(fabs(label.frame.size.width+16-hud.label.frame.size.width)<.01);
                checkOverlayIcon(hud.label,2);
                checkOverlayIcon(hud.label,3);
            }
        }
        if (available>=620) {
            CGFloat previous=hud.label.frame.size.width;
            [hud.label setFrameSample:(G3HUDFrame){0} system:(G3HUDSystemMetrics){.cpu=-1,.memoryGiB=-1}];
            [hud layoutInPad:pad];
            assert(hud.label.frame.size.width<previous && hud.label.frame.size.width<620);
            [hud layoutInPad:pad];
            assert([label.text containsString:@"  ·  "]);
        }
    }
    [hud setVisible:NO];
    assert(hud.label.hidden && ![hud valueForKey:@"system"]);
    g3SelectOverlay(prefs,G3OverlayPerformance);
    assert(g3OverlayMode(prefs)==G3OverlayPerformance);
    [prefs removeObjectForKey:G3MetalHUDKey];
}
static void checkGear(G3TouchPad *pad) {
    UIViewController *owner=[UIViewController new];
    owner.view.frame=CGRectMake(0,0,800,360);
    G3QuickMenu *gear=[[G3QuickMenu alloc] initWithOwner:owner pad:pad];
    G3QuickPanel *panel=[G3QuickPanel new];
    [panel loadViewIfNeeded];
    [gear setValue:panel forKey:@"panel"];
    [gear reload];
    BOOL foundControls=NO;
    for (UIButton *row in panel.rows.arrangedSubviews) {
        if (![row.accessibilityLabel isEqual:@"操控设置"]) continue;
        foundControls=[[row actionsForTarget:gear forControlEvent:UIControlEventTouchUpInside] containsObject:@"controlSettings"];
    }
    assert(foundControls);
    TestDrag *drag=[TestDrag new];
    drag.phase=UIGestureRecognizerStateBegan;
    [gear drag:drag];
    drag.delta=CGPointMake(-1000,1000);
    drag.phase=UIGestureRecognizerStateEnded;
    [gear drag:drag];
    assert(CGPointEqualToPoint(gear.center,CGPointMake(22,338)));
    owner.view.frame=CGRectMake(0,0,390,800);
    gear=[[G3QuickMenu alloc] initWithOwner:owner pad:pad];
    assert(CGPointEqualToPoint(gear.center,CGPointMake(22,778)));
    pad.hidden=YES;
    [gear place];
    assert(gear.hidden);
    pad.hidden=NO;
}

static UISlider *sliderFor(G3PadEditor *editor, NSString *key) {
    for (UISlider *slider in [editor valueForKey:@"sliders"])
        if ([slider.accessibilityIdentifier isEqual:key]) return slider;
    assert(0 && "missing editor slider");
}

static void slide(G3PadEditor *editor, UISlider *slider, float value) {
    assert(slider.enabled);
    slider.value=value;
    // simctl spawn runs without UIApplication to dispatch UIControl actions.
    assert([[slider actionsForTarget:editor forControlEvent:UIControlEventValueChanged] containsObject:@"slide:"]);
    [editor slide:slider];
}

// Sample the pad's drawing independently of the inspector and UIView alpha.
static int padAlpha(G3TouchPad *pad, CGPoint point) {
    uint8_t rgba[4]={0};
    CGColorSpaceRef rgb=CGColorSpaceCreateDeviceRGB();
    CGContextRef ctx=CGBitmapContextCreate(rgba,1,1,8,4,rgb,(CGBitmapInfo)kCGImageAlphaPremultipliedLast);
    CGColorSpaceRelease(rgb);
    assert(ctx);
    CGContextTranslateCTM(ctx,-point.x,-point.y);
    UIGraphicsPushContext(ctx);
    [pad drawRect:pad.bounds];
    UIGraphicsPopContext();
    CGContextRelease(ctx);
    return rgba[3];
}

static void pressCross(G3TouchPad *pad, NSSet *touches) {
    assert(!buttons);
    [pad touchesBegan:touches withEvent:nil];
    assert(buttons==BTN_CROSS);
}

static void checkSkins(NSUserDefaults *prefs, CGRect landscape, CGPoint cross) {
    [prefs removeObjectForKey:layoutKey];
    [prefs removeObjectForKey:@"G3PadHidden"];
    [prefs removeObjectForKey:G3PadSkinKey];
    G3TouchPad *pad=[[G3TouchPad alloc] initWithFrame:landscape];
    [pad setNeedsLayout]; [pad layoutIfNeeded];
    assert(g3SavedSkin()==&g3PadSkins[2]);
    for (NSUInteger i=1;i<g3PadSkinCount;i++) {
        g3SaveSkin(&g3PadSkins[2]);
        [pad editLayoutWithCompletion:^{}];
        G3PadEditor *editor=[pad valueForKey:@"editor"];
        UIButton *picker=editor.skinPicker;
        assert(picker.menu.children.count==g3PadSkinCount);
        [picker sendAction:(UIAction *)picker.menu.children[i]];
        assert([picker.accessibilityValue isEqual:g3PadSkins[i].name]);
        assert(g3SavedSkin()==&g3PadSkins[2]);
        assert(padAlpha(pad,cross)>0);
        pad.frame=CGRectMake(0,0,390,800);
        [pad layoutIfNeeded];
        assert(padAlpha(pad,CGPointZero)>0);
        pad.frame=landscape;
        [pad layoutIfNeeded];
        editor.finish(NO);
        assert(g3SavedSkin()==&g3PadSkins[2]);
        assert([pad buttonAt:cross]==BTN_CROSS);
        [pad editLayoutWithCompletion:^{}];
        editor=[pad valueForKey:@"editor"];
        [editor.skinPicker sendAction:(UIAction *)editor.skinPicker.menu.children[i]];
        editor.finish(YES);
        assert(g3SavedSkin()==&g3PadSkins[i]);
        assert(![prefs dictionaryForKey:layoutKey].count);
        pad=[[G3TouchPad alloc] initWithFrame:landscape];
        [pad setNeedsLayout]; [pad layoutIfNeeded];
        CGPoint fill=CGPointMake(cross.x+19,cross.y);
        int alpha=padAlpha(pad,fill);
        assert([pad buttonAt:cross]==BTN_CROSS);
        TestFinger *finger=[TestFinger new];
        finger.point=cross;
        NSSet *touches=[NSSet setWithObject:finger];
        pressCross(pad,touches);
        assert(padAlpha(pad,fill)>alpha);
        [pad touchesEnded:touches withEvent:nil];
        assert(!buttons && padAlpha(pad,fill)==alpha);
        g3SaveSkin(&g3PadSkins[0]);
        assert(padAlpha(pad,fill)>alpha);
    }
}

static void checkGlobalOpacity(NSUserDefaults *prefs, CGRect landscape, CGPoint cross) {
    [prefs removeObjectForKey:layoutKey];
    [prefs removeObjectForKey:@"G3PadHidden"];
    G3TouchPad *pad=[[G3TouchPad alloc] initWithFrame:landscape];
    [pad setNeedsLayout]; [pad layoutIfNeeded];
    assert(fabs(pad.alpha-.37)<.001);
    [pad editLayoutWithCompletion:^{}];
    [pad layoutIfNeeded];
    G3PadEditor *editor=[pad valueForKey:@"editor"];
    UISlider *global=sliderFor(editor,G3PadGlobalOpacity), *single=sliderFor(editor,@"opacity");
    assert(global.value==.37f && single.value==1);
    CGPoint fill=CGPointMake(cross.x+19,cross.y), ring=CGPointMake(cross.x+29,cross.y);
    slide(editor,global,0);
    int backdrop=padAlpha(pad,fill);
    assert(backdrop==padAlpha(pad,CGPointMake(200,200)));
    assert(pad.alpha==1 && editor.alpha==1 && padAlpha(pad,ring)>240);
    [editor layoutIfNeeded];
    CGPoint track=[global convertPoint:CGPointMake(CGRectGetMidX(global.bounds),CGRectGetMidY(global.bounds)) toView:pad];
    assert([[pad hitTest:track withEvent:nil] isDescendantOfView:global]);
    slide(editor,global,1);
    int full=padAlpha(pad,fill)-backdrop;
    assert(full>0);
    slide(editor,single,.5);
    slide(editor,global,.404);
    assert(global.value==.4f && fabs(padAlpha(pad,fill)-backdrop-full*.2)<2);
    [pad selectControl:0];
    assert(global.enabled && global.value==.4f && fabs(single.value-.41914892196655273)<.001);
    editor.restore(NO);
    assert(global.value==.4f);
    pad.frame=CGRectMake(0,0,390,800);
    [pad layoutIfNeeded];
    assert(global.value==1);
    slide(editor,global,.7);
    pad.frame=landscape;
    [pad layoutIfNeeded];
    assert(global.value==.4f && single.value==.5f);
    editor.finish(YES);

    pad=[[G3TouchPad alloc] initWithFrame:landscape];
    [pad setNeedsLayout]; [pad layoutIfNeeded];
    assert(fabs(pad.alpha-.4)<.001);
    [pad editLayoutWithCompletion:^{}];
    editor=[pad valueForKey:@"editor"];
    assert(sliderFor(editor,@"opacity").value==.5f);
    editor.restore(YES);
    assert(sliderFor(editor,G3PadGlobalOpacity).value==.37f);
    editor.finish(NO);
    assert(fabs(pad.alpha-.4)<.001);

    TestFinger *finger=[TestFinger new];
    finger.point=cross;
    NSSet *touches=[NSSet setWithObject:finger];
    for (NSNumber *opacity in @[@.01,@0]) {
        [pad editLayoutWithCompletion:^{}];
        editor=[pad valueForKey:@"editor"];
        slide(editor,sliderFor(editor,G3PadGlobalOpacity),opacity.floatValue);
        editor.finish(YES);
        assert([pad hitTest:cross withEvent:nil]==pad);
        if (!opacity.floatValue) assert(padAlpha(pad,fill)==0);
        pressCross(pad,touches);
        [pad touchesEnded:touches withEvent:nil];
        assert(!buttons);
    }
    pad.frame=CGRectMake(0,0,390,800);
    [pad layoutIfNeeded];
    assert(fabs(pad.alpha-.7)<.001);
}

static void checkButtonSizes(void) {
    for (NSValue *size in @[[NSValue valueWithCGSize:CGSizeMake(320,568)],
                           [NSValue valueWithCGSize:CGSizeMake(390,800)],
                           [NSValue valueWithCGSize:CGSizeMake(568,270)],
                           [NSValue valueWithCGSize:CGSizeMake(800,360)],
                           [NSValue valueWithCGSize:CGSizeMake(1024,768)],
                           [NSValue valueWithCGSize:CGSizeMake(768,1024)]]) {
        G3TouchPad *pad=[[G3TouchPad alloc] initWithFrame:(CGRect){CGPointZero,size.CGSizeValue}];
        [pad setNeedsLayout]; [pad layoutIfNeeded];
        NSUInteger count;
        const Key *keys=g3TestKeys(pad,&count);
        BOOL portrait=size.CGSizeValue.height>size.CGSizeValue.width;
        CGFloat scale=padScale(size.CGSizeValue.width,size.CGSizeValue.height,portrait);
        assert(fabs(keys[0].radius-(portrait ? 60*scale : g3_touch_left_radius(1)))<.001);
        assert(fabs(keys[1].radius-(portrait ? 35 : 46)*scale)<.001);
        if (!portrait) {
            const Key *cross=g3TestKey(pad,BTN_CROSS), *left=g3TestKey(pad,BTN_LEFT);
            assert(fabs(pad.alpha-.37)<.001 && fabs(keys[0].opacity-.41914892196655273)<.001);
            assert(fabs(cross->center.x/pad.bounds.size.width-.7890453927914967)<.001);
            assert(fabs(cross->center.y/pad.bounds.size.height-.7236356589147287)<.001);
            assert(fabs(left->scale-.8031914830207825)<.001);
        }
        for (NSUInteger i=2;i<count;i++) {
            assert(keys[i].button!=BTN_TOUCHPAD);
            assert(fabs(keys[i].radius/keys[i].scale-26*scale)<.001);
            assert([pad buttonAt:keys[i].center]==keys[i].button);
            for (NSUInteger j=i+1;j<count;j++)
                assert(hypot(keys[i].center.x-keys[j].center.x,keys[i].center.y-keys[j].center.y)+.001>=
                       keys[i].radius+keys[j].radius);
        }
    }
}

int main(void) { @autoreleasepool {
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    for (NSString *key in @[layoutKey,@"G3PadHidden",@"G3QuickPosition",@"G3QuickHidden"])
        [prefs removeObjectForKey:key];
    checkButtonSizes();
    CGRect landscape=CGRectMake(0,0,800,360);
    G3TouchPad *pad=[[G3TouchPad alloc] initWithFrame:landscape];
    [pad setNeedsLayout]; [pad layoutIfNeeded];
    CGRect full=[pad performanceHUDFrameWithWidth:134 height:136];
    assert(!CGRectIsEmpty(full) && CGRectContainsRect(pad.frame,full));
    checkGear(pad);
    checkOverlay();
    CGPoint cross=g3TestKey(pad,BTN_CROSS)->center;
    assert([pad buttonAt:cross]==BTN_CROSS);
    [pad editLayoutWithCompletion:^{}];
    G3PadEditor *editor=[pad valueForKey:@"editor"];
    TestFinger *finger=[TestFinger new];
    finger.point=cross;
    NSSet *touches=[NSSet setWithObject:finger];
    [pad touchesBegan:touches withEvent:nil];
    finger.point=CGPointMake(600,300);
    [pad touchesMoved:touches withEvent:nil];
    [pad touchesEnded:touches withEvent:nil];
    assert(!inputs && [pad buttonAt:finger.point]==BTN_CROSS && [pad buttonAt:cross]!=BTN_CROSS);
    CGPoint edge=CGPointMake(557,300);
    editor.change(@"size",@1.45);
    assert([pad buttonAt:edge]!=BTN_CROSS);
    editor.change(@"hit",@1.45);
    assert([pad buttonAt:edge]==BTN_CROSS);
    editor.change(@"hidden",@YES);
    assert([pad buttonAt:finger.point]!=BTN_CROSS);
    editor.change(@"hidden",@NO);
    pad.frame=CGRectMake(0,0,390,800);
    [pad layoutIfNeeded];
    [pad selectControl:4];
    editor.change(@"opacity",@.75);
    pad.frame=landscape;
    [pad layoutIfNeeded];
    assert([pad buttonAt:finger.point]==BTN_CROSS);
    editor.finish(YES);
    NSDictionary *stored=[prefs dictionaryForKey:layoutKey];
    assert([stored[@"portrait"][controlID((Key){.button=BTN_TRIANGLE},4)][@"opacity"] doubleValue]==.75);
    pressCross(pad,touches);
    [pad touchesEnded:touches withEvent:nil];
    assert(!buttons);
    pad=[[G3TouchPad alloc] initWithFrame:landscape];
    [pad setNeedsLayout]; [pad layoutIfNeeded];
    assert([pad buttonAt:finger.point]==BTN_CROSS);
    [pad editLayoutWithCompletion:^{}];
    editor=[pad valueForKey:@"editor"];
    editor.restore(NO);
    assert([pad buttonAt:cross]==BTN_CROSS);
    editor.finish(NO);
    assert([pad buttonAt:finger.point]==BTN_CROSS);
    [pad editLayoutWithCompletion:^{}];
    editor=[pad valueForKey:@"editor"];
    editor.restore(YES);
    editor.finish(YES);
    assert([pad buttonAt:cross]==BTN_CROSS);
    assert([[prefs dictionaryForKey:layoutKey][@"portrait"] isEqual:stored[@"portrait"]]);
    pad.controlsHidden=YES;
    finger.point=cross;
    [pad touchesBegan:touches withEvent:nil];
    assert(!buttons);
    checkSkins(prefs,landscape,cross);
    checkGlobalOpacity(prefs,landscape,cross);
    puts("Touch layout and quick menu tests passed");
    return 0;
} }
