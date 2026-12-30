// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>
#import "PadSkin.h"
#import "PadLayoutDefaults.h"

// Only the inspector consumes touches. The surrounding canvas is the live pad.
@interface G3PadEditor : UIView <UIGestureRecognizerDelegate>
@property(nonatomic,copy) void (^change)(NSString *key, NSNumber *value);
@property(nonatomic,copy) void (^restore)(BOOL all);
@property(nonatomic,copy) void (^finish)(BOOL save);
@property(nonatomic,readonly) UIButton *skinPicker;
- (void)showKey:(NSString *)name menu:(UIMenu *)menu values:(NSDictionary *)values
    globalOpacity:(CGFloat)opacity floating:(BOOL)floating;
- (void)placeIn:(CGSize)area;
@end

@implementation G3PadEditor {
    UIButton *_selector, *_visibility, *_collapse;
    UIStackView *_rows;
    NSArray<UISlider *> *_sliders;
    NSArray<UILabel *> *_numbers;
    CGPoint _start;
    BOOL _collapsed, _moved;
}
static UIButton *g3EditorButton(NSString *text, NSString *icon, void (^action)(void)) {
    UIButton *button=[UIButton buttonWithType:UIButtonTypeSystem];
    button.tintColor=UIColor.whiteColor;
    button.titleLabel.font=[UIFont systemFontOfSize:14 weight:UIFontWeightSemibold];
    if (text) [button setTitle:text forState:UIControlStateNormal];
    if (icon) [button setImage:[UIImage systemImageNamed:icon] forState:UIControlStateNormal];
    if (action) [button addAction:[UIAction actionWithHandler:^(UIAction *a){ action(); }]
                  forControlEvents:UIControlEventTouchUpInside];
    return button;
}
static UIStackView *g3EditorRow(NSArray<UIView *> *items, CGFloat height) {
    UIStackView *row=[[UIStackView alloc] initWithArrangedSubviews:items];
    row.spacing=6;
    [row.heightAnchor constraintEqualToConstant:height].active=YES;
    return row;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    self.overrideUserInterfaceStyle=UIUserInterfaceStyleDark;
    self.backgroundColor=[UIColor colorWithWhite:.065 alpha:.91];
    self.layer.cornerRadius=16;
    self.layer.borderWidth=.5;
    self.layer.borderColor=[UIColor colorWithWhite:1 alpha:.32].CGColor;
    self.accessibilityIdentifier=@"game.pad.editor";
    __weak G3PadEditor *owner=self;
    UIButton *cancel=g3EditorButton(@"取消",nil,^{ owner.finish(NO); });
    UIButton *save=g3EditorButton(@"保存",nil,^{ owner.finish(YES); });
    save.tintColor=[UIColor colorWithRed:1 green:.79 blue:.45 alpha:1];
    _selector=g3EditorButton(nil,@"chevron.down",nil);
    _selector.semanticContentAttribute=UISemanticContentAttributeForceRightToLeft;
    _selector.showsMenuAsPrimaryAction=YES;
    _selector.accessibilityLabel=@"选择按键";
    _selector.backgroundColor=[UIColor colorWithWhite:1 alpha:.1];
    _selector.layer.cornerRadius=10;
    _selector.titleLabel.adjustsFontSizeToFitWidth=YES;
    _visibility=g3EditorButton(nil,@"eye",^{ [owner toggleKey]; });
    for (UIButton *button in @[cancel,save,_visibility]) [button.widthAnchor constraintEqualToConstant:44].active=YES;
    _rows=[UIStackView new];
    _rows.axis=UILayoutConstraintAxisVertical;
    _rows.spacing=2;
    [self addSubview:_rows];
    [_rows addArrangedSubview:g3EditorRow(@[cancel,_selector,_visibility,save],38)];
    NSArray *names=@[@"按键大小",@"触控范围",@"单键不透明度",@"整体不透明度"];
    NSArray *keys=@[@"size",@"hit",@"opacity",G3PadGlobalOpacity];
    NSMutableArray *sliders=[NSMutableArray array], *numbers=[NSMutableArray array];
    for (NSUInteger i=0;i<keys.count;i++) {
        UILabel *title=[UILabel new], *number=[UILabel new];
        title.text=names[i];
        title.textColor=number.textColor=UIColor.whiteColor;
        title.font=[UIFont systemFontOfSize:13 weight:UIFontWeightMedium];
        number.font=[UIFont monospacedDigitSystemFontOfSize:12 weight:UIFontWeightMedium];
        number.textAlignment=NSTextAlignmentRight;
        [title.widthAnchor constraintEqualToConstant:82].active=YES;
        [number.widthAnchor constraintEqualToConstant:44].active=YES;
        UISlider *slider=[UISlider new];
        slider.accessibilityLabel=names[i];
        slider.accessibilityIdentifier=keys[i];
        BOOL global=[keys[i] isEqual:G3PadGlobalOpacity];
        BOOL single=[keys[i] isEqual:@"opacity"];
        slider.minimumValue=global ? 0 : single ? .1 : .5;
        slider.maximumValue=global || single ? 1 : 2;
        slider.minimumTrackTintColor=save.tintColor;
        slider.maximumTrackTintColor=[UIColor colorWithWhite:1 alpha:.26];
        [slider addTarget:self action:@selector(slide:) forControlEvents:UIControlEventValueChanged];
        [sliders addObject:slider];
        [numbers addObject:number];
        [_rows addArrangedSubview:g3EditorRow(@[title,slider,number],32)];
    }
    _sliders=sliders; _numbers=numbers;
    UIButton *restore=g3EditorButton(@"还原",nil,nil);
    restore.showsMenuAsPrimaryAction=YES;
    restore.menu=[UIMenu menuWithChildren:@[
        [UIAction actionWithTitle:@"还原此按键" image:nil identifier:nil handler:^(UIAction *a){ owner.restore(NO); }],
        [UIAction actionWithTitle:@"还原当前布局" image:nil identifier:nil handler:^(UIAction *a){ owner.restore(YES); }]
    ]];
    _skinPicker=g3EditorButton(nil,@"paintpalette",nil);
    _skinPicker.titleLabel.adjustsFontSizeToFitWidth=YES;
    _skinPicker.tintColor=save.tintColor;
    _skinPicker.accessibilityHint=@"切换皮肤，保存布局后生效";
    [restore.widthAnchor constraintEqualToConstant:48].active=YES;
    UIView *space=[UIView new];
    [space.widthAnchor constraintEqualToConstant:48].active=YES;
    [_rows addArrangedSubview:g3EditorRow(@[restore,_skinPicker,space],34)];
    _collapse=g3EditorButton(nil,@"chevron.up",^{ [owner togglePanel]; });
    _collapse.accessibilityLabel=@"收起编辑面板";
    [self addSubview:_collapse];
    UIPanGestureRecognizer *pan=[[UIPanGestureRecognizer alloc] initWithTarget:self action:@selector(movePanel:)];
    pan.delegate=self;
    [self addGestureRecognizer:pan];
    return self;
}
- (BOOL)gestureRecognizer:(UIGestureRecognizer *)gesture shouldReceiveTouch:(UITouch *)touch {
    for (UIView *v=touch.view;v && v!=self;v=v.superview) if ([v isKindOfClass:UISlider.class]) return NO;
    return YES;
}
- (void)movePanel:(UIPanGestureRecognizer *)gesture {
    if (gesture.state==UIGestureRecognizerStateBegan) { _start=self.center; _moved=YES; }
    CGPoint delta=[gesture translationInView:self.superview];
    self.center=CGPointMake(_start.x+delta.x,_start.y+delta.y);
    [self placeIn:self.superview.bounds.size];
}
- (void)togglePanel {
    _collapsed=!_collapsed;
    _rows.hidden=_collapsed;
    [_collapse setImage:[UIImage systemImageNamed:_collapsed ? @"chevron.down" : @"chevron.up"] forState:UIControlStateNormal];
    _collapse.accessibilityLabel=_collapsed ? @"展开编辑面板" : @"收起编辑面板";
    [self placeIn:self.superview.bounds.size];
}
- (void)placeIn:(CGSize)area {
    if (area.width<16 || area.height<16) return;
    CGFloat width=MIN(area.width-8,_collapsed ? 60 : 350), height=_collapsed ? 40 : 220;
    CGFloat x=_moved ? self.center.x-width/2 : (area.width-width)/2;
    // Leave room for L3+R3 below the panel on shorter landscape screens.
    CGFloat top=MIN(66,(area.height-height)/2-12);
    CGFloat y=_moved ? self.frame.origin.y : area.width<area.height || _collapsed ? 8 : top;
    self.frame=CGRectMake(MAX(0,MIN(area.width-width,x)),MAX(0,MIN(area.height-height,y)),width,height);
    if (!_collapsed) _rows.frame=CGRectInset(self.bounds,12,5);
    _collapse.frame=_collapsed ? self.bounds : CGRectMake(width-60,height-46,48,42);
}
- (void)toggleKey { self.change(@"hidden",@(!_visibility.selected)); }
- (void)slide:(UISlider *)slider {
    NSUInteger index=[_sliders indexOfObject:slider];
    if ([slider.accessibilityIdentifier isEqual:G3PadGlobalOpacity])
        slider.value=roundf(slider.value*100)/100;
    _numbers[index].text=[NSString stringWithFormat:@"%.0f%%",slider.value*100];
    self.change(slider.accessibilityIdentifier,@(slider.value));
}
- (void)showKey:(NSString *)name menu:(UIMenu *)menu values:(NSDictionary *)values
    globalOpacity:(CGFloat)opacity floating:(BOOL)floating {
    [_selector setTitle:[name stringByAppendingString:@"  "] forState:UIControlStateNormal];
    _selector.menu=menu;
    _selector.accessibilityValue=name;
    _visibility.selected=[values[@"hidden"] boolValue];
    [_visibility setImage:[UIImage systemImageNamed:_visibility.selected ? @"eye.slash" : @"eye"] forState:UIControlStateNormal];
    _visibility.accessibilityLabel=_visibility.selected ? @"显示按键" : @"隐藏按键";
    for (NSUInteger i=0;i<_sliders.count;i++) {
        UISlider *slider=_sliders[i];
        NSString *key=slider.accessibilityIdentifier;
        slider.value=[key isEqual:G3PadGlobalOpacity] ? opacity : [values[key] ?: @1 floatValue];
        slider.enabled=!(floating && [key isEqual:@"hit"]);
        _numbers[i].text=slider.enabled ? [NSString stringWithFormat:@"%.0f%%",slider.value*100] : @"浮动";
    }
}
@end
