// SPDX-License-Identifier: GPL-2.0-or-later
// One native overlay implementation shared by the two interactive hosts.
#pragma once
#import <TargetConditionals.h>
#import <QuartzCore/QuartzCore.h>
#import "GameFPS.h"

enum { G3FPSHUDWidth=156, G3FPSHUDHeight=20 };
#if TARGET_OS_OSX
#import <AppKit/AppKit.h>
#import <Carbon/Carbon.h>
@interface G3FPSLabel : NSTextField @end
@implementation G3FPSLabel
- (NSView *)hitTest:(NSPoint)point { return nil; }
- (BOOL)acceptsFirstResponder { return NO; }
@end
#else
#import "PerformanceHUD_iOS.h"
#import "TouchPad.h"
#endif

@interface G3FPSHUD : NSObject
#if TARGET_OS_OSX
@property(nonatomic,readonly) G3FPSLabel *label;
- (BOOL)consumeKeyDown:(NSEvent *)event;
#else
@property(nonatomic,readonly) G3PerformanceHUDView *label;
- (void)setFPSOnly:(BOOL)fpsOnly;
- (void)layoutInPad:(G3TouchPad *)pad;
#endif
- (instancetype)initWithSample:(G3HUDFrame (^)(void))sample;
- (void)setVisible:(BOOL)visible;
@end

@implementation G3FPSHUD {
    G3HUDFrame (^_sample)(void);
    NSTimer *_timer;
#if TARGET_OS_OSX
    G3FPSSample _previous;
#else
    __weak G3TouchPad *_pad;
    G3HUDSystemSampler *_system;
#endif
}
- (instancetype)initWithSample:(G3HUDFrame (^)(void))sample {
    if (!(self=[super init])) return nil;
    _sample=[sample copy];
#if TARGET_OS_OSX
    _label=[[G3FPSLabel alloc] initWithFrame:NSZeroRect];
    _label.editable=NO;
    _label.selectable=NO;
    _label.usesSingleLineMode=YES;
    _label.lineBreakMode=NSLineBreakByTruncatingTail;
    _label.bordered=NO;
    _label.drawsBackground=NO;
    _label.wantsLayer=YES;
    _label.alignment=NSTextAlignmentCenter;
    _label.textColor=NSColor.whiteColor;
    _label.font=[NSFont monospacedDigitSystemFontOfSize:12 weight:NSFontWeightSemibold];
    _label.layer.backgroundColor=[NSColor colorWithWhite:0 alpha:0.65].CGColor;
    _label.layer.cornerRadius=5;
    _label.layer.masksToBounds=YES;
#else
    _label=[G3PerformanceHUDView new];
#endif
    _label.hidden=YES;
    return self;
}
#if TARGET_OS_OSX
- (BOOL)consumeKeyDown:(NSEvent *)event {
    if (event.keyCode!=kVK_ANSI_F || (event.modifierFlags & (NSEventModifierFlagCommand |
        NSEventModifierFlagControl | NSEventModifierFlagOption))) return NO;
    if (!event.isARepeat) [self setVisible:self.label.hidden];
    return YES;
}
#endif
#if TARGET_OS_OSX
- (void)setRate:(double)rate frame:(G3HUDFrame)frame {
    uint64_t size=frame.size;
    NSString *fps=rate>=0 ? [NSString stringWithFormat:@"%.1f FPS",rate] : @"-- FPS";
    NSString *dimensions=size ? [NSString stringWithFormat:@"%u×%u",(unsigned)(size>>32),(unsigned)size] : @"--";
    _label.stringValue=[NSString stringWithFormat:@"%@ · %@",fps,dimensions];
}
#else
- (void)layoutInPad:(G3TouchPad *)pad {
    _pad=pad;
    UIView *parent=_label.superview;
    if (!parent) return;
    UIEdgeInsets safe=parent.safeAreaInsets;
    CGFloat available=MAX(1,parent.bounds.size.width-safe.left-safe.right-16);
    CGSize size=[_label fitWithinWidth:available];
    _label.transform=CGAffineTransformIdentity;
    if (!_label.fpsOnly) {
        _label.frame=CGRectIntegral(CGRectMake(CGRectGetMinX(parent.bounds)+safe.left+8,
            CGRectGetMinY(parent.bounds)+safe.top+4,size.width,size.height));
    } else if (parent.bounds.size.height>parent.bounds.size.width) {
        _label.frame=CGRectIntegral(CGRectMake(CGRectGetMinX(parent.bounds)+safe.left+8,
            CGRectGetMinY(parent.bounds)+safe.top+8,size.width,size.height));
    } else {
        // The original GOW3 pad owns its safe, control-free top-left gap.
        CGRect gap=[pad performanceHUDFrameWithWidth:size.width height:size.height];
        if (CGRectIsEmpty(gap)) { _label.frame=CGRectZero; return; }
        CGFloat scale=MIN(1,gap.size.width/size.width);
        _label.bounds=(CGRect){CGPointZero,size};
        _label.center=CGPointMake(CGRectGetMidX(gap),gap.origin.y+scale*size.height/2);
        _label.transform=CGAffineTransformMakeScale(scale,scale);
    }
}
- (void)setFPSOnly:(BOOL)fpsOnly {
    if (_label.fpsOnly==fpsOnly) return;
    _label.fpsOnly=fpsOnly;
    if (!_timer) return;
    // Discard a pending system sample when switching between overlay modes.
    _system=fpsOnly ? nil : [G3HUDSystemSampler new];
    [self refreshHUD];
}
- (void)refreshHUD {
    if (_label.fpsOnly) {
        [_label setFrameSample:_sample() system:(G3HUDSystemMetrics){0}];
        [self layoutInPad:_pad];
        return;
    }
    G3HUDSystemSampler *owner=_system;
    if (!owner || owner.queued) return;
    owner.queued=YES;
    G3HUDFrame (^readFrame)(void)=_sample;
    __weak G3FPSHUD *weakSelf=self;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0), ^{
        G3HUDFrame sample=readFrame();
        G3HUDSystemMetrics metrics=[owner read];
        dispatch_async(dispatch_get_main_queue(), ^{
            G3FPSHUD *hud=weakSelf;
            owner.queued=NO;
            // Hide/background starts a new identity; never apply old results.
            if (hud && hud->_system==owner) {
                [hud->_label setFrameSample:sample system:metrics];
                [hud layoutInPad:hud->_pad];
            }
        });
    });
}
#endif
- (void)setVisible:(BOOL)visible {
    if (visible==(_timer!=nil)) return;
    [_timer invalidate]; _timer=nil;
    _label.hidden=!visible;
#if !TARGET_OS_OSX
    _system=visible && !_label.fpsOnly ? [G3HUDSystemSampler new] : nil;
#endif
    if (!visible) return;
#if TARGET_OS_OSX
    G3HUDFrame starting=_sample();
    [self setRate:-1 frame:starting];
    _previous=(G3FPSSample){starting.count,CACurrentMediaTime()};
#else
    G3HUDFrame starting=_sample();
    [_label setFrameSample:starting system:(G3HUDSystemMetrics){.cpu=-1,.memoryGiB=-1,.thermal=NSProcessInfo.processInfo.thermalState}];
    [self layoutInPad:_pad];
    if (!_label.fpsOnly) [self refreshHUD];
#endif
    __weak G3FPSHUD *weakSelf=self;
    _timer=[NSTimer timerWithTimeInterval:1 repeats:YES block:^(NSTimer *timer) {
        G3FPSHUD *hud=weakSelf;
        if (!hud) { [timer invalidate]; return; }
#if TARGET_OS_OSX
        G3HUDFrame frame=hud->_sample();
        double rate=g3GameFPS(&hud->_previous,frame.count,CACurrentMediaTime());
        [hud setRate:rate frame:frame];
#else
        [hud refreshHUD];
#endif
    }];
    _timer.tolerance=0.08;
    [NSRunLoop.mainRunLoop addTimer:_timer forMode:NSRunLoopCommonModes];
}
- (void)dealloc { [_timer invalidate]; }
@end
