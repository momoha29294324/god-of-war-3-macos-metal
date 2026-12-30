// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "MobileColorMenu.h"

enum {
    G3QualityHeaderHeight=28, G3QualitySwitchStart=2,
    G3QualityColorStart=G3QualitySwitchStart+(G3EffectCount+1)/2,
    G3QualityRows=G3QualityColorStart+G3ColorCount
};

@interface G3LauncherQuality : UIView
@property(nonatomic,copy) void (^applyColor)(G3DisplaySettings settings);
- (void)reset;
- (void)reload;
@end

@implementation G3LauncherQuality {
    UILabel *_restart, *_brightness;
    G3LauncherChoice *_samples, *_shake;
    G3LauncherChoice *_color[G3ColorCount];
    UISwitch *_switches[G3EffectCount];
    UIButton *_labels[G3EffectCount];
    UIView *_rules[G3QualityRows-1];
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    _restart=g3Text(self,@"重启生效");
    _samples=[[G3LauncherChoice alloc] initWithName:@"抗锯齿 (MSAA)"];
    [self addSubview:_samples];
    _shake=[[G3LauncherChoice alloc] initWithName:@"镜头抖动"];
    [self addSubview:_shake];
    NSString *const names[G3EffectCount]={
        [G3Shadows]=@"动态阴影", [G3SSAO]=@"环境光遮蔽",
        [G3MotionBlur]=@"动态模糊", [G3DepthOfField]=@"景深",
        [G3Bloom]=@"泛光", [G3SoftParticles]=@"软粒子", [G3ReduceTextures]=@"降低纹理"
    };
    for (unsigned i=0;i<G3EffectCount;++i) {
        UIButton *label=g3Button(self,names[i],self,@selector(toggle:));
        _labels[i]=label;
        label.tag=i;
        label.contentHorizontalAlignment=UIControlContentHorizontalAlignmentLeft;
        [label setTitleColor:g3Ivory() forState:UIControlStateNormal];
        label.isAccessibilityElement=NO;
        UISwitch *control=[UISwitch new];
        _switches[i]=control;
        control.tag=i;
        control.accessibilityLabel=names[i];
        control.accessibilityIdentifier=@(g3EffectKeys[i]);
        control.onTintColor=[UIColor colorWithRed:.63 green:.13 blue:.07 alpha:1];
        [control addTarget:self action:@selector(save:) forControlEvents:UIControlEventValueChanged];
        [control sizeToFit];
        [self addSubview:control];
    }
    _brightness=g3Text(self,@"立即生效");
    for (UILabel *heading in @[_restart,_brightness]) {
        heading.textAlignment=NSTextAlignmentLeft;
        heading.textColor=g3Gold();
        heading.font=[UIFont systemFontOfSize:14 weight:UIFontWeightSemibold];
        heading.accessibilityTraits|=UIAccessibilityTraitHeader;
    }
    for (unsigned i=0;i<G3ColorCount;++i) {
        _color[i]=[[G3LauncherChoice alloc] initWithName:g3ColorNames[i]];
        [self addSubview:_color[i]];
    }
    for (unsigned i=0;i<G3QualityRows-1;++i) _rules[i]=g3Rule(self);
    [self reload];
    return self;
}
- (void)toggle:(UIButton *)sender {
    UISwitch *control=_switches[sender.tag];
    [control setOn:!control.on animated:YES];
    [self save:control];
}
- (void)save:(UISwitch *)control {
    [NSUserDefaults.standardUserDefaults setBool:control.on forKey:@(g3EffectKeys[control.tag])];
}
- (void)reset {
    g3ResetMobileQuality(NSUserDefaults.standardUserDefaults);
    [self colorChanged];
}
- (void)colorChanged {
    if (_applyColor) _applyColor(g3MobileDisplay(NSUserDefaults.standardUserDefaults));
    [self reload];
}
- (void)reload {
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    G3PlayQuality quality=g3MobileQuality(defaults);
    G3DisplaySettings display=g3MobileDisplay(defaults);
    __weak G3LauncherQuality *owner=self;
    NSMutableArray<UIAction *> *items=[NSMutableArray array];
    for (NSNumber *samples in @[@1,@2]) {
        NSString *title=samples.intValue==1 ? @"1×（默认）" : @"2×";
        UIAction *item=[UIAction actionWithTitle:title image:nil identifier:nil handler:^(UIAction *action) {
            [defaults setObject:samples forKey:G3SamplesKey];
            [owner reload];
        }];
        item.state=quality.singleSample==(samples.intValue==1) ? UIMenuElementStateOn : UIMenuElementStateOff;
        [items addObject:item];
    }
    [_samples show:items[quality.singleSample ? 0 : 1].title
              menu:[UIMenu menuWithTitle:@"抗锯齿 (MSAA)" children:items]];
    NSMutableArray<UIAction *> *levels=[NSMutableArray array];
    NSString *selected=nil;
    for (NSNumber *percent in g3CameraShakeLevels()) {
        NSString *title=percent.intValue==0 ? @"关闭" : percent.intValue==100 ? @"100%（默认）" :
                        [NSString stringWithFormat:@"%@%%",percent];
        UIAction *item=[UIAction actionWithTitle:title image:nil identifier:nil handler:^(UIAction *action) {
            [defaults setObject:percent forKey:G3CameraShakeKey];
            [owner reload];
        }];
        if (percent.unsignedIntValue==quality.cameraShakePercent) {
            selected=title;
            item.state=UIMenuElementStateOn;
        }
        [levels addObject:item];
    }
    [_shake show:selected menu:[UIMenu menuWithTitle:@"镜头抖动" children:levels]];
    for (unsigned i=0;i<G3ColorCount;++i) {
        unsigned value=display.value[i];
        [_color[i] show:g3ColorLabel(i,value) menu:g3MobileColorMenu(i,value,^{ [owner colorChanged]; })];
    }
    for (unsigned i=0;i<G3EffectCount;++i) _switches[i].on=quality.enabled[i];
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGFloat width=self.bounds.size.width,header=G3QualityHeaderHeight;
    CGFloat row=MAX(0,self.bounds.size.height-2*header)/G3QualityRows;
    CGFloat colorTop=header+G3QualityColorStart*row;
    _restart.frame=CGRectMake(0,0,width,header);
    _samples.frame=CGRectMake(0,header,width,row);
    _shake.frame=CGRectMake(0,header+row,width,row);
    _brightness.frame=CGRectMake(0,colorTop,width,header);
    for (unsigned i=0;i<G3ColorCount;++i) _color[i].frame=CGRectMake(0,colorTop+header+i*row,width,row);
    CGFloat gap=width*.075,cell=(width-gap)/2;
    for (unsigned i=0;i<G3QualityRows-1;++i) {
        CGFloat y=(i+1)*row+(i<G3QualityColorStart ? header : 2*header);
        _rules[i].frame=CGRectMake(0,y,width,.5);
    }
    for (unsigned i=0;i<G3EffectCount;++i) {
        CGFloat x=(i%2)*(cell+gap),y=header+(G3QualitySwitchStart+i/2)*row;
        CGFloat sw=_switches[i].bounds.size.width;
        _switches[i].center=CGPointMake(x+cell-sw/2-4,y+row/2);
        _labels[i].frame=CGRectMake(x,y,MAX(0,cell-sw-9),row);
        _labels[i].titleLabel.font=[UIFont systemFontOfSize:MIN(23,MAX(14,row*.28)) weight:UIFontWeightMedium];
    }
}
@end
