// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "TouchPad.h"
#import "OverlaySettings.h"
#import <GameController/GameController.h>
#if G3_PLAY_ASPECT
#import "PlayCheats.h"
#import "MobileColorMenu.h"
#import "TextureTraceUI.h"
#endif

// Game dialogs may still arrive while the menu is open.
typedef NS_ENUM(NSInteger, G3QuickPage) {
    G3QuickRoot, G3QuickOverlay, G3QuickResolution, G3QuickRate, G3QuickControls,
#if G3_PLAY_ASPECT
    G3QuickEffects, G3QuickCheats, G3QuickTrace,
#endif
};

@interface G3QuickPanel : UIViewController
@property(nonatomic) G3QuickPage page;
@property(nonatomic,readonly) UIStackView *rows;
@end
@implementation G3QuickPanel
- (void)viewDidLoad {
    [super viewDidLoad];
    UIScrollView *scroll=[[UIScrollView alloc] initWithFrame:self.view.bounds];
    scroll.autoresizingMask=UIViewAutoresizingFlexibleWidth|UIViewAutoresizingFlexibleHeight;
    scroll.accessibilityIdentifier=@"game.quickMenu.list";
    [self.view addSubview:scroll];
    _rows=[UIStackView new];
    _rows.axis=UILayoutConstraintAxisVertical;
    _rows.translatesAutoresizingMaskIntoConstraints=NO;
    [scroll addSubview:_rows];
    [NSLayoutConstraint activateConstraints:@[
        [_rows.widthAnchor constraintEqualToAnchor:scroll.frameLayoutGuide.widthAnchor constant:-20],
        [_rows.leadingAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.leadingAnchor constant:10],
        [_rows.trailingAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.trailingAnchor constant:-10],
        [_rows.topAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.topAnchor constant:8],
        [_rows.bottomAnchor constraintEqualToAnchor:scroll.contentLayoutGuide.bottomAnchor constant:-8]
    ]];
}
@end

// TouchNX-style floating gear. Keep it outside the pad so a hardware controller
// or a hidden pad never removes the way back to the touch layout.
@interface G3QuickMenu : UIButton <UIPopoverPresentationControllerDelegate>
@property(nonatomic,strong) UIMenu *graphics, *rates;
@property(nonatomic,weak) UISwitch *frameGeneration;
@property(nonatomic,copy) NSString *resolution;
@property(nonatomic,copy) void (^openSettings)(void);
@property(nonatomic,copy) void (^openControlSettings)(void);
- (void)reload;
@property(nonatomic,copy) void (^updateHUD)(void);
#if G3_PLAY_ASPECT
@property(nonatomic,copy) void (^applyColor)(G3DisplaySettings settings);
#endif
- (instancetype)initWithOwner:(UIViewController *)owner pad:(G3TouchPad *)pad;
- (void)place;
@end

@implementation G3QuickMenu {
    __weak UIViewController *_owner;
    __weak G3QuickPanel *_panel;
    __weak G3TouchPad *_pad;
    UITapGestureRecognizer *_recover;
    CGPoint _position, _start;
}
static UIButton *g3QuickRow(NSString *name, NSString *symbol, NSString *value, BOOL disclosure) {
    UIButton *button=[UIButton buttonWithType:UIButtonTypeSystem];
    UIListContentConfiguration *config=[UIListContentConfiguration valueCellConfiguration];
    config.text=name;
    config.secondaryText=value;
    config.textProperties.color=UIColor.labelColor;
    config.secondaryTextProperties.color=UIColor.secondaryLabelColor;
    config.secondaryTextProperties.font=[UIFont systemFontOfSize:15];
    config.image=symbol ? [UIImage systemImageNamed:symbol] : nil;
    config.imageProperties.tintColor=UIColor.labelColor;
    config.imageProperties.reservedLayoutSize=CGSizeMake(symbol ? 26 : 0,0);
    config.imageToTextPadding=10;
    config.directionalLayoutMargins=NSDirectionalEdgeInsetsMake(0,8,0,disclosure ? 28 : 8);
    UIListContentView *content=[[UIListContentView alloc] initWithConfiguration:config];
    content.userInteractionEnabled=NO;
    content.frame=button.bounds;
    content.autoresizingMask=UIViewAutoresizingFlexibleWidth|UIViewAutoresizingFlexibleHeight;
    [button addSubview:content];
    button.accessibilityLabel=name;
    button.accessibilityValue=value;
    if (disclosure) {
        UIImageView *arrow=[[UIImageView alloc] initWithImage:[UIImage systemImageNamed:@"chevron.right"
            withConfiguration:[UIImageSymbolConfiguration configurationWithPointSize:13 weight:UIImageSymbolWeightSemibold]]];
        arrow.tintColor=UIColor.tertiaryLabelColor;
        arrow.translatesAutoresizingMaskIntoConstraints=NO;
        [button addSubview:arrow];
        [arrow.centerYAnchor constraintEqualToAnchor:button.centerYAnchor].active=YES;
        [arrow.trailingAnchor constraintEqualToAnchor:button.trailingAnchor constant:-8].active=YES;
    }
    [button.heightAnchor constraintEqualToConstant:44].active=YES;
    return button;
}
static void g3QuickDivider(UIStackView *rows) {
    UIView *line=[UIView new];
    line.backgroundColor=UIColor.separatorColor;
    [line.heightAnchor constraintEqualToConstant:1].active=YES;
    [rows addArrangedSubview:line];
}
static UIButton *g3QuickOption(NSString *name, BOOL selected) {
    UIButton *button=g3QuickRow(name,nil,nil,NO);
    if (selected) {
        button.accessibilityTraits|=UIAccessibilityTraitSelected;
        UIImageView *tick=[[UIImageView alloc] initWithImage:[UIImage systemImageNamed:@"checkmark"]];
        tick.tintColor=UIColor.systemBlueColor;
        tick.translatesAutoresizingMaskIntoConstraints=NO;
        [button addSubview:tick];
        [tick.centerYAnchor constraintEqualToAnchor:button.centerYAnchor].active=YES;
        [tick.trailingAnchor constraintEqualToAnchor:button.trailingAnchor constant:-10].active=YES;
    }
    return button;
}
- (instancetype)initWithOwner:(UIViewController *)owner pad:(G3TouchPad *)pad {
    if (!(self=[super initWithFrame:CGRectMake(0,0,44,44)])) return nil;
    _owner=owner; _pad=pad;
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    NSArray *point=[prefs arrayForKey:@"G3QuickPosition"];
    // TouchNX defaults to the top centre; keep this clear of the game controls.
    _position=point.count==2 ? CGPointMake([point[0] doubleValue],[point[1] doubleValue]) : CGPointMake(.68,.02);
    [self setImage:[UIImage systemImageNamed:@"gearshape.fill"] forState:UIControlStateNormal];
    self.tintColor=UIColor.whiteColor;
    self.backgroundColor=[UIColor colorWithWhite:.12 alpha:.6];
    self.layer.cornerRadius=22;
    self.layer.borderWidth=.5;
    self.layer.borderColor=[UIColor colorWithWhite:1 alpha:.25].CGColor;
    self.accessibilityLabel=@"快捷菜单";
    self.accessibilityHint=@"轻点打开，拖动可移动";
    self.accessibilityIdentifier=@"game.quickMenu";
    [self addTarget:self action:@selector(openMenu) forControlEvents:UIControlEventTouchUpInside];
    [self addGestureRecognizer:[[UIPanGestureRecognizer alloc] initWithTarget:self action:@selector(drag:)]];
    NSNotificationCenter *center=NSNotificationCenter.defaultCenter;
    [center addObserver:self selector:@selector(controllerChanged:) name:GCControllerDidConnectNotification object:nil];
    [center addObserver:self selector:@selector(controllerChanged:) name:GCControllerDidDisconnectNotification object:nil];
    _recover=[[UITapGestureRecognizer alloc] initWithTarget:self action:@selector(showGear)];
    _recover.numberOfTouchesRequired=3;
    _recover.numberOfTapsRequired=2;
    _recover.cancelsTouchesInView=NO;
    _recover.delaysTouchesEnded=NO;
    [owner.view addGestureRecognizer:_recover];
    [owner.view addSubview:self];
    [self place];
    return self;
}
- (CGRect)travel {
    UIView *parent=self.superview;
    UIEdgeInsets insets=parent.safeAreaInsets;
    return CGRectMake(22,22+insets.top,MAX(0,parent.bounds.size.width-44),
                      MAX(0,parent.bounds.size.height-insets.top-insets.bottom-44));
}
- (void)place {
    self.alpha=[NSUserDefaults.standardUserDefaults floatForKey:@"G3QuickOpacity"] ?: .4;
    CGRect travel=self.travel;
    self.center=CGPointMake(travel.origin.x+travel.size.width*_position.x,
                            travel.origin.y+travel.size.height*_position.y);
    BOOL playing=!_pad.hidden && !_pad.editingLayout;
    _recover.enabled=playing && [NSUserDefaults.standardUserDefaults boolForKey:@"G3QuickHidden"];
    self.hidden=!playing || _recover.enabled;
    if (self.hidden && _panel) [_panel dismissViewControllerAnimated:NO completion:nil];
    if (_panel) _panel.popoverPresentationController.sourceRect=self.frame;
    if (!self.hidden && self.superview.subviews.lastObject!=self) [self.superview bringSubviewToFront:self];
}
- (void)drag:(UIPanGestureRecognizer *)gesture {
    if (gesture.state==UIGestureRecognizerStateBegan) {
        [self cancelTrackingWithEvent:nil];
        _start=self.center;
    }
    CGRect area=self.travel;
    CGPoint d=[gesture translationInView:self.superview];
    _position=CGPointMake(MIN(1,MAX(0,(_start.x+d.x-area.origin.x)/MAX(1,area.size.width))),
                          MIN(1,MAX(0,(_start.y+d.y-area.origin.y)/MAX(1,area.size.height))));
    [self place];
    if (gesture.state==UIGestureRecognizerStateEnded || gesture.state==UIGestureRecognizerStateCancelled)
        [NSUserDefaults.standardUserDefaults setObject:@[@(_position.x),@(_position.y)] forKey:@"G3QuickPosition"];
}
- (void)showGear {
    [NSUserDefaults.standardUserDefaults removeObjectForKey:@"G3QuickHidden"];
    [self place];
}
- (UIModalPresentationStyle)adaptivePresentationStyleForPresentationController:(UIPresentationController *)controller
                                                          traitCollection:(UITraitCollection *)traits {
    return UIModalPresentationNone;
}
- (void)openMenu {
    if (_owner.presentedViewController || self.hidden) return;
    [_pad reset];
    G3QuickPanel *panel=[G3QuickPanel new];
    _panel=panel;
    panel.modalPresentationStyle=UIModalPresentationPopover;
    panel.overrideUserInterfaceStyle=UIUserInterfaceStyleDark;
    UIPopoverPresentationController *popover=panel.popoverPresentationController;
    popover.sourceView=self.superview;
    popover.sourceRect=self.frame;
    popover.permittedArrowDirections=UIPopoverArrowDirectionAny;
    popover.delegate=self;
    [panel loadViewIfNeeded];
    [self reload];
    [_owner presentViewController:panel animated:YES completion:nil];
}
- (void)controllerChanged:(NSNotification *)notice {
    if (_panel.page==G3QuickControls) _panel.page=G3QuickRoot;
    [self reload];
}
- (void)navigate:(UIButton *)sender {
    _panel.page=sender.tag;
    [self reload];
    UIAccessibilityPostNotification(UIAccessibilityScreenChangedNotification,_panel.rows.arrangedSubviews.firstObject);
}
- (void)addRow:(NSString *)name icon:(NSString *)icon value:(NSString *)value page:(G3QuickPage)page action:(SEL)action {
    UIButton *button=g3QuickRow(name,icon,value,page!=G3QuickRoot);
    button.tag=page;
    [button addTarget:self action:action ?: @selector(navigate:) forControlEvents:UIControlEventTouchUpInside];
    if (action==@selector(editLayout)) button.accessibilityIdentifier=@"game.quickMenu.layout";
    [_panel.rows addArrangedSubview:button];
}
- (void)addTitle:(NSString *)title {
    UIButton *back=g3QuickRow(title,@"chevron.left",nil,NO);
    back.accessibilityLabel=@"返回快捷菜单";
    back.accessibilityValue=title;
    back.accessibilityIdentifier=@"game.quickMenu.back";
    [back addTarget:self action:@selector(navigate:) forControlEvents:UIControlEventTouchUpInside];
    [_panel.rows addArrangedSubview:back];
    g3QuickDivider(_panel.rows);
}
- (UISwitch *)addSwitch:(NSString *)title on:(BOOL)on action:(SEL)action {
    UILabel *label=[UILabel new];
    label.text=title;
    label.isAccessibilityElement=NO;
    UISwitch *toggle=[UISwitch new];
    toggle.accessibilityLabel=title;
    toggle.on=on;
    if (action) [toggle addTarget:self action:action forControlEvents:UIControlEventValueChanged];
    UIStackView *row=[[UIStackView alloc] initWithArrangedSubviews:@[label,toggle]];
    row.alignment=UIStackViewAlignmentCenter;
    row.layoutMarginsRelativeArrangement=YES;
    row.layoutMargins=UIEdgeInsetsMake(0,8,0,6);
    [row.heightAnchor constraintEqualToConstant:48].active=YES;
    [_panel.rows addArrangedSubview:row];
    return toggle;
}
- (void)reload {
    G3QuickPanel *panel=_panel;
    if (!panel) return;
    UIStackView *rows=panel.rows;
    for (UIView *item in rows.arrangedSubviews) [item removeFromSuperview];
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    NSArray *modes=@[@"关闭",@"FPS",@"性能"];
    G3OverlayMode mode=g3OverlayMode(prefs);
    switch (panel.page) {
        case G3QuickRoot: {
            if (_pad.controllerConnected)
                [self addRow:@"操控方式" icon:@"gamecontroller" value:_pad.usingController ? @"手柄" : @"虚拟手柄"
                        page:G3QuickControls action:NULL];
            else
                [self addRow:@"虚拟手柄" icon:@"gamecontroller" value:_pad.controlsHidden ? @"关闭" : @"开启"
                        page:G3QuickRoot action:@selector(togglePad)];
            [self addRow:@"操控设置" icon:@"slider.horizontal.3" value:nil page:G3QuickRoot action:@selector(controlSettings)];
            [self addRow:@"性能浮窗" icon:@"chart.bar" value:modes[mode] page:G3QuickOverlay action:NULL];
            if (_graphics) [self addRow:@"分辨率" icon:@"arrow.up.left.and.arrow.down.right"
                                 value:_resolution page:G3QuickResolution action:NULL];
            if (_rates) {
                NSString *rate=@"自动";
                for (UIAction *item in _rates.children)
                    if (item.state==UIMenuElementStateOn) rate=item.title;
                if (_frameGeneration.on) rate=[rate stringByAppendingString:@" + 补帧"];
                [self addRow:@"帧率" icon:@"speedometer" value:rate page:G3QuickRate action:NULL];
            }
#if G3_PLAY_ASPECT
            if (_applyColor) [self addRow:@"明暗" icon:@"circle.lefthalf.filled" value:nil
                                    page:G3QuickEffects action:NULL];
            int count=__builtin_popcount(atomic_load(&g3PlayCheats));
            [self addRow:@"金手指" icon:@"wand.and.stars"
                   value:count ? [NSString stringWithFormat:@"已开 %d 项",count] : @"关闭"
                    page:G3QuickCheats action:NULL];
            [self addRow:@"纹理溯源" icon:@"square.stack.3d.up" value:g3TraceLabel(g3TraceState())
                    page:G3QuickTrace action:NULL];
#endif
            g3QuickDivider(rows);
            [self addRow:@"编辑当前按键布局" icon:@"hand.draw" value:nil page:G3QuickRoot action:@selector(editLayout)];
            [self addRow:@"完整设置" icon:@"gearshape" value:nil page:G3QuickRoot action:@selector(allSettings)];
            [self addRow:@"隐藏悬浮按钮" icon:@"eye.slash" value:nil page:G3QuickRoot action:@selector(hideGear)];
            break;
        }
        case G3QuickOverlay:
            [self addTitle:@"性能浮窗"];
            [self addSwitch:@"Metal 性能信息" on:[prefs boolForKey:G3MetalHUDKey] action:@selector(metalHUD:)];
            g3QuickDivider(rows);
            for (NSInteger i=0;i<modes.count;i++) {
                UIButton *item=g3QuickOption(modes[i],mode==i);
                item.tag=i;
                [item addTarget:self action:@selector(overlay:) forControlEvents:UIControlEventTouchUpInside];
                [rows addArrangedSubview:item];
            }
            break;
        case G3QuickResolution:
            [self addTitle:@"分辨率"];
            for (UIMenuElement *element in _graphics.children) {
                if ([element isKindOfClass:UIMenu.class]) {
                    UIButton *choice=g3QuickRow(element.title,nil,nil,YES);
                    choice.preferredMenuElementOrder=UIContextMenuConfigurationElementOrderFixed;
                    choice.menu=(UIMenu *)element;
                    choice.showsMenuAsPrimaryAction=YES;
                    [rows addArrangedSubview:choice];
                } else {
                    UIAction *action=(UIAction *)element;
                    UISwitch *toggle=[self addSwitch:action.title on:action.state==UIMenuElementStateOn action:NULL];
                    [toggle addAction:action forControlEvents:UIControlEventValueChanged];
                    toggle.enabled=!(action.attributes&UIMenuElementAttributesDisabled);
                    toggle.accessibilityHint=action.subtitle;
                }
            }
            break;
        case G3QuickRate: {
            [self addTitle:@"帧率"];
            UISwitch *generation=[self addSwitch:@"补帧" on:_frameGeneration.on action:@selector(changeGeneration:)];
            generation.enabled=_frameGeneration.enabled;
            generation.accessibilityHint=@"选择 60 FPS 或以下的固定帧率即可开启";
            g3QuickDivider(rows);
            for (UIAction *action in _rates.children) {
                UIButton *choice=g3QuickOption(action.title,action.state==UIMenuElementStateOn);
                [choice addAction:action forControlEvents:UIControlEventTouchUpInside];
                [rows addArrangedSubview:choice];
            }
            break;
        }
#if G3_PLAY_ASPECT
        case G3QuickEffects: {
            [self addTitle:@"明暗"];
            G3DisplaySettings display=g3MobileDisplay(prefs);
            __weak G3QuickMenu *owner=self;
            for (unsigned i=0;i<G3ColorCount;++i) {
                unsigned value=display.value[i];
                UIButton *row=g3QuickRow(g3ColorNames[i],nil,g3ColorLabel(i,value),YES);
                row.preferredMenuElementOrder=UIContextMenuConfigurationElementOrderFixed;
                row.menu=g3MobileColorMenu(i,value,^{
                    G3QuickMenu *menu=owner;
                    if (menu.applyColor) menu.applyColor(g3MobileDisplay(prefs));
                    [menu reload];
                });
                row.showsMenuAsPrimaryAction=YES;
                [rows addArrangedSubview:row];
            }
            break;
        }
        case G3QuickTrace: {
            [self addTitle:@"纹理溯源"];
            G3TraceState state=g3TraceState();
            UILabel *notice=[UILabel new];
            notice.font=[UIFont preferredFontForTextStyle:UIFontTextStyleFootnote];
            notice.textColor=UIColor.secondaryLabelColor;
            notice.numberOfLines=0;
            notice.text=[NSString stringWithFormat:@"%@\n%@\n文件 → 我的 iPhone → 战神 III → TextureTrace.json",
                         g3TraceLabel(state),g3TraceHelp];
            [rows addArrangedSubview:notice];
            if (state!=G3TraceRequested && state!=G3TraceCapturing)
                [self addRow:@"抓取下一帧" icon:@"camera" value:@"保存 JSON" page:G3QuickRoot action:@selector(captureTextures)];
            if (state==G3TraceRecording) {
                [self addRow:@"停止记录" icon:@"stop" value:nil page:G3QuickRoot action:@selector(stopTrace)];
            } else if (state!=G3TraceRequested && state!=G3TraceCapturing) {
                [self addRow:@"开始记录" icon:@"record.circle" value:@"120 秒" page:G3QuickRoot action:@selector(startTrace)];
            }
            if ([NSFileManager.defaultManager fileExistsAtPath:g3TraceReportURL().path])
                [self addRow:@"分享上次报告" icon:@"square.and.arrow.up" value:nil page:G3QuickRoot action:@selector(shareTrace:)];
            break;
        }
        case G3QuickCheats: {
            [self addTitle:@"金手指"];
            UILabel *notice=[UILabel new];
            notice.font=[UIFont preferredFontForTextStyle:UIFontTextStyleFootnote];
            notice.textColor=UIColor.secondaryLabelColor;
            notice.text=g3CheatNotice;
            notice.numberOfLines=0;
            [rows addArrangedSubview:notice];
            for (unsigned i=0;i<G3CheatCount;++i) {
                UISwitch *toggle=[self addSwitch:g3CheatNames[i] on:g3CheatEnabled(i) action:@selector(changeCheat:)];
                toggle.tag=i;
            }
            g3QuickDivider(rows);
            [self addRow:@"全部关闭" icon:@"power" value:nil page:G3QuickRoot action:@selector(disableCheats)];
            break;
        }
#endif
        case G3QuickControls:
            [self addTitle:@"操控方式"];
            for (NSInteger i=0;i<2;i++) {
                UIButton *item=g3QuickOption(i ? @"虚拟手柄" : @"手柄",_pad.usingController==(i==0));
                item.tag=i;
                [item addTarget:self action:@selector(controlMode:) forControlEvents:UIControlEventTouchUpInside];
                [rows addArrangedSubview:item];
            }
            break;
    }
    CGFloat width=MIN(324,MAX(240,_owner.view.safeAreaLayoutGuide.layoutFrame.size.width-24));
    CGFloat height=[rows systemLayoutSizeFittingSize:CGSizeMake(width-20,0)
        withHorizontalFittingPriority:UILayoutPriorityRequired verticalFittingPriority:UILayoutPriorityFittingSizeLevel].height;
    panel.preferredContentSize=CGSizeMake(width,MIN(height+16,MAX(160,_owner.view.safeAreaLayoutGuide.layoutFrame.size.height-24)));
}
#if G3_PLAY_ASPECT
- (void)startTrace {
    if (g3TraceStart()) [_panel dismissViewControllerAnimated:YES completion:nil];
    else [self reload];
}
- (void)stopTrace {
    g3TraceStop();
    [self reload];
}
- (void)captureTextures {
    if (g3TraceCaptureNow()) [_panel dismissViewControllerAnimated:YES completion:nil];
    else [self reload];
}
- (void)shareTrace:(UIButton *)sender {
    UIActivityViewController *share=[[UIActivityViewController alloc] initWithActivityItems:@[g3TraceReportURL()]
        applicationActivities:nil];
    share.popoverPresentationController.sourceView=sender;
    share.popoverPresentationController.sourceRect=sender.bounds;
    [_panel presentViewController:share animated:YES completion:nil];
}
- (void)changeCheat:(UISwitch *)sender {
    g3SetCheat((G3Cheat)sender.tag,sender.on);
}
- (void)disableCheats {
    g3DisableCheats();
    [self reload];
}
#endif
- (void)changeGeneration:(UISwitch *)sender {
    _frameGeneration.on=sender.on;
    [_frameGeneration sendActionsForControlEvents:UIControlEventValueChanged];
}
- (void)togglePad {
    _pad.controlsHidden=!_pad.controlsHidden;
    [_panel dismissViewControllerAnimated:YES completion:nil];
}
- (void)controlMode:(UIButton *)sender {
    [_pad useController:sender.tag==0];
    [_panel dismissViewControllerAnimated:YES completion:nil];
}
- (void)overlay:(UIButton *)sender {
    g3SelectOverlay(NSUserDefaults.standardUserDefaults,sender.tag);
    [self refreshHUD];
}
- (void)metalHUD:(UISwitch *)sender {
    [NSUserDefaults.standardUserDefaults setBool:sender.on forKey:G3MetalHUDKey];
    [self refreshHUD];
}
- (void)refreshHUD { self.updateHUD(); }
- (void)allSettings {
    [_panel dismissViewControllerAnimated:YES completion:self.openSettings];
}
- (void)controlSettings {
    [_panel dismissViewControllerAnimated:YES completion:self.openControlSettings];
}
- (void)hideGear {
    [_panel dismissViewControllerAnimated:YES completion:^{
        [NSUserDefaults.standardUserDefaults setBool:YES forKey:@"G3QuickHidden"];
        [self place];
        UIAlertController *hint=[UIAlertController alertControllerWithTitle:@"已隐藏悬浮按钮"
            message:@"三指双击屏幕可重新显示。" preferredStyle:UIAlertControllerStyleAlert];
        [hint addAction:[UIAlertAction actionWithTitle:@"好" style:UIAlertActionStyleDefault handler:nil]];
        [self->_owner presentViewController:hint animated:YES completion:nil];
    }];
}
- (void)editLayout {
    [_panel dismissViewControllerAnimated:YES completion:^{
        __weak G3QuickMenu *owner=self;
        [self->_pad editLayoutWithCompletion:^{ [owner place]; [owner refreshHUD]; }];
        [self refreshHUD];
        [self place];
    }];
}
@end
