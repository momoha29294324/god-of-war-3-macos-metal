// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <UIKit/UIKit.h>
#import <QuartzCore/QuartzCore.h>
#import <os/proc.h>
#import "PlayAspect.h"
#import "PlayOutput.h"

// Keep the same UIActions for menu selection and the adjacent step buttons.
@interface G3LauncherChoice : UIView
@property(nonatomic,readonly) UIMenu *menu;
- (instancetype)initWithName:(NSString *)name;
- (void)show:(NSString *)value menu:(UIMenu *)menu;
@end

static UIColor *g3Gold(void) { return [UIColor colorWithRed:.94 green:.75 blue:.46 alpha:1]; }
static UIColor *g3Ivory(void) { return [UIColor colorWithRed:1 green:.92 blue:.78 alpha:1]; }
static UIFont *g3TitleFont(CGFloat size) {
    return [UIFont fontWithName:@"SongtiSC-Black" size:size] ?: [UIFont systemFontOfSize:size weight:UIFontWeightBold];
}
static UIButton *g3Button(UIView *parent, NSString *text, id target, SEL action) {
    UIButton *button=[UIButton buttonWithType:UIButtonTypeCustom];
    [button setTitle:text forState:UIControlStateNormal];
    [button setTitleColor:g3Gold() forState:UIControlStateNormal];
    [button setTitleColor:UIColor.whiteColor forState:UIControlStateHighlighted];
    [button setTitleColor:[g3Ivory() colorWithAlphaComponent:.5] forState:UIControlStateDisabled];
    button.tintColor=g3Gold();
    button.titleLabel.adjustsFontSizeToFitWidth=YES;
    button.titleLabel.minimumScaleFactor=.65;
    if (action) [button addTarget:target action:action forControlEvents:UIControlEventTouchUpInside];
    [parent addSubview:button];
    return button;
}
static UILabel *g3Text(UIView *parent, NSString *text) {
    UILabel *label=[UILabel new];
    label.text=text;
    label.textColor=g3Ivory();
    label.textAlignment=NSTextAlignmentCenter;
    label.adjustsFontSizeToFitWidth=YES;
    label.minimumScaleFactor=.68;
    [parent addSubview:label];
    return label;
}
static UIView *g3Rule(UIView *parent) {
    UIView *rule=[UIView new];
    rule.backgroundColor=[g3Gold() colorWithAlphaComponent:.38];
    [parent addSubview:rule];
    return rule;
}

@implementation G3LauncherChoice {
    UILabel *_name;
    UIButton *_previous, *_value, *_next;
    UIAction *_leftAction, *_rightAction;
}
- (instancetype)initWithName:(NSString *)name {
    if (!(self=[super initWithFrame:CGRectZero])) return nil;
    _name=g3Text(self,name);
    _name.textAlignment=NSTextAlignmentLeft;
    _previous=g3Button(self,@"‹",nil,NULL);
    _value=g3Button(self,@"",nil,NULL);
    _next=g3Button(self,@"›",nil,NULL);
    _previous.accessibilityLabel=[name stringByAppendingString:@"上一项"];
    _value.accessibilityLabel=name;
    _next.accessibilityLabel=[name stringByAppendingString:@"下一项"];
    _value.showsMenuAsPrimaryAction=YES;
    _value.preferredMenuElementOrder=UIContextMenuConfigurationElementOrderFixed;
    return self;
}
- (UIMenu *)menu { return _value.menu; }
- (void)show:(NSString *)value menu:(UIMenu *)menu {
    _value.menu=menu;
    _value.accessibilityValue=value;
    [_value setTitle:value forState:UIControlStateNormal];
    NSArray<UIAction *> *items=(NSArray<UIAction *> *)menu.children;
    NSUInteger count=items.count;
    NSParameterAssert(count>0);
    NSUInteger selected=[items indexOfObjectPassingTest:^BOOL(UIAction *item,NSUInteger index,BOOL *stop) {
        return item.state==UIMenuElementStateOn;
    }];
    NSParameterAssert(selected!=NSNotFound);
    if (_leftAction) [_previous removeAction:_leftAction forControlEvents:UIControlEventTouchUpInside];
    if (_rightAction) [_next removeAction:_rightAction forControlEvents:UIControlEventTouchUpInside];
    _leftAction=selected>0 ? items[selected-1] : nil;
    _rightAction=selected+1<count ? items[selected+1] : nil;
    _previous.enabled=_leftAction && !(_leftAction.attributes&UIMenuElementAttributesDisabled);
    _next.enabled=_rightAction && !(_rightAction.attributes&UIMenuElementAttributesDisabled);
    if (!_previous.enabled) _leftAction=nil;
    if (!_next.enabled) _rightAction=nil;
    if (_leftAction) [_previous addAction:_leftAction forControlEvents:UIControlEventTouchUpInside];
    if (_rightAction) [_next addAction:_rightAction forControlEvents:UIControlEventTouchUpInside];
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGFloat w=self.bounds.size.width,h=self.bounds.size.height;
    CGFloat group=MIN(w*.64,MAX(176,w*.46)),font=MIN(23,MAX(14,h*.28));
    _name.frame=CGRectMake(0,0,w-group,h);
    _name.font=[UIFont systemFontOfSize:font weight:UIFontWeightMedium];
    _previous.frame=CGRectMake(w-group,0,44,h);
    _value.frame=CGRectMake(w-group+44,0,group-88,h);
    _next.frame=CGRectMake(w-44,0,44,h);
    _value.titleLabel.font=[UIFont systemFontOfSize:font*.94 weight:UIFontWeightMedium];
    _previous.titleLabel.font=_next.titleLabel.font=[UIFont systemFontOfSize:font*1.65 weight:UIFontWeightLight];
}
@end

typedef NS_ENUM(NSInteger, G3ShaderStatus) {
    G3ShaderMissing, G3ShaderMismatch, G3ShaderReady
};

static CAGradientLayer *g3WarningGradient(UIColor *side, UIColor *center, CGFloat inset) {
    CAGradientLayer *gradient=[CAGradientLayer layer];
    gradient.startPoint=CGPointMake(0,.5);
    gradient.endPoint=CGPointMake(1,.5);
    UIColor *clear=[side colorWithAlphaComponent:0];
    gradient.colors=@[(id)clear.CGColor,(id)side.CGColor,(id)center.CGColor,(id)side.CGColor,(id)clear.CGColor];
    gradient.locations=@[@0,@(inset),@.5,@(1-inset),@1];
    return gradient;
}

@interface G3ShaderWarning : UIView
@property(nonatomic,copy) NSString *number;
@end

@implementation G3ShaderWarning {
    CAGradientLayer *_fill, *_top, *_bottom;
    UILabel *_label;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    self.userInteractionEnabled=NO;
    self.isAccessibilityElement=YES;
    self.accessibilityTraits=UIAccessibilityTraitStaticText;
    _fill=g3WarningGradient([UIColor colorWithRed:.34 green:.02 blue:.03 alpha:.93],
                            [UIColor colorWithRed:.22 green:.01 blue:.02 alpha:.98],.18);
    UIColor *red=[UIColor colorWithRed:.94 green:.25 blue:.19 alpha:1];
    UIColor *highlight=[UIColor colorWithRed:1 green:.56 blue:.45 alpha:1];
    _top=g3WarningGradient(red,highlight,.28);
    _bottom=g3WarningGradient(red,highlight,.28);
    for (CALayer *layer in @[_fill,_top,_bottom]) [self.layer addSublayer:layer];
    _label=g3Text(self,nil);
    return self;
}
- (void)setNumber:(NSString *)number {
    _number=[number copy];
    self.accessibilityLabel=[NSString stringWithFormat:@"着色器不匹配，请导入编号为 %@ 的着色器",number];
    [self setNeedsLayout];
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGFloat w=self.bounds.size.width,h=self.bounds.size.height;
    if (!_number || h<=0) return;
    [CATransaction begin];
    [CATransaction setDisableActions:YES];
    _fill.frame=self.bounds;
    _top.frame=CGRectMake(0,0,w,1);
    _bottom.frame=CGRectMake(0,h-1,w,1);
    [CATransaction commit];
    _label.frame=CGRectInset(self.bounds,w*.055,0);
    CGFloat size=MIN(h*.39,w/32);
    UIFont *font=[UIFont systemFontOfSize:size weight:UIFontWeightMedium];
    UIColor *red=[UIColor colorWithRed:1 green:.38 blue:.31 alpha:1];
    UIImageSymbolConfiguration *config=[UIImageSymbolConfiguration configurationWithPointSize:size*1.2 weight:UIImageSymbolWeightBold];
    NSTextAttachment *icon=[NSTextAttachment new];
    icon.image=[[UIImage systemImageNamed:@"exclamationmark.triangle.fill" withConfiguration:config]
        imageWithTintColor:red renderingMode:UIImageRenderingModeAlwaysOriginal];
    NSMutableAttributedString *text=[[NSAttributedString attributedStringWithAttachment:icon] mutableCopy];
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:@"  着色器不匹配" attributes:@{
        NSFontAttributeName:[UIFont systemFontOfSize:size*1.17 weight:UIFontWeightHeavy],NSForegroundColorAttributeName:red}]];
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:@"   │   " attributes:@{
        NSFontAttributeName:font,NSForegroundColorAttributeName:[red colorWithAlphaComponent:.65]}]];
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:@"请导入编号为 " attributes:@{NSFontAttributeName:font}]];
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:_number attributes:@{
        NSFontAttributeName:[UIFont boldSystemFontOfSize:size],NSForegroundColorAttributeName:g3Gold()}]];
    [text appendAttributedString:[[NSAttributedString alloc] initWithString:@" 的着色器" attributes:@{NSFontAttributeName:font}]];
    _label.attributedText=text;
}
@end

#import "LauncherQuality.h"
#import "LauncherControls.h"
#import "LauncherAbout.h"

@interface G3Launcher : UIView
@property(nonatomic,readonly) G3LauncherQuality *quality;
@property(nonatomic,readonly) UIButton *play, *choose, *editions, *exportLogs;
@property(nonatomic,readonly) G3LauncherChoice *aspect, *scene, *output, *metalFX, *rate, *overlay;
@property(nonatomic,readonly) UISwitch *frameGen, *frameBuffer, *adaptive, *performance, *audio;
@property(nonatomic,copy) void (^resetPage)(BOOL diagnostics);
@property(nonatomic,copy) void (^returnToGame)(void);
@property(nonatomic,copy) void (^editLayout)(void);
@property(nonatomic) BOOL sceneSettingsAvailable;
- (void)openSettings;
- (void)openControlSettings;
- (void)goBack;
- (void)summary:(NSString *)scene outputHeight:(unsigned)height cap:(unsigned)cap;
- (void)discovery:(NSString *)status;
- (void)game:(NSString *)rom shader:(G3ShaderStatus)status fingerprint:(NSString *)number issue:(NSString *)issue;
@end

@implementation G3Launcher {
    UIImageView *_background, *_title;
    UIImage *_stroke;
    UIView *_home, *_settings, *_logs, *_top, *_bottom, *_divider, *_logRule, *_exportRule;
    UIScrollView *_display;
    UILabel *_credit, *_build, *_ornament, *_memory, *_message, *_heading, *_foot;
    G3ShaderWarning *_warning;
    UIButton *_open, *_back, *_start, *_resetButton, *_graphics, *_effects, *_input, *_general, *_diagnostics, *_rom;
    NSArray<UIButton *> *_tabs;
    G3LauncherControls *_controls;
    G3LauncherAbout *_about;
    NSArray<UILabel *> *_captions;
    NSArray<UIView *> *_displayRules;
    NSString *_resolution;
    unsigned _outputHeight, _cap;
}
- (instancetype)initWithFrame:(CGRect)frame {
    if (!(self=[super initWithFrame:frame])) return nil;
    _sceneSettingsAvailable=YES;
    self.backgroundColor=[UIColor colorWithRed:.08 green:.035 blue:.025 alpha:1];
    NSBundle *bundle=NSBundle.mainBundle;
    NSString *root=[bundle.resourcePath stringByAppendingPathComponent:@"Launcher"];
    NSDictionary *build=[NSDictionary dictionaryWithContentsOfFile:[root stringByAppendingPathComponent:@"Build.plist"]];
    _background=[[UIImageView alloc] initWithImage:[UIImage imageWithContentsOfFile:[root stringByAppendingPathComponent:@"Backdrop.jpg"]]];
    [self addSubview:_background];
    _home=[UIView new]; [self addSubview:_home];
    _title=[[UIImageView alloc] initWithImage:[UIImage imageWithContentsOfFile:[root stringByAppendingPathComponent:@"Title.png"]]];
    _title.isAccessibilityElement=YES;
    _title.accessibilityLabel=@"战神 III 重制版";
    [_home addSubview:_title];
    _stroke=[UIImage imageWithContentsOfFile:[root stringByAppendingPathComponent:@"Stroke.png"]];
    _credit=g3Text(_home,@"@南方");
    _play=g3Button(_home,@"▶   启 动 游 戏   ◀",nil,NULL);
    _play.accessibilityLabel=@"启动游戏";
    _play.accessibilityIdentifier=@"launcher.play";
    [_play setBackgroundImage:_stroke forState:UIControlStateNormal];
    [_play setTitleColor:g3Ivory() forState:UIControlStateNormal];
    _open=g3Button(_home,@"设置",self,@selector(openSettings));
    _open.accessibilityLabel=@"设置";
    _open.accessibilityIdentifier=@"launcher.settings";
    _message=g3Text(_home,nil);
    _message.numberOfLines=2;
    _warning=[G3ShaderWarning new];
    _warning.hidden=YES;
    [_home addSubview:_warning];
    _ornament=g3Text(_home,@"──────  ◆  Ω  ◆  ──────");
    _ornament.textColor=g3Gold();
    _rom=g3Button(_home,@"游戏镜像",self,@selector(importFile));
    _editions=g3Button(_home,@"选择镜像 ▾",nil,NULL);
    _editions.showsMenuAsPrimaryAction=YES;
    _choose=g3Button(_home,@"着色器",nil,NULL);
    _editions.hidden=YES;
    _memory=g3Text(_home,nil);
    _build=g3Text(_home,[NSString stringWithFormat:@"v%@　·　%@　·　%@",
        [bundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"],build[@"revision"],build[@"date"]]);
    _build.textColor=[g3Ivory() colorWithAlphaComponent:.75];
    _settings=[UIView new]; [self addSubview:_settings];
    _settings.backgroundColor=[UIColor colorWithWhite:.025 alpha:.74];
    _heading=g3Text(_settings,@"设 置");
    _back=g3Button(_settings,@"‹  返回",self,@selector(goBack));
    _start=g3Button(_settings,@"开始游戏",self,@selector(startOrResume));
    UIButtonConfiguration *startStyle=[UIButtonConfiguration plainButtonConfiguration];
    startStyle.image=[UIImage systemImageNamed:@"play.fill"];
    startStyle.imagePadding=8;
    startStyle.contentInsets=NSDirectionalEdgeInsetsZero;
    startStyle.baseForegroundColor=g3Gold();
    _start.configuration=startStyle;
    _start.accessibilityIdentifier=@"launcher.startOrResume";
    _graphics=g3Button(_settings,@" 画面显示",self,@selector(showTab:));
    _effects=g3Button(_settings,@" 画面特效",self,@selector(showTab:));
    _input=g3Button(_settings,@" 操控",self,@selector(showTab:));
    _input.accessibilityLabel=@"操控";
    _input.accessibilityIdentifier=@"launcher.controls";
    _general=g3Button(_settings,@" 通用",self,@selector(showTab:));
    _general.accessibilityIdentifier=@"launcher.general";
    _diagnostics=g3Button(_settings,@" 诊断日志",self,@selector(showTab:));
    _tabs=@[_graphics,_effects,_input,_general,_diagnostics];
    _top=g3Rule(_settings); _bottom=g3Rule(_settings); _divider=g3Rule(_settings);
    _display=[UIScrollView new];
    _display.contentInsetAdjustmentBehavior=UIScrollViewContentInsetAdjustmentNever;
    _display.indicatorStyle=UIScrollViewIndicatorStyleWhite;
    [_settings addSubview:_display];
    _quality=[[G3LauncherQuality alloc] initWithFrame:CGRectZero]; [_display addSubview:_quality];
    _controls=[[G3LauncherControls alloc] initWithFrame:CGRectZero]; [_display addSubview:_controls];
    __weak G3Launcher *owner=self;
    _controls.editLayout=^{ if (owner.editLayout) owner.editLayout(); };
    _about=[[G3LauncherAbout alloc] initWithBuild:build]; [_display addSubview:_about];
    _logs=[UIView new]; [_display addSubview:_logs];
    _resetButton=g3Button(_display,@"恢复本页默认",self,@selector(reset));
    _resetButton.accessibilityIdentifier=@"launcher.resetPage";
    _aspect=[[G3LauncherChoice alloc] initWithName:@"画面比例"];
    _scene=[[G3LauncherChoice alloc] initWithName:@"渲染分辨率"];
    _output=[[G3LauncherChoice alloc] initWithName:@"输出分辨率"];
    _metalFX=[[G3LauncherChoice alloc] initWithName:@"MetalFX 超分"];
    _rate=[[G3LauncherChoice alloc] initWithName:@"帧率"];
    _overlay=[[G3LauncherChoice alloc] initWithName:@"性能浮窗"];
    for (UIView *row in @[_aspect,_scene,_output,_metalFX,_rate,_overlay]) [_display addSubview:row];
    _frameGen=[UISwitch new]; _performance=[UISwitch new]; _audio=[UISwitch new];
    _frameBuffer=[UISwitch new];
    _frameBuffer.accessibilityHint=@"最多延迟一帧，缓解画面卡顿";
    _adaptive=[UISwitch new];
    _adaptive.accessibilityHint=@"开启后以渲染分辨率为上限，按负载自动调整";
    _captions=@[g3Text(_display,@"动态分辨率"),g3Text(_display,@"补帧"),
                g3Text(_display,@"帧缓冲"),
                g3Text(_logs,@"性能诊断"),g3Text(_logs,@"掉音诊断")];
    _displayRules=@[g3Rule(_display),g3Rule(_display),g3Rule(_display),g3Rule(_display),g3Rule(_display),g3Rule(_display),g3Rule(_display),g3Rule(_display)];
    _logRule=g3Rule(_logs);
    _exportRule=g3Rule(_logs);
    _exportLogs=g3Button(_logs,@"导出日志",nil,NULL);
    _exportLogs.contentHorizontalAlignment=UIControlContentHorizontalAlignmentLeft;
    _exportLogs.accessibilityIdentifier=@"launcher.exportLogs";
    NSUInteger i=0;
    for (UISwitch *control in @[_adaptive,_frameGen,_frameBuffer,_performance,_audio]) {
        UILabel *caption=_captions[i++];
        caption.textAlignment=NSTextAlignmentLeft;
        control.accessibilityLabel=caption.text;
        control.onTintColor=[UIColor colorWithRed:.63 green:.13 blue:.07 alpha:1];
        [control sizeToFit];
        [caption.superview addSubview:control];
    }
    _foot=g3Text(_settings,nil);
    _foot.textColor=[g3Ivory() colorWithAlphaComponent:.8];
    [self discovery:@"正在检查镜像"];
    [self goBack];
    return self;
}
- (void)importFile { [_choose sendActionsForControlEvents:UIControlEventTouchUpInside]; }
- (void)openSettings { [self openSettingsTab:_graphics]; }
- (void)openControlSettings { [self openSettingsTab:_input]; }
- (void)openSettingsTab:(UIButton *)tab {
    [_start setTitle:self.returnToGame ? @"继续游戏" : @"开始游戏" forState:UIControlStateNormal];
    _start.enabled=self.returnToGame!=nil || _play.enabled;
    [self showTab:tab];
    _settings.hidden=NO; _home.hidden=YES;
    UIAccessibilityPostNotification(UIAccessibilityScreenChangedNotification,_heading);
}
- (void)startOrResume {
    if (self.returnToGame) [self goBack];
    else [_play sendActionsForControlEvents:UIControlEventTouchUpInside];
}
- (void)goBack {
    _settings.hidden=YES; _home.hidden=NO;
    [self setNeedsLayout];
    if (self.returnToGame) {
        void (^done)(void)=self.returnToGame;
        self.returnToGame=nil;
        done();
        return;
    }
    UIAccessibilityPostNotification(UIAccessibilityScreenChangedNotification,_open);
}
- (void)showTab:(UIButton *)sender {
    _quality.hidden=sender!=_effects;
    if (sender==_effects) [_quality reload];
    _controls.hidden=sender!=_input;
    _about.hidden=sender!=_general;
    if (sender==_input) [_controls reload];
    _logs.hidden=sender!=_diagnostics;
    for (UIButton *button in _tabs) {
        button.selected=button==sender;
        [button setBackgroundImage:button.selected ? _stroke : nil forState:UIControlStateNormal];
    }
    if (sender==_graphics && self.returnToGame) _foot.text=@"画面设置立即生效。补帧开启时使用独立缓冲。";
    else if (sender==_input) _foot.text=@"触觉反馈仅用于虚拟按键，设为 0% 可关闭。";
    else if (sender==_general || sender==_effects) _foot.text=nil;
    else if (sender==_diagnostics) _foot.text=@"下次启动游戏时记录到 log.txt";
    else _foot.text=@"选择 60 FPS 或以下的固定帧率即可开启补帧。";
    _display.contentOffset=CGPointZero;
    [self setNeedsLayout];
}
- (UIAlertController *)resetConfirmation {
    UIButton *tab=nil;
    for (UIButton *button in _tabs) if (button.selected) tab=button;
    NSAssert(tab && tab!=_general,@"This page has no settings to reset");
    NSString *page=[tab.currentTitle stringByTrimmingCharactersInSet:NSCharacterSet.whitespaceCharacterSet];
    UIAlertController *alert=[UIAlertController alertControllerWithTitle:@"恢复本页默认？"
        message:[NSString stringWithFormat:@"将恢复「%@」的默认设置。",page] preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"取消" style:UIAlertActionStyleCancel handler:nil]];
    __weak G3Launcher *owner=self;
    [alert addAction:[UIAlertAction actionWithTitle:@"恢复" style:UIAlertActionStyleDestructive handler:^(UIAlertAction *action) {
        [owner restorePage:tab];
    }]];
    return alert;
}
- (void)restorePage:(UIButton *)tab {
    if (tab==_effects) [_quality reset];
    else if (tab==_input) [_controls reset];
    else self.resetPage(tab==_diagnostics);
}
- (void)reset {
    UIResponder *owner=self.nextResponder;
    while (owner && ![owner isKindOfClass:UIViewController.class]) owner=owner.nextResponder;
    NSAssert(owner,@"Settings must belong to a view controller");
    [(UIViewController *)owner presentViewController:[self resetConfirmation] animated:YES completion:nil];
}
- (void)discovery:(NSString *)status {
    _warning.hidden=YES;
    _message.hidden=NO;
    _message.text=status;
    [_choose setImage:nil forState:UIControlStateNormal];
    [_choose setTitle:@"着色器" forState:UIControlStateNormal];
    _choose.accessibilityValue=nil;
    _start.enabled=_play.enabled=_choose.enabled=_editions.enabled=_rom.enabled=NO;
    _open.enabled=NO;
}
- (void)game:(NSString *)rom shader:(G3ShaderStatus)status fingerprint:(NSString *)number issue:(NSString *)issue {
    BOOL found=status==G3ShaderReady, mismatch=status==G3ShaderMismatch;
    _open.enabled=_choose.enabled=_editions.enabled=_rom.enabled=YES;
    _start.enabled=_play.enabled=rom && found;
    _warning.hidden=!mismatch;
    if (mismatch) {
        _warning.number=number;
        _warning.accessibilityHint=issue;
    }
    _message.hidden=mismatch;
    _message.text=issue;
    _rom.hidden=!_editions.hidden;
    [_rom setTitle:rom ? @"✓ 游戏镜像" : @"导入游戏镜像" forState:UIControlStateNormal];
    [_editions setTitle:rom ? @"✓ 游戏镜像 ▾" : @"选择镜像 ▾" forState:UIControlStateNormal];
    _rom.accessibilityValue=_editions.accessibilityValue=rom;
    NSString *prefix=found ? @"✓ " : mismatch ? @"  导入" : @"导入";
    [_choose setTitle:[NSString stringWithFormat:@"%@着色器 %@",prefix,number] forState:UIControlStateNormal];
    [_choose setImage:mismatch ? [UIImage systemImageNamed:@"xmark"] : nil forState:UIControlStateNormal];
    _choose.tintColor=[UIColor colorWithRed:1 green:.22 blue:.18 alpha:1];
    [_choose setTitleColor:mismatch ? [UIColor colorWithRed:1 green:.51 blue:.45 alpha:1] : g3Gold()
                  forState:UIControlStateNormal];
    _choose.accessibilityValue=mismatch ? @"着色器不匹配" : nil;
    _choose.accessibilityHint=_rom.accessibilityHint=@"选择本地游戏镜像或着色器";
    [self setNeedsLayout];
}
- (void)summary:(NSString *)scene outputHeight:(unsigned)height cap:(unsigned)cap {
    _resolution=scene; _outputHeight=height; _cap=cap;
    [self setNeedsLayout];
}
- (void)layoutSubviews {
    [super layoutSubviews];
    CGRect safe=self.safeAreaLayoutGuide.layoutFrame;
    CGFloat w=safe.size.width,h=safe.size.height;
    if (w<1 || h<1) return;
    CGFloat x=safe.origin.x,y=safe.origin.y,mid=CGRectGetMidX(safe);
    CGFloat u=MIN(7,MIN(h/100,w/120));
    _background.frame=self.bounds;
    _background.contentMode=w<h ? UIViewContentModeScaleAspectFill : UIViewContentModeScaleToFill;
    _home.frame=_settings.frame=self.bounds;
    CGFloat logo=MIN(w,115*u);
    _title.frame=CGRectMake(mid-logo/2,y+.024*h,logo,logo/4.14);
    _credit.font=[UIFont systemFontOfSize:MAX(13,u*3.1) weight:UIFontWeightMedium];
    _credit.frame=CGRectMake(x,CGRectGetMaxY(_title.frame),w,MAX(18,u*4.4));
    CGFloat row=MAX(44,13*u),menuWidth=MIN(w,MAX(285,74*u));
    _play.titleLabel.font=g3TitleFont(MAX(18,5.7*u));
    _play.frame=CGRectMake(mid-menuWidth/2,y+.53*h-row,menuWidth,row);
    _open.frame=CGRectOffset(_play.frame,0,row);
    NSString *summary=[NSString stringWithFormat:@"渲染 %@  输出 %@  %@",
        _resolution,g3OutputLabel(_outputHeight),_cap ? [NSString stringWithFormat:@"%u FPS%@",_cap,_frameGen.on ? @" + 补帧" : @""] : @"帧率自动"];
    _open.accessibilityValue=summary;
    NSMutableAttributedString *title=[[NSMutableAttributedString alloc] initWithString:summary attributes:@{
        NSFontAttributeName:[UIFont systemFontOfSize:MAX(13,3.45*u) weight:UIFontWeightMedium],
        NSForegroundColorAttributeName:g3Ivory()}];
    [title appendAttributedString:[[NSAttributedString alloc] initWithString:@"   设 置" attributes:@{
        NSFontAttributeName:g3TitleFont(4.7*u),NSForegroundColorAttributeName:g3Gold()}]];
    [_open setAttributedTitle:title forState:UIControlStateNormal];
    _message.frame=CGRectMake(x,CGRectGetMaxY(_open.frame),w,MAX(32,h*.103));
    _message.font=[UIFont systemFontOfSize:MAX(12,3*u)];
    CGFloat warningWidth=MIN(w,116*u),warningHeight=MIN(8.5*u,CGRectGetHeight(_message.frame));
    _warning.frame=CGRectMake(mid-warningWidth/2,CGRectGetMidY(_message.frame)-warningHeight/2,warningWidth,warningHeight);
    [_choose setPreferredSymbolConfiguration:[UIImageSymbolConfiguration configurationWithPointSize:MAX(13,3.3*u)
                                             weight:UIImageSymbolWeightHeavy] forImageInState:UIControlStateNormal];
    CGFloat footer=MIN(w,MAX(356,u*94)),start=mid-footer/2;
    _ornament.frame=CGRectMake(start,y+.763*h,footer,.06*h);
    _ornament.font=g3TitleFont(3.6*u);
    CGFloat line=CGRectGetMidY(safe)+.37*h;
    size_t bytes=os_proc_available_memory();
    _memory.text=bytes ? [NSString stringWithFormat:@"可用内存 %.2f GB",bytes/1073741824.] : @"可用内存 —";
    _editions.frame=_rom.frame=CGRectMake(start,line-22,footer*.3,44);
    _choose.frame=CGRectMake(start+footer*.3,line-22,footer*.37,44);
    _memory.frame=CGRectMake(start+footer*.67,line-22,footer*.33,44);
    _build.frame=CGRectMake(x,y+.925*h,w,.06*h);
    _build.font=[UIFont systemFontOfSize:MAX(11,2.6*u)];
    _editions.titleLabel.font=_rom.titleLabel.font=_choose.titleLabel.font=_memory.font=
        [UIFont systemFontOfSize:MAX(12,3*u) weight:UIFontWeightMedium];
    [self layoutSettings:safe unit:u];
}
- (void)layoutSettings:(CGRect)safe unit:(CGFloat)u {
    CGFloat w=safe.size.width,h=safe.size.height;
    CGFloat left=safe.origin.x+w*.045,top=safe.origin.y;
    CGFloat right=CGRectGetMaxX(safe)-w*.045;
    CGFloat header=MAX(44,MIN(76,h*.16)),footer=MAX(32,MIN(56,h*.1));
    _heading.font=g3TitleFont(MAX(18,6*u));
    _heading.frame=CGRectMake(left+74,top,MAX(0,right-left-194),header);
    _back.frame=CGRectMake(left,top,74,header);
    _start.frame=CGRectMake(right-120,top,120,header);
    UIFont *actionFont=[UIFont systemFontOfSize:MAX(14,MIN(20,3.4*u))];
    _back.titleLabel.font=_resetButton.titleLabel.font=actionFont;
    UIButtonConfiguration *startStyle=_start.configuration;
    UIImage *symbol=[UIImage systemImageNamed:@"play.fill" withConfiguration:
        [UIImageSymbolConfiguration configurationWithPointSize:actionFont.pointSize]];
    CGFloat iconSize=actionFont.pointSize*actionFont.capHeight/symbol.size.height;
    startStyle.image=[UIImage systemImageNamed:@"play.fill" withConfiguration:
        [UIImageSymbolConfiguration configurationWithPointSize:iconSize]];
    startStyle.titleTextAttributesTransformer=^NSDictionary *(NSDictionary *attributes) {
        NSMutableDictionary *result=[attributes mutableCopy];
        result[NSFontAttributeName]=actionFont;
        return result;
    };
    _start.configuration=startStyle;
    _top.frame=CGRectMake(left,top+header,right-left,1);
    _bottom.frame=CGRectMake(left,top+h-footer,right-left,1);
    _foot.frame=CGRectMake(left,CGRectGetMaxY(_bottom.frame),right-left,footer-1);
    _foot.font=[UIFont systemFontOfSize:MAX(12,MIN(17,3*u))];
    BOOL compact=w<560 || h<320;
    CGFloat bodyTop=CGRectGetMaxY(_top.frame)+8;
    CGFloat tabWidth=compact ? (right-left)/_tabs.count : w*.235;
    CGFloat inset=compact ? left : left+w*.32;
    if (compact) bodyTop+=52;
    CGFloat available=MAX(44,CGRectGetMinY(_bottom.frame)-bodyTop-8),span=right-inset;
    CGFloat tabHeight=MIN(68,available/_tabs.count);
    CGFloat tabTop=bodyTop+(available-tabHeight*_tabs.count)/2;
    NSArray *symbols=@[@"display",@"sparkles",@"gamecontroller",@"gearshape",@"waveform.path.ecg"];
    for (NSUInteger i=0;i<_tabs.count;i++) {
        UIButton *tab=_tabs[i];
        tab.frame=compact ? CGRectMake(left+i*tabWidth,CGRectGetMaxY(_top.frame)+8,tabWidth,44) :
                            CGRectMake(left,tabTop+i*tabHeight,tabWidth,tabHeight);
        tab.titleLabel.font=g3TitleFont(MAX(14,MIN(25,u*4.1)));
        [tab setImage:compact ? nil : [UIImage systemImageNamed:symbols[i]] forState:UIControlStateNormal];
    }
    _divider.hidden=compact;
    _divider.frame=CGRectMake(inset-w*.045,bodyTop,1,available);
    _display.frame=CGRectMake(inset,bodyTop,span,available);
    CGFloat row=MAX(44,MIN(68,available/6));
    BOOL graphics=_graphics.selected,narrow=span<460;
    NSArray<G3LauncherChoice *> *choices=self.sceneSettingsAvailable ?
        @[_aspect,_scene,_output,_metalFX,_rate] : @[_output,_rate];
    for (G3LauncherChoice *choice in @[_aspect,_scene,_output,_metalFX,_rate,_overlay]) choice.hidden=YES;
    for (NSUInteger i=0;i<choices.count;i++) {
        choices[i].hidden=!graphics;
        choices[i].frame=CGRectMake(0,i*row,span,row);
    }
    CGFloat switchTop=choices.count*row;
    NSArray<UISwitch *> *switches=@[_adaptive,_frameGen,_frameBuffer];
    NSUInteger switchIndex=0;
    for (NSUInteger i=0;i<switches.count;i++) {
        UISwitch *control=switches[i];
        UILabel *caption=_captions[i];
        BOOL visible=graphics && (control!=_adaptive || self.sceneSettingsAvailable);
        caption.hidden=control.hidden=!visible;
        if (control==_adaptive && !self.sceneSettingsAvailable) continue;
        CGFloat cell=narrow ? span : (span-24)/2;
        CGFloat x=narrow ? 0 : (switchIndex%2)*(cell+24);
        CGFloat y=switchTop+(narrow ? switchIndex : switchIndex/2)*row;
        caption.font=[UIFont systemFontOfSize:MIN(23,MAX(14,row*.28)) weight:UIFontWeightMedium];
        caption.frame=CGRectMake(x,y,MAX(0,cell-control.bounds.size.width-9),row);
        control.center=CGPointMake(x+cell-control.bounds.size.width/2-4,y+row/2);
        switchIndex++;
    }
    CGFloat displayRows=choices.count+(narrow ? switchIndex : (switchIndex+1)/2)+1;
    _overlay.hidden=!graphics;
    _overlay.frame=CGRectMake(0,(displayRows-1)*row,span,row);
    for (NSUInteger i=0;i<_displayRules.count;i++) {
        _displayRules[i].hidden=!graphics || i+1>=displayRows;
        _displayRules[i].frame=CGRectMake(0,(i+1)*row,span,.5);
    }
    _quality.frame=CGRectMake(0,0,span,row*G3QualityRows+2*G3QualityHeaderHeight);
    _controls.frame=(CGRect){CGPointZero,[_controls sizeThatFits:CGSizeMake(span,available)]};
    _about.frame=(CGRect){CGPointZero,[_about sizeThatFits:CGSizeMake(span,available)]};
    _logs.frame=CGRectMake(0,0,span,row*3);
    _exportRule.frame=CGRectMake(0,row*2,span,.5);
    _exportLogs.frame=CGRectMake(0,row*2,span,row);
    _exportLogs.titleLabel.font=[UIFont systemFontOfSize:MIN(23,MAX(14,row*.28)) weight:UIFontWeightMedium];
    _logRule.frame=CGRectMake(0,row,span,.5);
    for (NSUInteger i=0;i<2;i++) {
        UISwitch *control=i ? _audio : _performance;
        UILabel *caption=_captions[i+3];
        caption.font=[UIFont systemFontOfSize:MIN(23,MAX(14,row*.28)) weight:UIFontWeightMedium];
        caption.frame=CGRectMake(0,i*row,span-control.bounds.size.width-9,row);
        control.center=CGPointMake(span-control.bounds.size.width/2-4,(i+.5)*row);
    }
    CGFloat contentHeight=graphics ? displayRows*row : !_quality.hidden ? _quality.bounds.size.height :
        !_controls.hidden ? _controls.bounds.size.height : !_about.hidden ? _about.bounds.size.height : _logs.bounds.size.height;
    _resetButton.hidden=_general.selected;
    _resetButton.frame=CGRectMake(0,MAX(contentHeight+16,available-52),span,44);
    _display.contentSize=CGSizeMake(span,_resetButton.hidden ? MAX(available,contentHeight) : CGRectGetMaxY(_resetButton.frame)+8);
}

@end
