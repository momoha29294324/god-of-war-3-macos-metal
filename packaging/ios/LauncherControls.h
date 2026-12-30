// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "PadRumble.h"
#import "PadSkin.h"
#import "TouchPad.h"
#include <math.h>

static NSString *const G3RumbleEnabledKey=@"G3GameRumbleEnabled";
static NSString *const G3RumbleStrengthKey=@"G3GameRumbleStrength";

@interface G3LauncherControls : UIView
@property(nonatomic,copy) void (^editLayout)(void);
- (void)reset;
- (void)reload;
@end

@implementation G3LauncherControls {
    UIButton *_label;
    UISwitch *_rumble;
    UIView *_rule;
    UILabel *_strength, *_percent;
    UISlider *_slider, *_feedback, *_opacity;
    UILabel *_feedbackLabel, *_feedbackPercent;
    UILabel *_opacityLabel, *_opacityPercent;
    UIButton *_edit;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    _edit=g3Button(self,@"编辑布局  ›",self,@selector(openEditor));
    _edit.contentHorizontalAlignment=UIControlContentHorizontalAlignmentLeft;
    _edit.accessibilityLabel=@"编辑布局";
    _edit.accessibilityIdentifier=@"launcher.editLayout";
    _label=g3Button(self,@"游戏震动",self,@selector(toggle));
    _label.contentHorizontalAlignment=UIControlContentHorizontalAlignmentLeft;
    [_label setTitleColor:g3Ivory() forState:UIControlStateNormal];
    _label.isAccessibilityElement=NO;
    _rumble=[UISwitch new];
    _rumble.accessibilityLabel=_label.currentTitle;
    _rumble.accessibilityIdentifier=G3RumbleEnabledKey;
    _rumble.onTintColor=[UIColor colorWithRed:.63 green:.13 blue:.07 alpha:1];
    [_rumble addTarget:self action:@selector(changeRumble) forControlEvents:UIControlEventValueChanged];
    [_rumble sizeToFit];
    [self addSubview:_rumble];
    _rule=g3Rule(self);
    _strength=g3Text(self,@"震动强度");
    _strength.textAlignment=NSTextAlignmentLeft;
    _percent=g3Text(self,nil);
    _percent.textAlignment=NSTextAlignmentRight;
    _percent.textColor=g3Gold();
    _strength.isAccessibilityElement=_percent.isAccessibilityElement=NO;
    _slider=[UISlider new];
    _slider.maximumValue=G3RumbleFullStrength;
    _slider.minimumTrackTintColor=g3Gold();
    _slider.maximumTrackTintColor=[g3Ivory() colorWithAlphaComponent:.3];
    _slider.accessibilityLabel=_strength.text;
    _slider.accessibilityIdentifier=G3RumbleStrengthKey;
    [_slider addTarget:self action:@selector(changeStrength) forControlEvents:UIControlEventValueChanged];
    [self addSubview:_slider];
    _feedbackLabel=g3Text(self,@"触觉反馈强度");
    _feedbackLabel.textAlignment=NSTextAlignmentLeft;
    _feedbackPercent=g3Text(self,nil);
    _feedbackPercent.textColor=g3Gold();
    _feedbackLabel.isAccessibilityElement=_feedbackPercent.isAccessibilityElement=NO;
    _feedback=[UISlider new];
    _feedback.accessibilityLabel=@"虚拟按键触觉反馈强度";
    _feedback.accessibilityIdentifier=G3ButtonFeedbackKey;
    _feedback.minimumTrackTintColor=g3Gold();
    _feedback.maximumTrackTintColor=_slider.maximumTrackTintColor;
    [_feedback addTarget:self action:@selector(changeFeedback) forControlEvents:UIControlEventValueChanged];
    [_feedback addTarget:self action:@selector(previewFeedback)
        forControlEvents:UIControlEventTouchUpInside|UIControlEventTouchUpOutside];
    [self addSubview:_feedback];
    _opacityLabel=g3Text(self,@"悬浮按钮不透明度");
    _opacityLabel.textAlignment=NSTextAlignmentLeft;
    _opacityPercent=g3Text(self,nil);
    _opacityPercent.textColor=g3Gold();
    _opacity=[UISlider new];
    _opacity.minimumValue=.2;
    _opacity.minimumTrackTintColor=g3Gold();
    _opacity.maximumTrackTintColor=_slider.maximumTrackTintColor;
    _opacity.accessibilityLabel=_opacityLabel.text;
    [_opacity addTarget:self action:@selector(changeOpacity) forControlEvents:UIControlEventValueChanged];
    [self addSubview:_opacity];
    [NSUserDefaults.standardUserDefaults registerDefaults:@{@"G3QuickOpacity":@.4,
        G3RumbleEnabledKey:@YES, G3RumbleStrengthKey:@(G3RumbleFullStrength)}];
    [self reload];
    return self;
}
- (void)openEditor { if (self.editLayout) self.editLayout(); }
- (void)apply {
    unsigned percent=(unsigned)_slider.value;
    _percent.text=[NSString stringWithFormat:@"%u%%",percent];
    _slider.accessibilityValue=_percent.text;
    _slider.enabled=_rumble.on;
    _strength.alpha=_percent.alpha=_rumble.on ? 1 : .5;
    g3_pad_set_vibration_percent(_rumble.on ? percent : 0);
}
- (void)reload {
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    _feedback.value=g3ButtonFeedbackIntensity();
    [self showFeedback];
    _opacity.value=[defaults floatForKey:@"G3QuickOpacity"];
    _opacityPercent.text=[NSString stringWithFormat:@"%.0f%%",_opacity.value*100];
    _rumble.on=[defaults boolForKey:G3RumbleEnabledKey];
    _slider.value=[defaults integerForKey:G3RumbleStrengthKey];
    [self apply];
}
- (void)showFeedback {
    _feedbackPercent.text=[NSString stringWithFormat:@"%.0f%%",_feedback.value*100];
    _feedback.accessibilityValue=_feedbackPercent.text;
}
- (void)changeFeedback {
    _feedback.value=roundf(_feedback.value*100)/100;
    [NSUserDefaults.standardUserDefaults setFloat:_feedback.value forKey:G3ButtonFeedbackKey];
    [self showFeedback];
}
- (void)previewFeedback {
    if (_feedback.value>0) {
        UIImpactFeedbackGenerator *tap=[[UIImpactFeedbackGenerator alloc] initWithStyle:UIImpactFeedbackStyleLight];
        [tap impactOccurredWithIntensity:_feedback.value];
    }
}
- (void)changeOpacity {
    [NSUserDefaults.standardUserDefaults setFloat:_opacity.value forKey:@"G3QuickOpacity"];
    _opacityPercent.text=[NSString stringWithFormat:@"%.0f%%",_opacity.value*100];
}
- (void)toggle {
    [_rumble setOn:!_rumble.on animated:YES];
    [self changeRumble];
}
- (void)changeRumble {
    [NSUserDefaults.standardUserDefaults setBool:_rumble.on forKey:G3RumbleEnabledKey];
    [self apply];
}
- (void)changeStrength {
    _slider.value=roundf(_slider.value);
    [NSUserDefaults.standardUserDefaults setInteger:(NSInteger)_slider.value forKey:G3RumbleStrengthKey];
    [self apply];
}
- (void)reset {
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    [defaults removeObjectForKey:@"G3QuickOpacity"];
    [defaults removeObjectForKey:G3RumbleEnabledKey];
    [defaults removeObjectForKey:G3RumbleStrengthKey];
    [defaults removeObjectForKey:G3ButtonFeedbackKey];
    [self reload];
}
- (CGSize)sizeThatFits:(CGSize)size {
    CGFloat row=MAX(44,MIN(68,size.height/5));
    BOOL narrow=size.width<460;
    return CGSizeMake(size.width,row*(narrow ? 6.5 : 5));
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGFloat width=self.bounds.size.width;
    // Use the same geometry as sizeThatFits; the launcher scrolls this page.
    BOOL narrow=width<460;
    CGFloat row=self.bounds.size.height/(narrow ? 6.5 : 5);
    CGFloat size=MIN(23,MAX(14,row*.28)),sw=_rumble.bounds.size.width;
    _label.titleLabel.font=_strength.font=[UIFont systemFontOfSize:size weight:UIFontWeightMedium];
    _percent.font=[UIFont monospacedDigitSystemFontOfSize:size weight:UIFontWeightMedium];
    CGFloat valueWidth=size*3.25;
    CGFloat labelSpace=MIN(width*.5,size*8.5), offset=labelSpace+8;
    _edit.titleLabel.font=_strength.font;
    _edit.frame=CGRectMake(0,0,width,row);
    _label.frame=CGRectMake(0,row,MAX(0,width-sw-9),row);
    _rumble.center=CGPointMake(width-sw/2-4,row*1.5);
    _rule.frame=CGRectMake(0,2*row,width,.5);
    NSArray<UILabel *> *names=@[_strength,_feedbackLabel,_opacityLabel];
    NSArray<UILabel *> *values=@[_percent,_feedbackPercent,_opacityPercent];
    NSArray<UISlider *> *sliders=@[_slider,_feedback,_opacity];
    for (NSUInteger i=0;i<sliders.count;i++) {
        CGFloat y=2*row+i*(narrow ? row*1.5 : row), height=narrow ? row*.6 : row;
        names[i].font=_strength.font;
        values[i].font=_percent.font;
        values[i].textAlignment=NSTextAlignmentRight;
        names[i].frame=CGRectMake(0,y,narrow ? width-valueWidth : labelSpace,height);
        values[i].frame=CGRectMake(width-valueWidth,y,valueWidth,height);
        sliders[i].frame=narrow ? CGRectMake(0,y+height,width,row*.8) :
                                 CGRectMake(offset,y,width-offset-valueWidth-12,row);
    }
}
@end
