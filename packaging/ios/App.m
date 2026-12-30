// SPDX-License-Identifier: GPL-2.0-or-later
#import <UIKit/UIKit.h>
#include <string.h>
#import "LaunchOrientation.h"
#import "PreparationOverlay.h"
#include "PreparationAttempt.h"
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>
#import "Bootstrap.h"
#include "PrePlayGraphics.h"
#include "SceneSize.h"
#import "Volumes.h"
#import "Screen.h"
#import "MetalArchive.h"
#import "PresentRingError.h"
#include "FirstBattleReplay.h"
#ifdef G3_IOS_FIRST_BATTLE
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#endif
#import "MobileLifecycle.h"
#import "MobileLog.h"
#import "CrashDiagnostic.h"
#import <MetricKit/MetricKit.h>
#include "MobileAudioSession.inc"
#include "MobileGameAlert.h"
#include "RenderDiagnostic.h"
#import "MobileEnv.h"
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
#import "PlaySaves.h"
#import "MobilePerformanceSettings.h"
#import "MobileOutputSettings.h"
#import <MetalFX/MetalFX.h>
#import "Launcher.h"
#import "QuickMenu.h"
#define G3_AUDIO_GAP_RUNTIME 1
#include "AudioGapDiag.h"
static G3EnvSource g3LaunchStatsSource;
#endif
#include "MobilePlayDefaults.h"
#import "ErrorPanel.h"
#include "NxTiming.h"
#ifdef GOW3_IOS_PLAY
#include "PadRumble.h"
#import "TouchPad.h"
#import "FPSHUD.h"
#import "OverlaySettings.h"
#import <GameController/GameController.h>

#import "SaveDialog.h"
static __weak UIViewController *dialogOwner;
extern void g3_dialog_finish(int choice, const char *text);

static UIViewController *g3DialogPresenter(void) {
    UIViewController *owner=dialogOwner;
#if !defined(G3_IOS_FIRST_BATTLE)
    if ([owner.presentedViewController isKindOfClass:G3QuickPanel.class]) owner=owner.presentedViewController;
#endif
    return owner.viewIfLoaded.window && !owner.presentedViewController && !owner.isBeingDismissed ? owner : nil;
}

void g3_show_save_dialog(uint32_t type,int32_t user,const char dirs[][32],int count,int hasNew) {
    @autoreleasepool {
        NSArray *entries=g3SaveEntries(user,dirs,count,hasNew);
        dispatch_async(dispatch_get_main_queue(), ^{
            UIViewController *owner=g3DialogPresenter();
            if (!owner || !entries.count) { g3_dialog_finish(-2,NULL); return; }
            G3SaveDialog *dialog=[[G3SaveDialog alloc] initWithType:type entries:entries
                completion:^(int choice) { g3_dialog_finish(choice,NULL); }];
            [owner presentViewController:dialog animated:!UIAccessibilityIsReduceMotionEnabled() completion:nil];
        });
    }
}

void g3_show_dialog(const char *title, const char *text, const char *const *items,
                    unsigned count, int focus) {
    (void)items; (void)count; (void)focus; // iOS uses this shared host hook for text input only.
    NSString *heading = @(title);
    NSString *initial = text ? @(text) : nil;
    dispatch_async(dispatch_get_main_queue(), ^{
        UIViewController *owner=g3DialogPresenter();
        if (!owner) { g3_dialog_finish(-2,NULL); return; }
        UIAlertController *alert = [UIAlertController alertControllerWithTitle:heading message:nil
                                                               preferredStyle:UIAlertControllerStyleAlert];
        if (initial) {
            [alert addTextFieldWithConfigurationHandler:^(UITextField *field) { field.text=initial; }];
            UITextField *field = alert.textFields.firstObject;
            [alert addAction:[UIAlertAction actionWithTitle:@"确定" style:UIAlertActionStyleDefault
                handler:^(UIAlertAction *a) { g3_dialog_finish(0,field.text.UTF8String); }]];
        }
        [alert addAction:[UIAlertAction actionWithTitle:@"取消" style:UIAlertActionStyleCancel
            handler:^(UIAlertAction *a) { g3_dialog_finish(-2,NULL); }]];
        [owner presentViewController:alert animated:YES completion:nil];
    });
}
#endif

#define now_ns g3NxNow
#define LOG(...) g3_mobile_log("[dm] " __VA_ARGS__)
static uint64_t g_t0_ns;
#include "third_party/nxnative/dm/ios/power_watch.inc"
#undef LOG
#undef now_ns

static UIColor *gold(void) {
    return [UIColor colorWithRed:0.94 green:0.75 blue:0.46 alpha:1];
}

static UILabel *label(NSString *text, CGFloat size, UIFontWeight weight, UIColor *color) {
    UILabel *view = [UILabel new];
    view.text = text;
    view.numberOfLines = 0;
    view.textColor = color;
    view.font = [UIFont systemFontOfSize:size weight:weight];
    return view;
}

static NSURL *directory(NSSearchPathDirectory location) {
    return [NSFileManager.defaultManager URLsForDirectory:location inDomains:NSUserDomainMask].firstObject;
}

static void logStage(NSString *stage, NSString *detail) {
    NSURL *url = [directory(NSCachesDirectory) URLByAppendingPathComponent:@"bootstrap.json"];
    NSData *data = [NSJSONSerialization dataWithJSONObject:@{@"stage":stage, @"detail":detail}
                                                   options:0 error:nil];
    [data writeToURL:url atomically:YES];
    NSLog(@"GOW3 %@ %@", stage, detail);
    g3_mobile_log("stage=%s",stage.UTF8String);
}

#ifdef GOW3_IOS_PLAY
static NSString *shortShaderFingerprint(NSString *value) {
    if(![value isKindOfClass:NSString.class] || value.length!=64) return @"未知";
    return [value substringToIndex:6];
}
static NSComparisonResult stableURLOrder(NSURL *a,NSURL *b) {
    NSComparisonResult order=[a.lastPathComponent compare:b.lastPathComponent options:NSLiteralSearch];
    return order==NSOrderedSame ? [a.path compare:b.path options:NSLiteralSearch] : order;
}
#endif

@interface G3Controller : UIViewController <UIDocumentPickerDelegate>
- (void)setSceneActive:(BOOL)active;
- (void)flushPipelineArchive;
- (void)resetTouchControls;
@end

@implementation G3Controller {
    G3IssuePresenter *_issues;
    G3PreparationOverlay *_preparation;
    G3PreparationAttempt _preparationAttempt; // main thread only
    G3Screen *_screen;
    MTKView *_art;
    UIStackView *_stack;
    UILabel *_status, *_info, *_rom, *_shaders, *_cpu;
    UIButton *_choose, *_switchView;
    NSMutableDictionary<NSString *, NSURL *> *_files;
    NSDictionary *_pins;
    NSString *_romName;
    BOOL _busy, _manualView, _receivedImage;
#ifdef GOW3_IOS_PLAY
    G3TouchPad *_pad;
    G3FPSHUD *_fpsHUD;
    UIButton *_editions;
#if !defined(G3_IOS_FIRST_BATTLE)
    G3Launcher *_launcher;
    UIButton *_playButton;
    G3QuickMenu *_quickMenu;
    BOOL _playRequested;
    unsigned _playOutputHeight;
    CGSize _launchPixels;
#endif
    NSURL *_selectedGraphicsURL, *_readyGraphicsURL;
    NSDictionary<NSString *,NSURL *> *_discoveredGames;
    NSMutableSet<NSURL *> *_scopedFiles;
    BOOL _foundUnmatchedGraphics, _pickedUnmatchedGraphics;
    NSString *_explicitGraphicsProblem;
#endif
}

- (void)viewDidLoad {
    [super viewDidLoad];
    _issues=[G3IssuePresenter new]; _issues.owner=self;
    static dispatch_once_t powerWatch;
    dispatch_once(&powerWatch,^{ front_ios_power_watch(); });
    self.overrideUserInterfaceStyle = UIUserInterfaceStyleDark;
    self.view.backgroundColor = [UIColor colorWithWhite:0.045 alpha:1];
    _files = [NSMutableDictionary dictionary];
    _pins = [NSDictionary dictionaryWithContentsOfFile:
             [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"Game/Pair.plist"]];
#ifndef GOW3_IOS_PLAY
    _romName = [_pins[@"part"] boolValue] ? @"rom-part.img" : @"romfs.img";
#endif
    _screen = [G3Screen new];
    _art = [[MTKView alloc] initWithFrame:CGRectZero device:_screen.device];
    _art.enableSetNeedsDisplay = YES;
    _art.paused = YES;
    _art.hidden = YES;
    _art.userInteractionEnabled = NO;
    _art.accessibilityLabel = @"从游戏镜像读取的封面";
    _art.isAccessibilityElement = YES;
    _art.layer.cornerRadius = 10;
    _art.clipsToBounds = YES;
    [self.view addSubview:_art];

#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if(![_pins[@"preview"] boolValue]) {
        _launcher=[[G3Launcher alloc] initWithFrame:self.view.bounds];
        [self.view addSubview:_launcher];
        _editions=_launcher.editions;
        _choose=_launcher.choose;
        _playButton=_launcher.play;
        [_choose addTarget:self action:@selector(pick) forControlEvents:UIControlEventTouchUpInside];
        [_playButton addTarget:self action:@selector(startPlay) forControlEvents:UIControlEventTouchUpInside];
        NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
        __weak G3Controller *owner=self;
#if G3_PLAY_ASPECT
        [defaults removeObjectForKey:@"G3CustomSceneSize"];
        [_launcher.adaptive addAction:[UIAction actionWithHandler:^(UIAction *action) {
            [owner selectAdaptiveScene:((UISwitch *)action.sender).on];
        }] forControlEvents:UIControlEventValueChanged];
#else
        _launcher.metalFX.hidden=YES;
#endif
        [_launcher.frameGen addAction:[UIAction actionWithHandler:^(UIAction *action) {
            [owner selectSourceFPS:[owner mobileFPSCap] frameGeneration:((UISwitch *)action.sender).on];
        }] forControlEvents:UIControlEventValueChanged];
        [_launcher.frameBuffer addAction:[UIAction actionWithHandler:^(UIAction *action) {
            BOOL enabled=((UISwitch *)action.sender).on;
            [defaults setBool:enabled forKey:@"G3FrameBuffering"];
            [owner refreshGraphicsMenu];
        }] forControlEvents:UIControlEventValueChanged];
        _launcher.resetPage=^(BOOL logs) { [owner resetSettings:logs]; };
        _launcher.editLayout=^{ [owner editLayoutFromSettings]; };
        [_launcher.exportLogs addTarget:self action:@selector(exportLogs:) forControlEvents:UIControlEventTouchUpInside];
        [_launcher.performance addAction:g3PerformanceDiagnosticsAction(defaults,^{ [owner refreshGraphicsMenu]; })
                       forControlEvents:UIControlEventValueChanged];
        [_launcher.audio addAction:g3AudioDiagnosticsAction(defaults,^{ [owner refreshGraphicsMenu]; })
                 forControlEvents:UIControlEventValueChanged];
    } else
#endif
    {
        [self setupInspectionView];
    }
#ifdef GOW3_IOS_PLAY
    dialogOwner = self;
    [NSUserDefaults.standardUserDefaults registerDefaults:@{@"ShowGameFPS":@YES}];
    _pad = [[G3TouchPad alloc] initWithFrame:CGRectZero];
    _pad.hidden = YES;
    [self.view addSubview:_pad];
#if !defined(G3_IOS_FIRST_BATTLE)
    if (_launcher) {
        _quickMenu=[[G3QuickMenu alloc] initWithOwner:self pad:_pad];
        __weak G3Controller *owner=self;
        _quickMenu.frameGeneration=_launcher.frameGen;
#if G3_PLAY_ASPECT
        __weak G3Screen *display=_screen;
        _quickMenu.applyColor=^(G3DisplaySettings settings) { display.displaySettings=settings; };
        _launcher.quality.applyColor=_quickMenu.applyColor;
#endif
        _quickMenu.openSettings=^{ [owner showGameSettingsForControls:NO]; };
        _quickMenu.openControlSettings=^{ [owner showGameSettingsForControls:YES]; };
        _quickMenu.updateHUD=^{
            [owner syncFPSHUD];
            [owner refreshGraphicsMenu];
        };
    }
#endif
    __weak G3Screen *screen=_screen;
    _fpsHUD=[[G3FPSHUD alloc] initWithSample:^G3HUDFrame {
        G3Screen *current=screen;
        return current ? current.HUDFrame : (G3HUDFrame){0};
    }];
    [self.view addSubview:_fpsHUD.label];
#if !defined(G3_IOS_FIRST_BATTLE)
    if (_launcher) [self refreshGraphicsMenu];
#endif
    _pad.userInteractionEnabled=NO;
#endif
    [self check];
}

- (void)setupInspectionView {
    UILabel *title = label(@"战神 III", 36, UIFontWeightBold, UIColor.whiteColor);
    _status = label(@"正在检查镜像", 21, UIFontWeightSemibold, UIColor.whiteColor);
    _rom = label(_romName ?: @"游戏镜像", 15, UIFontWeightMedium, UIColor.lightGrayColor);
    _shaders = label(@"shaders.img", 15, UIFontWeightMedium, UIColor.lightGrayColor);
    _cpu = label(@"ARM64 模块", 15, UIFontWeightMedium, UIColor.lightGrayColor);
    _info = label(@"", 14, UIFontWeightRegular, UIColor.lightGrayColor);
    _choose = [UIButton buttonWithType:UIButtonTypeSystem];
    UIButtonConfiguration *button = [UIButtonConfiguration filledButtonConfiguration];
    button.title = @"选择镜像文件";
    button.baseBackgroundColor = [UIColor colorWithRed:0.55 green:0.12 blue:0.08 alpha:1];
    button.baseForegroundColor = UIColor.whiteColor;
    button.contentInsets = NSDirectionalEdgeInsetsMake(13,16,13,16);
    _choose.configuration = button;
    [_choose addTarget:self action:@selector(pick) forControlEvents:UIControlEventTouchUpInside];
    _switchView = [UIButton buttonWithType:UIButtonTypeSystem];
    _switchView.tintColor = gold();
    [_switchView setTitle:@"查看 Metal 4 输出" forState:UIControlStateNormal];
    [_switchView addTarget:self action:@selector(toggleOutput) forControlEvents:UIControlEventTouchUpInside];
    _switchView.hidden = YES;
    UIView *rule = [UIView new];
    rule.backgroundColor = [gold() colorWithAlphaComponent:0.4];
    [rule.heightAnchor constraintEqualToConstant:1].active = YES;
    _stack = [[UIStackView alloc] initWithArrangedSubviews:@[title,rule,_status,
                                                            _rom,_shaders,_cpu,_info,_choose,_switchView]];
    _stack.axis = UILayoutConstraintAxisVertical;
    _stack.spacing = 12;
    [self.view addSubview:_stack];
#ifdef GOW3_IOS_PLAY
    _editions = [UIButton buttonWithType:UIButtonTypeSystem];
    _editions.showsMenuAsPrimaryAction = YES;
    _editions.tintColor = gold();
    [_editions setTitle:@"选用游戏镜像 ▾" forState:UIControlStateNormal];
    _editions.hidden = YES;
    [_stack insertArrangedSubview:_editions atIndex:4];
#endif
}

#ifdef GOW3_IOS_PLAY
#if !defined(G3_IOS_FIRST_BATTLE)
- (void)exportLogs:(UIButton *)sender {
    g3ShareLog(self,sender,g3CurrentLogURL(),directory(NSCachesDirectory));
}
- (unsigned)mobileFPSCap {
    id raw=[NSUserDefaults.standardUserDefaults objectForKey:@"G3PrePlayFPSCap"];
    return [raw isKindOfClass:NSNumber.class] && [raw isEqual:@([raw unsignedIntValue])] ?
        g3PrePlayCap([raw unsignedIntValue]) : G3DefaultFPSCap;
}
- (BOOL)selectSourceFPS:(unsigned)rate frameGeneration:(BOOL)generate {
    generate=generate && g3CanGenerate(rate);
#if G3_PLAY_ASPECT
    if (_screen.showVideo) {
        if (![_screen applySourceFPS:rate frameGeneration:generate]) {
            [self refreshGraphicsMenu];
            UIAlertController *alert=[UIAlertController alertControllerWithTitle:@"无法切换帧率"
                message:@"已保留当前帧率和补帧设置。" preferredStyle:UIAlertControllerStyleAlert];
            [alert addAction:[UIAlertAction actionWithTitle:@"确定" style:UIAlertActionStyleDefault handler:nil]];
            [(self.presentedViewController ?: self) presentViewController:alert animated:YES completion:nil];
            return NO;
        }
        [self requestGamePresentation:YES];
    }
#endif
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    [defaults setInteger:rate forKey:@"G3PrePlayFPSCap"];
    if (generate) [defaults setBool:YES forKey:@"G3FrameGeneration"];
    else [defaults removeObjectForKey:@"G3FrameGeneration"];
    [self refreshGraphicsMenu];
    return YES;
}
- (void)selectOutput:(unsigned)height {
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    [defaults setInteger:height forKey:G3OutputHeightKey];
    if (_screen.showVideo) {
        _playOutputHeight=height;
        g3ApplyOutput(_art,height);
        g3_mobile_log("play-output drawable=%.0fx%.0f",_art.drawableSize.width,_art.drawableSize.height);
    }
    [self refreshGraphicsMenu];
}
#if G3_PLAY_ASPECT
- (G3PictureAspect)pictureAspect {
    return _launcher ? g3MobileAspect(NSUserDefaults.standardUserDefaults) : G3PictureFill;
}
- (CGSize)pictureViewport {
    return g3PictureViewport(self.view.bounds.size,[self pictureAspect]);
}
- (G3UpscaleMode)selectedUpscale {
    NSNumber *saved=[NSUserDefaults.standardUserDefaults objectForKey:G3MetalFXKey];
    G3UpscaleMode mode=saved ? saved.unsignedIntValue : G3UpscaleDefault;
    return g3SupportsUpscale(_screen.device,mode) ? mode : G3UpscaleOff;
}
- (void)selectMetalFX:(G3UpscaleMode)mode {
    [NSUserDefaults.standardUserDefaults setInteger:mode forKey:G3MetalFXKey];
    g3_mobile_log("play-metalfx from=%u to=%u",_screen.upscaleMode,mode);
    _screen.upscaleMode=mode;
    [self refreshGraphicsMenu];
    if (_screen.showVideo) [self requestGamePresentation:YES];
}

- (BOOL)adaptiveSceneSelected {
    return [NSUserDefaults.standardUserDefaults boolForKey:@"G3AdaptiveScene"];
}

- (G3PlayExtent)sceneForAspect:(G3PictureAspect)aspect {
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    return g3MobileSceneSize(self.view,aspect,g3MobileScenePreset(defaults));
}

- (G3PlayExtent)sceneChoice {
    return [self sceneForAspect:[self pictureAspect]];
}

- (BOOL)applyViewport:(CGSize)view scene:(G3PlayExtent)size adaptive:(BOOL)adaptive {
    if ([_screen requestViewport:view scene:size adaptive:adaptive]) return YES;
    UIAlertController *alert=[UIAlertController alertControllerWithTitle:@"无法应用这个尺寸"
        message:@"请选择较低的渲染分辨率以减少显存占用。" preferredStyle:UIAlertControllerStyleAlert];
    [alert addAction:[UIAlertAction actionWithTitle:@"确定" style:UIAlertActionStyleDefault handler:nil]];
    [(self.presentedViewController ?: self) presentViewController:alert animated:YES completion:nil];
    return NO;
}

- (void)selectAspect:(G3PictureAspect)aspect {
    CGSize view=g3PictureViewport(self.view.bounds.size,aspect);
    if (_screen.showVideo && ![self applyViewport:view scene:[self sceneForAspect:aspect]
                                           adaptive:[self adaptiveSceneSelected]]) return;
    [NSUserDefaults.standardUserDefaults setInteger:aspect forKey:G3PictureAspectKey];
    if (_screen.showVideo) [self.view setNeedsLayout];
    [self refreshGraphicsMenu];
}

- (void)selectAdaptiveScene:(BOOL)adaptive {
    if ([self applyViewport:[self pictureViewport] scene:[self sceneChoice] adaptive:adaptive])
        [NSUserDefaults.standardUserDefaults setBool:adaptive forKey:@"G3AdaptiveScene"];
    [self refreshGraphicsMenu];
}

- (void)selectScene:(NSInteger)preset {
    G3PlayExtent size=g3MobileSceneSize(self.view,[self pictureAspect],preset);
    if (![self applyViewport:[self pictureViewport] scene:size adaptive:[self adaptiveSceneSelected]]) return;
    [NSUserDefaults.standardUserDefaults setInteger:preset forKey:@"G3ScenePreset"];
    [self refreshGraphicsMenu];
}

- (UIMenu *)sceneMenu {
    NSInteger selected=g3MobileScenePreset(NSUserDefaults.standardUserDefaults);
    NSMutableArray *items=[NSMutableArray array];
    __weak G3Controller *owner=self;
    for (NSNumber *value in g3ScenePresets()) {
        NSInteger preset=value.integerValue;
        G3PlayExtent size=g3MobileSceneSize(self.view,[self pictureAspect],preset);
        NSString *label=[NSString stringWithFormat:@"%@  ·  %u × %u",g3SceneLabel(preset),size.width,size.height];
        UIAction *action=[UIAction actionWithTitle:label image:nil identifier:nil handler:^(UIAction *action) {
            [owner selectScene:preset];
        }];
        if (selected==preset) action.state=UIMenuElementStateOn;
        [items addObject:action];
    }
    NSString *title=[@"渲染分辨率  ·  " stringByAppendingString:g3SceneLabel(selected)];
    return [UIMenu menuWithTitle:title children:items];
}
#endif
- (void)showGameSettingsForControls:(BOOL)controls {
    if (!_screen.showVideo || _launcher.returnToGame) return;
    [_pad reset];
    _pad.hidden=YES;
    [_quickMenu place];
    [self syncFPSHUD];
    [self refreshGraphicsMenu];
    _launcher.frame=self.view.bounds;
    __weak G3Controller *owner=self;
    _launcher.returnToGame=^{ [owner resumeFromSettings]; };
    if (controls) [_launcher openControlSettings];
    else [_launcher openSettings];
    _launcher.hidden=NO;
}
- (void)resumeFromSettings {
    _launcher.hidden=_screen.showVideo;
    _pad.hidden=!_screen.showVideo;
    [_quickMenu place];
    [self syncFPSHUD];
    UIAccessibilityPostNotification(UIAccessibilityScreenChangedNotification,_quickMenu);
}
- (void)editLayoutFromSettings {
    if (_pad.editingLayout) return;
    [_pad reset];
    BOOL wasInteractive=_pad.userInteractionEnabled;
    _launcher.hidden=YES;
    _pad.hidden=NO;
    _pad.userInteractionEnabled=YES;
    _pad.frame=self.view.safeAreaLayoutGuide.layoutFrame;
    [_pad setNeedsLayout];
    [_pad layoutIfNeeded];
    __weak G3Controller *owner=self;
    [_pad editLayoutWithCompletion:^{
        G3Controller *controller=owner;
        if (!controller) return;
        controller->_pad.hidden=YES;
        controller->_pad.userInteractionEnabled=wasInteractive;
        controller->_launcher.frame=controller.view.bounds;
        controller->_launcher.hidden=NO;
        [controller->_launcher openControlSettings];
        [controller->_quickMenu place];
        [controller syncFPSHUD];
    }];
    NSAssert(_pad.editingLayout,@"The layout editor must open from control settings");
    [_quickMenu place];
    [self syncFPSHUD];
}
- (void)resetSettings:(BOOL)logs {
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    if (!logs) {
#if G3_PLAY_ASPECT
        if (_screen.showVideo) {
            CGSize viewport=g3PictureViewport(self.view.bounds.size,G3PictureFill);
            G3PlayExtent scene=g3MobileSceneSize(self.view,G3PictureFill,G3SceneDefault);
            if (![self applyViewport:viewport scene:scene adaptive:NO]) return;
        }
#endif
        if (![self selectSourceFPS:G3DefaultFPSCap frameGeneration:NO]) return;
    }
    NSArray *keys=logs ? @[G3PerformanceDiagnosticsKey,G3AudioDiagnosticsKey] :
        @[G3OutputHeightKey,G3PictureAspectKey,G3MetalFXKey,
          @"G3ScenePreset",@"G3AdaptiveScene",@"ShowGameFPS",@"G3FrameBuffering"];
    for (NSString *key in keys) [defaults removeObjectForKey:key];
    if (!logs) {
        [defaults removeObjectForKey:G3FPSOnlyKey];
        [defaults removeObjectForKey:G3MetalHUDKey];
#if G3_PLAY_ASPECT
        if (_screen.showVideo) {
            [self.view setNeedsLayout];
            [self selectOutput:G3OutputDefaultHeight];
            [self selectMetalFX:[self selectedUpscale]];
        }
#endif
    }
    [self refreshGraphicsMenu];
}

- (void)refreshGraphicsMenu {
    unsigned cap=[self mobileFPSCap];
    NSUserDefaults *defaults=NSUserDefaults.standardUserDefaults;
    G3OverlayMode overlay=g3OverlayMode(defaults);
    NSArray<NSString *> *overlayNames=@[@"关闭",@"FPS",@"性能"];
    NSMutableArray<UIAction *> *overlays=[NSMutableArray array];
    __weak G3Controller *overlayOwner=self;
    for (G3OverlayMode mode=G3OverlayOff;mode<=G3OverlayPerformance;mode++) {
        UIAction *action=[UIAction actionWithTitle:overlayNames[mode] image:nil identifier:nil handler:^(UIAction *action) {
            g3SelectOverlay(defaults,mode);
            [overlayOwner syncFPSHUD];
            [overlayOwner refreshGraphicsMenu];
        }];
        action.state=mode==overlay ? UIMenuElementStateOn : UIMenuElementStateOff;
        [overlays addObject:action];
    }
    [_launcher.overlay show:overlayNames[overlay] menu:[UIMenu menuWithTitle:@"性能浮窗" children:overlays]];
    _launcher.performance.on=g3PerformanceDiagnosticsOn(defaults);
    _launcher.audio.on=g3AudioDiagnosticsOn(defaults);
    __weak G3Controller *weakSelf=self;
    _launcher.frameGen.enabled=g3CanGenerate(cap);
    _launcher.frameGen.on=_launcher.frameGen.enabled && [defaults boolForKey:@"G3FrameGeneration"];
    NSNumber *buffering=[defaults objectForKey:@"G3FrameBuffering"];
    _launcher.frameBuffer.enabled=!_launcher.frameGen.on;
    _launcher.frameBuffer.on=!buffering || buffering.boolValue;
    if (_screen.frameBuffering!=_launcher.frameBuffer.on) {
        _screen.frameBuffering=_launcher.frameBuffer.on;
        if (_screen.showVideo && !_screen.frameGeneration) {
            [_screen stopMobileCappedPresentation];
            [self requestGamePresentation:YES];
        }
    }
    NSMutableArray *rates=[NSMutableArray array];
    for (unsigned i=0;i<=sizeof g3SourceRates/sizeof *g3SourceRates;i++) {
        unsigned rate=i ? g3SourceRates[i-1] : 0;
        NSString *title=rate ? [NSString stringWithFormat:@"%u FPS",rate] : @"自动（游戏默认）";
        UIAction *item=[UIAction actionWithTitle:title image:nil identifier:nil handler:^(__kindof UIAction *action) {
            [weakSelf selectSourceFPS:rate frameGeneration:[defaults boolForKey:@"G3FrameGeneration"]];
        }];
        item.state=rate==cap ? UIMenuElementStateOn : UIMenuElementStateOff;
        [rates addObject:item];
    }
    unsigned output=g3MobileOutput(defaults);
    UIMenu *outputs=g3MobileOutputMenu(output,^(unsigned height) {
        [weakSelf selectOutput:height];
    });
    [_launcher.rate show:cap ? [NSString stringWithFormat:@"%u FPS",cap] : @"自动"
                   menu:[UIMenu menuWithTitle:@"帧率" children:rates]];
    [_launcher.output show:g3OutputLabel(output) menu:outputs];
    NSString *resolution=@"720p";
#if G3_PLAY_ASPECT
    G3PictureAspect aspect=[self pictureAspect];
    UIMenu *aspects=g3MobileAspectMenu(aspect,^(G3PictureAspect choice) {
        [weakSelf selectAspect:choice];
    });
    [_launcher.aspect show:g3AspectLabel(aspect) menu:aspects];
    UIMenu *scene=[self sceneMenu];
    _launcher.adaptive.on=[self adaptiveSceneSelected];
    UIAction *dynamic=[UIAction actionWithTitle:@"动态分辨率" image:nil identifier:nil handler:^(UIAction *action) {
        [weakSelf selectAdaptiveScene:((UISwitch *)action.sender).on];
    }];
    dynamic.state=_launcher.adaptive.on ? UIMenuElementStateOn : UIMenuElementStateOff;
    dynamic.subtitle=_launcher.adaptive.accessibilityHint;
    G3UpscaleMode selected=[self selectedUpscale];
    NSMutableArray *modes=[NSMutableArray array];
    for (G3UpscaleMode mode=G3UpscaleOff;mode<=G3UpscaleHybrid;mode++) {
        UIAction *item=[UIAction actionWithTitle:g3UpscaleLabel(mode) image:nil identifier:nil handler:^(UIAction *action) {
            [weakSelf selectMetalFX:mode];
        }];
        item.state=mode==selected ? UIMenuElementStateOn : UIMenuElementStateOff;
        if (mode==G3UpscaleHybrid) item.subtitle=@"放大超过 2 倍时，先时域再空间";
        if (!g3SupportsUpscale(_screen.device,mode)) {
            item.attributes=UIMenuElementAttributesDisabled;
            item.subtitle=@"此设备不支持";
        }
        [modes addObject:item];
    }
    UIMenu *fx=[UIMenu menuWithTitle:[@"MetalFX 超分  ·  " stringByAppendingString:g3UpscaleLabel(selected)] children:modes];
    [_launcher.metalFX show:g3UpscaleLabel(selected) menu:fx];
    _quickMenu.graphics=[UIMenu menuWithTitle:@"分辨率" children:@[aspects,scene,dynamic,outputs,fx]];
    resolution=g3SceneLabel(g3MobileScenePreset(defaults));
    [_launcher.scene show:resolution menu:scene];
    if (_launcher.adaptive.on) resolution=[@"动态 ≤ " stringByAppendingString:resolution];
#else
    _launcher.sceneSettingsAvailable=NO;
#endif
    _quickMenu.resolution=[NSString stringWithFormat:@"%@ → %@",resolution,g3OutputLabel(output)];
    _quickMenu.rates=_launcher.rate.menu;
    [_quickMenu reload];
    [_launcher summary:resolution outputHeight:output cap:cap];
}
- (void)startPlay {
    if(_busy) return;
    _playRequested=YES;
    [self finishDiscovery];
}
#endif
- (void)syncFPSHUD {
    NSUserDefaults *prefs=NSUserDefaults.standardUserDefaults;
    BOOL active=_screen.showVideo && !_pad.hidden && !_pad.editingLayout && g3_mobile_state().active;
    G3OverlayMode mode=g3OverlayMode(prefs);
    BOOL visible=active && mode!=G3OverlayOff;
    CAMetalLayer *layer=(CAMetalLayer *)_art.layer;
    BOOL metal=active && [prefs boolForKey:G3MetalHUDKey];
    layer.developerHUDProperties=@{@"mode":metal ? @"default" : @"disabled",@"logging":@"disabled"};
    [_screen setFPSHUDVisible:visible performance:visible && mode==G3OverlayPerformance
                    refreshHz:(unsigned)self.view.window.windowScene.screen.maximumFramesPerSecond];
    if (visible) [_fpsHUD setFPSOnly:mode==G3OverlayFPS];
    [_fpsHUD setVisible:visible];
}
#endif
- (void)requestGamePresentation:(BOOL)retained {
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if (_screen) { [_screen requestMobilePresentation:_art retained:retained]; return; }
#endif
    (void)retained;
    [_art setNeedsDisplay];
}
- (void)setSceneActive:(BOOL)active {
#ifdef GOW3_IOS_PLAY
    if (!active) g3_pad_stop_vibration();
    [_pad reset];
    _pad.userInteractionEnabled=active;
    [self syncFPSHUD];
#endif
    UIApplication.sharedApplication.idleTimerDisabled=active && (_screen.showVideo || _preparation);
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if (!active) [_screen stopMobileCappedPresentation];
#endif
    if (active) {
        [_issues pump];
        [self requestGamePresentation:YES]; // Resume even if no new frame callback has arrived yet.
        if (!self.presentedViewController) [self check];
    }
}

- (void)resetTouchControls {
#ifdef GOW3_IOS_PLAY
    [_pad reset];
#endif
}

- (void)flushPipelineArchive { [_screen flushPipelineArchive]; }

- (void)viewDidLayoutSubviews {
    [super viewDidLayoutSubviews];
    CGRect safe = CGRectInset(self.view.safeAreaLayoutGuide.layoutFrame, 24, 10);
#ifdef GOW3_IOS_PLAY
    if (_screen.showVideo) {
        CGRect bounds = self.view.bounds;
        if (CGRectIsEmpty(bounds)) return;
#if G3_PLAY_ASPECT && !defined(G3_IOS_FIRST_BATTLE)
        CGSize view=[self pictureViewport];
        if (_launcher && (!CGSizeEqualToSize(view,_screen.playViewport) ||
                          !g3SameSize([self sceneChoice],_screen.requestedSceneSize))) {
            if (![self applyViewport:view scene:[self sceneChoice] adaptive:[self adaptiveSceneSelected]]) return;
            [self refreshGraphicsMenu];
        }
        CGRect video=g3PictureFrame(bounds,self.view.safeAreaInsets,[self pictureAspect]);
#else
        // In portrait keep the landscape game above the controls.
        CGRect video=bounds;
        if (bounds.size.height>bounds.size.width) {
#if G3_PLAY_ASPECT
            G3PlayExtent display=_screen.playExtent;
#else
            G3Display display=_screen.display;
#endif
            if (!display.width) return;
            video.origin.y=self.view.safeAreaInsets.top;
            video.size.height=bounds.size.width*display.height/display.width;
        }
#endif
        _art.frame=video;
#if !defined(G3_IOS_FIRST_BATTLE)
        if (_launcher.returnToGame) _launcher.frame=bounds;
        g3ApplyOutput(_art,_playOutputHeight);
#endif
        _pad.frame = self.view.safeAreaLayoutGuide.layoutFrame;
        [_fpsHUD layoutInPad:_pad];
#if !defined(G3_IOS_FIRST_BATTLE)
        [_quickMenu place];
#endif
        return;
    }
#endif
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if (_launcher) {
        if (_pad.editingLayout) {
            _pad.frame=self.view.safeAreaLayoutGuide.layoutFrame;
            return;
        }
        if (!CGSizeEqualToSize(_launcher.bounds.size,self.view.bounds.size)) {
            _launcher.frame=self.view.bounds;
            [self refreshGraphicsMenu];
        }
        return;
    }
#endif
    CGFloat w = safe.size.width, h = safe.size.height;
    BOOL landscape = w > h && w > 550;
    CGFloat textWidth = MIN(landscape && !_art.hidden ? w * 0.46 : w, 460);
    _stack.spacing = h < 390 ? 6 : 13;
    CGSize fit = [_stack systemLayoutSizeFittingSize:CGSizeMake(textWidth,0)
                       withHorizontalFittingPriority:UILayoutPriorityRequired
                             verticalFittingPriority:UILayoutPriorityFittingSizeLevel];
    CGFloat banner = !_art.hidden && !landscape ? MIN(textWidth*0.56, MAX(0,h-fit.height-28)) : 0;
    CGFloat x = CGRectGetMidX(safe)-textWidth/2;
    CGFloat y = CGRectGetMidY(safe)-(fit.height+banner)/2;
    if (landscape && !_art.hidden) {
        x = CGRectGetMinX(safe);
        CGFloat width = w-textWidth-24;
        CGFloat height = MIN(h, width*9/16);
        _art.frame = CGRectMake(x+textWidth+24,CGRectGetMidY(safe)-height/2,width,height);
    } else {
        _art.frame = CGRectMake(x,y-10,textWidth,banner);
    }
    _stack.frame = CGRectMake(x,y+banner,textWidth,fit.height);
}

- (void)toggleOutput {
    _manualView = YES;
    [self switchOutput];
}

- (void)switchOutput {
    _screen.showVideo = !_screen.showVideo;
    if (_art.hidden && _screen.showVideo) {
        _art.delegate = _screen;
        _art.hidden = NO;
    }
#ifdef GOW3_IOS_PLAY
    _stack.hidden = _screen.showVideo;
    self.view.backgroundColor=_screen.showVideo ? UIColor.blackColor : [UIColor colorWithWhite:.045 alpha:1];
    _pad.hidden = !_screen.showVideo;
#if !defined(G3_IOS_FIRST_BATTLE)
    [_quickMenu place];
    if (!_screen.showVideo && _launcher.returnToGame) [_launcher goBack];
    _launcher.hidden=_screen.showVideo;
    _art.autoResizeDrawable = !_screen.showVideo || !_playOutputHeight;
#endif
    [self syncFPSHUD];
    _art.layer.cornerRadius = _screen.showVideo ? 0 : 10;
    UIApplication.sharedApplication.idleTimerDisabled = (_screen.showVideo || _preparation) && g3_mobile_state().active;
    [self.view setNeedsLayout];
    [self.view layoutIfNeeded];
#endif
    _art.accessibilityLabel = _screen.showVideo ? @"游戏视频缓冲区" : @"从游戏镜像读取的封面";
    [_switchView setTitle:_screen.showVideo ? @"查看游戏封面" : @"查看 Metal 4 输出" forState:UIControlStateNormal];
    [self requestGamePresentation:YES];
}

- (void)pick {
    UIDocumentPickerViewController *picker = [[UIDocumentPickerViewController alloc]
            initForOpeningContentTypes:@[UTTypeData] asCopy:NO];
    picker.allowsMultipleSelection = YES;
    picker.delegate = self;
    [self presentViewController:picker animated:YES completion:nil];
}

- (void)documentPicker:(UIDocumentPickerViewController *)picker didPickDocumentsAtURLs:(NSArray<NSURL *> *)urls {
#ifdef GOW3_IOS_PLAY
    if(_busy) return;
    NSArray<NSURL *> *picked=[[NSSet setWithArray:urls].allObjects sortedArrayUsingComparator:^NSComparisonResult(NSURL *a,NSURL *b){
        return stableURLOrder(a,b);
    }];
    if(!picked.count) return;
    NSMutableSet<NSURL *> *grants=[NSMutableSet set];
    for(NSURL *url in picked) if([url startAccessingSecurityScopedResource]) [grants addObject:url];
    _busy=YES;
#if !defined(G3_IOS_FIRST_BATTLE)
    _playRequested=NO;
    [_launcher discovery:@"正在识别文件"];
#endif
    _status.text=@"正在识别文件";
    _choose.enabled=NO;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^{
        NSURL *chosenGraphics=nil;
        NSMutableDictionary *games=[NSMutableDictionary dictionary];
        NSString *problem=nil;
        BOOL mismatched=NO;
        for(NSURL *url in picked) {
            G3VolumeKind kind=G3ProbeVolume(url,self->_pins);
            if(kind==G3VolumeGame && [url.pathExtension.lowercaseString isEqual:@"img"] && !games[url.lastPathComponent])
                games[url.lastPathComponent]=url;
            else if(kind==G3VolumeMatchingGraphics || kind==G3VolumeGraphics) {
                if(!chosenGraphics && kind==G3VolumeMatchingGraphics && G3VerifyGraphicsCandidate(url,self->_pins))
                    chosenGraphics=url;
                else if(!chosenGraphics && !mismatched) {
                    mismatched=YES;
                    problem=[NSString stringWithFormat:@"%@　编号 %@（不匹配）",
                         url.lastPathComponent,shortShaderFingerprint(G3ShaderFingerprint(url))];
                }
            } else if(!problem) problem=@"所选文件不是可识别的着色器或游戏镜像";
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            if(!self->_scopedFiles) self->_scopedFiles=[NSMutableSet set];
            NSMutableSet *keep=[NSMutableSet setWithArray:games.allValues];
            if(chosenGraphics) [keep addObject:chosenGraphics];
            for(NSURL *url in grants) {
                if([keep containsObject:url] && ![self->_scopedFiles containsObject:url])
                    [self->_scopedFiles addObject:url];
                else [url stopAccessingSecurityScopedResource];
            }
            if(chosenGraphics) self->_selectedGraphicsURL=chosenGraphics;
            [self->_files addEntriesFromDictionary:games];
            if(games.count) self->_romName=games.count==1 ? games.allKeys.firstObject : nil;
            NSMutableSet *referenced=[NSMutableSet setWithArray:self->_files.allValues];
            if(self->_selectedGraphicsURL) [referenced addObject:self->_selectedGraphicsURL];
            for(NSURL *url in self->_scopedFiles.allObjects) if(![referenced containsObject:url]) {
                [url stopAccessingSecurityScopedResource];
                [self->_scopedFiles removeObject:url];
            }
            self->_busy=NO;
            self->_pickedUnmatchedGraphics=!chosenGraphics && mismatched;
            self->_explicitGraphicsProblem=chosenGraphics ? nil : problem;
            [self check];
        });
    });
#else
    for (NSURL *url in urls) {
        NSString *name = url.lastPathComponent.lowercaseString;
        if (![@[_romName, @"shaders.img"] containsObject:name]) continue;
        [_files[name] stopAccessingSecurityScopedResource];
        [url startAccessingSecurityScopedResource];
        _files[name] = url;
    }
    [self check];
#endif
}

#ifdef GOW3_IOS_PLAY
- (void)updateDiscoveredGames {
    NSArray<NSString *> *found=[_discoveredGames.allKeys sortedArrayUsingSelector:@selector(localizedStandardCompare:)];
    if(!_romName || !_discoveredGames[_romName]) _romName=found.count==1 ? found.firstObject : nil;
    _editions.hidden=found.count<2;
    NSMutableArray *items=[NSMutableArray array];
    __weak G3Controller *weakSelf=self;
    for(NSString *name in found) {
        UIAction *choice=[UIAction actionWithTitle:name image:nil identifier:nil handler:^(UIAction *action) {
            G3Controller *view=weakSelf;
            if(!view || view->_busy) return;
            view->_romName=name; [view updateDiscoveredGames]; [view finishDiscovery];
        }];
        if ([_romName isEqual:name]) choice.state=UIMenuElementStateOn;
        [items addObject:choice];
    }
    _editions.menu=[UIMenu menuWithChildren:items];
}

- (void)discoverVolumes {
    _busy=YES;
    _choose.enabled=NO;
#if !defined(G3_IOS_FIRST_BATTLE)
    [_launcher discovery:@"正在检查镜像"];
#endif
    NSURL *documents=directory(NSDocumentDirectory);
    NSURL *explicit=_selectedGraphicsURL;
    NSDictionary *selected=[_files copy];
    NSDictionary *pins=_pins;
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0), ^{
        NSArray *files=[NSFileManager.defaultManager contentsOfDirectoryAtURL:documents
             includingPropertiesForKeys:@[NSURLIsRegularFileKey,NSURLIsSymbolicLinkKey]
             options:NSDirectoryEnumerationSkipsHiddenFiles error:nil];
        NSArray *sorted=[files sortedArrayUsingComparator:^NSComparisonResult(NSURL *a,NSURL *b){ return stableURLOrder(a,b); }];
        NSMutableDictionary *games=[NSMutableDictionary dictionary];
        for(NSString *name in selected) {
            NSURL *url=selected[name];
            if(G3ProbeVolume(url,pins)==G3VolumeGame) games[name]=url;
        }
        NSURL *graphics=explicit && G3ProbeVolume(explicit,pins)==G3VolumeMatchingGraphics &&
            G3VerifyGraphicsCandidate(explicit,pins) ? explicit : nil;
        BOOL incompatible=explicit && !graphics;
        for(NSURL *url in sorted) {
            if(![url.pathExtension.lowercaseString isEqual:@"img"] || [url.path isEqual:explicit.path]) continue;
            NSNumber *regular=nil,*link=nil;
            if(![url getResourceValue:&regular forKey:NSURLIsRegularFileKey error:nil] || !regular.boolValue ||
               ![url getResourceValue:&link forKey:NSURLIsSymbolicLinkKey error:nil] || link.boolValue) continue;
            G3VolumeKind kind=G3ProbeVolume(url,pins);
            if(kind==G3VolumeGame && !games[url.lastPathComponent]) games[url.lastPathComponent]=url;
            else if(!graphics && kind==G3VolumeMatchingGraphics && G3VerifyGraphicsCandidate(url,pins)) graphics=url;
            else if(kind==G3VolumeGraphics || (kind==G3VolumeMatchingGraphics && !graphics)) incompatible=YES;
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            self->_busy=NO;
            self->_readyGraphicsURL=graphics;
            self->_discoveredGames=games;
            self->_foundUnmatchedGraphics=incompatible;
            [self updateDiscoveredGames];
            [self finishDiscovery];
        });
    });
}
#endif

- (void)dealloc {
#ifdef GOW3_IOS_PLAY
    for(NSURL *url in _scopedFiles) [url stopAccessingSecurityScopedResource];
#else
    for (NSURL *url in _files.allValues) [url stopAccessingSecurityScopedResource];
#endif
}

- (NSURL *)locate:(NSString *)name {
    if (_files[name]) return _files[name];
    NSURL *url = [directory(NSDocumentDirectory) URLByAppendingPathComponent:name];
    if (![NSFileManager.defaultManager isReadableFileAtPath:url.path]) return nil;
    [url setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:nil];
    return url;
}

- (void)check {
    if (_busy) return;
    if (![_screen.device supportsFamily:MTLGPUFamilyMetal4]) {
        [self error:@"需要运行 iOS 26 或更高版本且支持 Metal 4 的设备。" retry:NO];
        return;
    }
#ifdef GOW3_IOS_PLAY
    if (!_screen.device.supportsBCTextureCompression) {
        [self error:@"此版本需要设备支持 BC 纹理压缩。" retry:NO];
        return;
    }
    [self discoverVolumes];
#else
    [self finishDiscovery];
#endif
}

- (void)finishDiscovery {
    if(_busy) return;
    _choose.enabled=YES;
#ifdef GOW3_IOS_PLAY
    NSURL *rom=_romName ? _discoveredGames[_romName] : nil;
    NSURL *shaders=_readyGraphicsURL;
    NSString *expected=shortShaderFingerprint(_pins[@"seed_fingerprint"]);
    BOOL mismatch=!shaders && (_foundUnmatchedGraphics || _pickedUnmatchedGraphics);
    _shaders.text=shaders ? [NSString stringWithFormat:@"%@　已找到 (%@)",shaders.lastPathComponent,expected] :
        [NSString stringWithFormat:@"着色器　%@ %@%@",mismatch ? @"不匹配，需要" : @"需要",
              expected,_explicitGraphicsProblem ? [@"\n" stringByAppendingString:_explicitGraphicsProblem] : @""];
    if(shaders && _explicitGraphicsProblem) {
        _shaders.text=[_shaders.text stringByAppendingFormat:@"\n未采用：%@",_explicitGraphicsProblem];
    }
#else
    NSURL *rom = _romName ? [self locate:_romName] : nil;
    NSURL *shaders = [self locate:@"shaders.img"];
    _shaders.text=shaders ? @"shaders.img　已找到" : @"shaders.img　待选择";
#endif
    _rom.text=[(_romName ?: @"游戏镜像") stringByAppendingString:rom ? @"　已找到" : @"　待选择"];
    _cpu.text = @"ARM64　等待资源";
    _choose.hidden = NO;
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    NSString *issue=_explicitGraphicsProblem;
    if (!issue && !mismatch && (!rom || !shaders)) issue=@"点按下方项目选择游戏镜像和匹配的着色器";
    G3ShaderStatus status=shaders ? G3ShaderReady : mismatch ? G3ShaderMismatch : G3ShaderMissing;
    [_launcher game:_romName shader:status fingerprint:expected issue:issue];
    if (_launcher && !_playRequested) [self refreshGraphicsMenu];
#endif
    if (!rom || !shaders) {
        _status.text = @"载入本地资源";
#ifdef GOW3_IOS_PLAY
        NSString *hint = !_editions.hidden && !rom ? @"请选择一份游戏镜像，并提供匹配的着色器。" :
            @"请选择着色器和游戏 .img，或放进「文件」中的游戏目录。按内容识别，文件名可自定。";
#else
        NSString *hint = @"请选择两份 .img 文件。也可把它们放入「文件」中本应用的文件夹，之后会自动读取。";
#endif
        [self.view setNeedsLayout];
        _info.text=hint;
        logStage(@"waiting",hint);
        return;
    }
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if(_playButton && !_playRequested) return;
    _playRequested=NO;
    [_launcher discovery:@"正在校验镜像"];
    const unsigned cap=_playButton ? [self mobileFPSCap] : 0;
    _playOutputHeight=_playButton ? g3MobileOutput(NSUserDefaults.standardUserDefaults) : 0;
    _screen.mobilePresentationFPSCap=cap;
    _screen.frameGeneration=g3CanGenerate(cap) && _launcher.frameGen.on;
    int metalFX=0;
#if G3_PLAY_ASPECT
    _screen.playViewport=[self pictureViewport];
    CGRect video=g3PictureFrame(self.view.bounds,self.view.safeAreaInsets,[self pictureAspect]);
    _launchPixels=g3OutputPixels(video.size,_playOutputHeight,self.view.traitCollection.displayScale);
    if (_launcher) {
        _screen.playQuality=g3MobileQuality(NSUserDefaults.standardUserDefaults);
        _screen.displaySettings=g3MobileDisplay(NSUserDefaults.standardUserDefaults);
        _screen.upscaleMode=[self selectedUpscale];
    }
    metalFX=(int)_screen.upscaleMode;
    if (![_screen requestViewport:_screen.playViewport scene:[self sceneChoice] adaptive:[self adaptiveSceneSelected]]) {
        [self error:@"请在图形设置中选择较小的内部渲染尺寸。" retry:YES];
        return;
    }
    [self refreshGraphicsMenu];
    G3PlayExtent logical=_screen.playExtent;
    g3_mobile_log("preplay-picture aspect=%s video=%ux%u",g3AspectLabel([self pictureAspect]).UTF8String,
                  logical.width,logical.height);
#endif
    g3_mobile_log("preplay-graphics presentation-cap=%u output-height=%u metalfx=%d framegen=%d buffering=%d",cap,_playOutputHeight,metalFX,_screen.frameGeneration,_screen.frameBuffering);
    const int audioDiagnostics=_playButton ? g3AudioDiagnosticsChoice(NSUserDefaults.standardUserDefaults) : -1;
    const bool audioApplied=g3_mobile_env_apply_audio_choice(audioDiagnostics);
    const bool audioEnabled=g3_mobile_env_flag("GOW3_AUDIO_STATS");
    g3_audio_gap_configure(audioEnabled);
    g3_mobile_log("preplay-audio-diagnostics enabled=%d settingsApplied=%d",audioEnabled,audioApplied);
    const int diagnostics=_playButton ? g3PerformanceDiagnosticsChoice(NSUserDefaults.standardUserDefaults) : -1;
    const bool applied=g3_mobile_env_apply_performance_choice(diagnostics);
    const bool enabled=g3_mobile_env_flag("G3_METAL_STATS");
    g3_mobile_log("preplay-performance-diagnostics enabled=%d source=%s",
                  enabled,!applied ? "settings-write-failed" : diagnostics>=0 ? "graphics-settings" :
                  g3LaunchStatsSource==G3EnvFile ? "Documents/env.txt" :
                  g3LaunchStatsSource==G3EnvLaunch ? "launch-environment" : "default");
#endif
    [_issues beginAttempt];
    uint64_t attempt=g3PreparationBegin(&_preparationAttempt);
    _busy = YES;
#ifdef GOW3_IOS_PLAY
    _editions.hidden = YES;
#endif
    _choose.hidden = YES;
    _status.text = @"正在校验镜像";
    _info.text = @"直接读取镜像，无需在手机上展开整包。";
    [self.view setNeedsLayout];
    void (^launch)(void) = ^{
        @autoreleasepool { [self load:rom shaders:shaders attempt:attempt]; }
    };
#ifdef GOW3_IOS_PLAY
    // The boot thread also executes nested statically compiled game calls.
    NSThread *thread = [[NSThread alloc] initWithBlock:launch];
    thread.name = @"GOW3 game";
    thread.stackSize = 8 * 1024 * 1024;
    thread.qualityOfService = NSQualityOfServiceUserInitiated;
    [thread start];
#else
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),launch);
#endif
}

- (void)finishPreparation:(uint64_t)attempt {
    // Invalidate callbacks already queued before an error or handoff.
    if (!g3PreparationFinish(&_preparationAttempt,attempt)) return;
    _screen.firstVideoPresented=nil;
    [_preparation removeFromSuperview];
    _preparation=nil;
    UIApplication.sharedApplication.idleTimerDisabled=_screen.showVideo && g3_mobile_state().active;
}
- (void)showPreparation:(NSString *)title done:(NSUInteger)done total:(NSUInteger)total
                 failed:(NSUInteger)failed attempt:(uint64_t)attempt {
    if (!g3PreparationMatches(_preparationAttempt,attempt)) return;
    if (!_preparation) {
        UIApplication.sharedApplication.idleTimerDisabled=g3_mobile_state().active;
        _preparation=[[G3PreparationOverlay alloc] initWithFrame:self.view.bounds];
        _preparation.autoresizingMask=UIViewAutoresizingFlexibleWidth|UIViewAutoresizingFlexibleHeight;
        [self.view addSubview:_preparation];
    }
    [_preparation showPhase:title done:done total:total failed:failed];
}
- (UIInterfaceOrientationMask)supportedInterfaceOrientations {
    return g3SceneOrientations(self.viewIfLoaded.window.windowScene);
}

- (UIInterfaceOrientation)preferredInterfaceOrientationForPresentation {
    return g3CompactPhoneScene(self.viewIfLoaded.window.windowScene)
        ? UIInterfaceOrientationLandscapeRight : [super preferredInterfaceOrientationForPresentation];
}

- (void)viewDidAppear:(BOOL)animated { [super viewDidAppear:animated]; [_issues pump]; }
- (void)error:(NSString *)detail retry:(BOOL)retry {
    [self error:detail retry:retry runtimeTitle:nil];
}

- (void)error:(NSString *)detail retry:(BOOL)retry runtimeTitle:(NSString *)runtimeTitle {
    logStage(@"failed", detail);
    dispatch_async(dispatch_get_main_queue(), ^{
        [self finishPreparation:self->_preparationAttempt.active];
#ifdef GOW3_IOS_PLAY
        if (self->_screen.showVideo) [self switchOutput];
        self->_status.text = retry ? @"请重新选择镜像" : @"游戏已停止";
        if (retry) {
            self->_romName = nil;
            self->_editions.hidden = self->_editions.menu.children.count < 2;
        }
#else
        self->_status.text = @"启动测试已停止";
#endif
        G3Issue *issue=[G3Issue stopped:[NSString stringWithFormat:@"GOW3 iOS · Build %@\n%@",
            [NSBundle.mainBundle objectForInfoDictionaryKey:@"CFBundleVersion"] ?: @"?",detail]];
        issue.runtimeTitle=runtimeTitle;
        [self->_issues offer:issue];
        self->_info.text = runtimeTitle ?: detail;
        self->_choose.hidden = !retry;
        self->_busy = !retry;
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
        if (retry) {
            [self->_launcher game:nil shader:self->_readyGraphicsURL ? G3ShaderReady : G3ShaderMissing
                     fingerprint:shortShaderFingerprint(self->_pins[@"seed_fingerprint"]) issue:@"请重新选择镜像"];
        } else [self->_launcher discovery:@"游戏已停止"];
#endif
        [self.view setNeedsLayout];
    });
}

- (void)reportGameStop:(const G3BootReport *)report {
    // Log the typed reason and shader/binding context before queuing UIKit.
    G3MobileGameAlert alert=g3_mobile_log_game_alert(report->missing,report->error,false,report->indexedDepthReceipt);
    NSString *title=!strcmp(alert.reason,"Metal 4 indexed triangles") ? @"游戏已停止，绘制三角形失败" : @"游戏无法继续";
    [self error:[NSString stringWithFormat:@"阶段：游戏运行\n原因：%s%s",alert.reason,alert.shader]
           retry:NO runtimeTitle:title];
}

- (void)load:(NSURL *)rom shaders:(NSURL *)shaders attempt:(uint64_t)attempt {
    NSString *bundle = [NSBundle.mainBundle.resourcePath stringByAppendingPathComponent:@"Game"];
    NSDictionary *pins = _pins;
    BOOL preview = [pins[@"preview"] boolValue];
#ifdef G3_IOS_FIRST_BATTLE
    NSString *bid=NSBundle.mainBundle.bundleIdentifier;
    if ((! [bid isEqualToString:@"org.gow3apple.ios"] &&
         ! [bid isEqualToString:@"org.gow3apple.ios.battle-replay"]) ||
        ![NSProcessInfo.processInfo.arguments containsObject:@"--g3-first-battle-fresh-v1"]) {
        g3_mobile_log("first-battle-not-armed diagnostic-only build");
        [self error:@"本地战斗测试包需要专用启动参数" retry:NO]; return;
    }
#endif
    NSString *problem = nil;
    NSURL *sharedGame=[NSBundle.mainBundle.resourceURL URLByAppendingPathComponent:@"Game" isDirectory:YES];
    NSDictionary *assets=G3ReadVolumesWithBundle(rom,shaders,pins,sharedGame,&problem);
    if (!assets) {
        g3_mobile_log("volume-check-failed");
#ifdef GOW3_IOS_PLAY
        if ([problem containsString:@"shaders.img"]) {
            problem = [NSString stringWithFormat:@"%@\n需要编号 %@；所选 %@（编号 %@）",problem,
                       shortShaderFingerprint(pins[@"seed_fingerprint"]),shaders.lastPathComponent,
                       shortShaderFingerprint(G3ShaderFingerprint(shaders))];
        }
#endif
        [self error:problem retry:YES];
        return;
    }
#ifdef G3_IOS_FIRST_BATTLE
    if (!([assets[@"battleMovieMask"] unsignedIntValue]&2u)) {
        g3_mobile_log("first-battle-not-armed reason=opening-intro-not-in-mounted-index");
        [self error:@"本地战斗测试要求镜像包含开场影片" retry:YES]; return;
    }
#endif
    logStage(@"mounted", @"DMROMFS1");
    g3_mobile_log("volume-check-ok preview=%d openingPart=%d compact=%d",preview,
                  [assets[@"part"] boolValue],[assets[@"compact"] boolValue]);
    NSError *error = nil;
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    _screen.mobilePlayUsesSharedCore=!preview;
#endif
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    __weak G3Controller *preparationOwner=self;
    void (^present)(NSString *,NSUInteger,NSUInteger,NSUInteger)=^(NSString *phase,NSUInteger done,NSUInteger total,NSUInteger failed) {
        dispatch_async(dispatch_get_main_queue(), ^{
            [preparationOwner showPreparation:phase done:done total:total failed:failed attempt:attempt];
        });
    };
    if (!preview) _screen.shaderPreparation=^(NSUInteger done, NSUInteger total) {
        present(@"正在加载着色器库",done,total,0);
    };
#endif
    BOOL prepared=[_screen prepare:assets error:&error];
    _screen.shaderPreparation=nil;
#if G3_PLAY_ASPECT && defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if (prepared && !preview && ![_screen prepareTemporalForOutput:_launchPixels error:&error] &&
        _screen.upscaleMode>=G3UpscaleTemporal) {
        [self error:error.localizedDescription retry:YES];
        return;
    }
#endif
    if (!prepared) {
        const BOOL ringError=[error.domain isEqualToString:G3PresentRingErrorDomain];
        g3_mobile_log("metal-prepare-failed stage=%s code=%ld",ringError ? "videoout-ring" : "metal-assets",(long)error.code);
        if (ringError) [self error:[NSString stringWithFormat:@"阶段：显示初始化\n原因：%@",error.localizedDescription] retry:NO];
        else [self error:[NSString stringWithFormat:@"Metal 无法载入着色器库（错误码 %ld）",(long)error.code] retry:YES];
        return;
    }
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    if (!preview) [_screen observeStartupWarmup:^(NSUInteger done,NSUInteger total,NSUInteger failed){
        present(total ? @"正在预热管线" : @"正在准备管线",done,total,failed);
    } archiveProgress:^(NSUInteger done,NSUInteger total,NSUInteger failed){
        NSString *phase=done<total ? @"正在编译管线归档" :
            (failed ? @"部分管线未归档，使用时重试" : @"正在保存管线归档");
        present(phase,done,total,failed);
    }];
#endif
    NSString *metal = [NSString stringWithFormat:@"Metal 4　%lu 个着色器", (unsigned long)[assets[@"programs"] count]];
    logStage(@"metal", metal);
    g3_mobile_log("metal-ready shaders=%lu",(unsigned long)[assets[@"programs"] count]);
    __weak G3Controller *weakSelf = self;
    _screen.frameAvailable = ^(BOOL textured) {
        G3Controller *view = weakSelf;
        if (!view) return;
        if (view->_switchView.hidden) {
            view->_switchView.hidden = NO;
            view->_status.text = @"Metal 4 正在接收游戏画面";
            view->_info.text = @"启动清屏时，视频缓冲区会显示黑色。";
            [view.view setNeedsLayout];
        }
        if (textured && !view->_receivedImage) {
            view->_receivedImage = YES;
#ifdef GOW3_IOS_PLAY
            logStage(@"running", @"Metal 4 已收到游戏画面");
#endif
            if (!view->_manualView && !view->_screen.showVideo) [view switchOutput];
            view->_info.text = @"已收到游戏绘制的启动画面。";
        }
        if (view->_screen.showVideo && g3_mobile_state().active) [view requestGamePresentation:NO];
    };
    dispatch_async(dispatch_get_main_queue(), ^{
        NSString *edition = preview ? @"片头测试" : [assets[@"part"] boolValue] ? @"开场版" :
            [assets[@"compact"] boolValue] ? @"精简版 · 按块读取" : @"完整版 · 直接读取";
        self->_rom.text = [NSString stringWithFormat:@"%@　%@",rom.lastPathComponent,edition];
        if (self->_preparation) {
            // Play goes straight to video. Keep the progress view above the
            // launcher while ARM64 boots and switchOutput lays out the game.
            self->_screen.firstVideoPresented = ^{
                [weakSelf finishPreparation:attempt];
            };
        } else {
            // Preview and diagnostic builds still display the cover.
            self->_art.hidden = NO;
            self->_art.delegate = self->_screen;
            self->_screen.presented = ^(BOOL ok) {
                if (!ok) [weakSelf error:@"Metal 4 无法绘制封面" retry:NO];
            };
            [self->_art setNeedsDisplay];
            [self finishPreparation:attempt];
        }
#ifdef GOW3_IOS_PLAY
        self->_shaders.text = [NSString stringWithFormat:@"%@ · %@", [NSString stringWithFormat:@"%@　编号 %@",shaders.lastPathComponent,shortShaderFingerprint(pins[@"seed_fingerprint"])], metal];
#else
        self->_shaders.text = metal;
#endif
        self->_status.text = @"正在初始化 ARM64 模块";
        self->_cpu.text = @"正在核对游戏函数";
        [self.view setNeedsLayout];
    });
    NSString *user;
#ifdef G3_IOS_FIRST_BATTLE
    // The app can read its already-installed game files, but never reuses a
    // user's save tree. mkdirat is exclusive even in the event of a collision.
    NSURL *support=directory(NSApplicationSupportDirectory);
    if (!support || ![NSFileManager.defaultManager createDirectoryAtURL:support withIntermediateDirectories:YES attributes:nil error:&error]) {
        [self error:@"诊断回放无法创建独立目录" retry:NO]; return;
    }
    NSString *leaf=[@"FirstBattleReplay-" stringByAppendingString:NSUUID.UUID.UUIDString];
    int base=open(support.fileSystemRepresentation,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    BOOL made=base>=0 && mkdirat(base,leaf.fileSystemRepresentation,0700)==0;
    if (base>=0) close(base);
    if (!made) { [self error:@"诊断回放无法创建全新存档" retry:NO]; return; }
    user=[support.path stringByAppendingPathComponent:leaf];
    g3FirstBattleArm(![assets[@"part"] boolValue], ([assets[@"battleMovieMask"] unsignedIntValue]&1u)!=0,
        ([assets[@"battleMovieMask"] unsignedIntValue]&4u)!=0 && [assets[@"testD2ShaderBank"] boolValue] &&
        [NSProcessInfo.processInfo.arguments containsObject:@"--g3-first-battle-calibrate-signature-v1"] &&
        ![NSProcessInfo.processInfo.arguments containsObject:@"--g3-first-battle-nx-ub-snap-v1"] &&
        !g3_mobile_env_flag("G3_GNM_QOS_USER_INITIATED"));
#else
    NSString *folder=@"User";
#ifdef GOW3_IOS_PLAY
    BOOL opening=[assets[@"part"] boolValue];
    if (opening) folder=@"OpeningUser";
#endif
    user=[directory(NSApplicationSupportDirectory).path stringByAppendingPathComponent:folder];
    if (!user || ![NSFileManager.defaultManager createDirectoryAtPath:user withIntermediateDirectories:YES attributes:nil error:&error]) {
        [self error:@"无法创建游戏数据目录" retry:NO]; return;
    }
#ifdef GOW3_IOS_PLAY
    NSString *saveError=g3PreparePlaySaves(user,directory(NSDocumentDirectory).path,opening);
    if (saveError) { [self error:saveError retry:NO]; return; }
#endif
#endif
    G3BootReport report = {0};
    G3Display display = _screen.display;
    display.preview = preview;
    if (!preview) dispatch_async(dispatch_get_main_queue(),^{ g3AudioSessionSetRunning(true); });
    g3_mobile_log("guest-boot waiting-for-active-scene");
    g3_mobile_wait_active();
    g3_mobile_log("guest-enter");
    int result = gow3_ios_boot(bundle.fileSystemRepresentation,rom.fileSystemRepresentation,
                              user.fileSystemRepresentation,display,&report);
    if (!preview) dispatch_async(dispatch_get_main_queue(),^{ g3AudioSessionSetRunning(false); });
    g3_mobile_log("guest-return status=%d initialized=%d error=%d missing=%d modules=%llu functions=%llu draws=%llu flips=%llu",
                  result,report.entry!=0,report.error[0]!=0,report.missing[0]!=0,
                  report.modules,report.functions,report.draws,report.flips);
    g3_mobile_log_flush();
    if (result < 0 || report.modules != 2 || report.functions != [pins[@"functions"] unsignedLongLongValue]) {
        if (report.error[0]) [self reportGameStop:&report];
        else {
            g3_mobile_log("game-alert stage=game-validation reason=module-or-function-count-mismatch recoverable=0");
            g3_mobile_log_flush();
            [self error:@"游戏模块或函数表未通过校验" retry:NO];
        }
        return;
    }
    NSString *pending = [NSString stringWithUTF8String:report.missing];
#ifdef GOW3_IOS_PLAY
    self->_screen.frameAvailable = nil;
    [self reportGameStop:&report];
#else
    NSString *summary = [NSString stringWithFormat:@"ARM64　%llu 个模块 · %llu 个函数",report.modules,report.functions];
    if ([pending isEqualToString:@"GNM multiple render targets"]) pending = @"多颜色目标绘制（MRT）";
    if ([pending isEqualToString:@"GNM post-processing"]) pending = @"GNM 后处理";
    if ([pending isEqualToString:@"GNM RG16F reduction"]) pending = @"RG16F 降采样";
    if (preview && !report.preview_complete) {
        [self reportGameStop:&report];
        return;
    }
    NSString *status = report.video_open ? @"Metal 4 启动测试" : @"游戏模块已加载";
    NSString *detail = [NSString stringWithFormat:@"完成 %llu 次绘制、%llu 次换帧。%@暂时无法游玩。",report.draws,report.flips,
                        pending.length ? [NSString stringWithFormat:@"停在 %@。",pending] : @""];
    if (report.preview_complete) {
        status = @"片头首帧测试通过";
        detail = @"已显示游戏绘制的第一帧。极简镜像仅供启动测试，不含后续关卡。";
    }
    logStage(@"preview",[summary stringByAppendingFormat:@" · %@ · %@",status,detail]);
    dispatch_async(dispatch_get_main_queue(), ^{
        self->_screen.frameAvailable = nil;
        if (self->_screen.showVideo != preview && !self->_manualView) [self switchOutput];
        self->_cpu.text = summary;
        self->_art.preferredFramesPerSecond = 60 / (report.flip_rate + 1);
        self->_status.text = status;
        self->_info.text = detail;
        [self.view setNeedsLayout];
        [self->_art setNeedsDisplay];
    });
#endif
}
@end

@interface G3Scene : UIResponder <UIWindowSceneDelegate>
@property(nonatomic,strong) UIWindow *window;
@end
@implementation G3Scene
// iOS 27 asks the scene directly. The application delegate supplies the same
// mask for earlier iOS and covered/modal presentations.
- (UIInterfaceOrientationMask)supportedInterfaceOrientationsForWindowScene:(UIWindowScene *)scene {
    return g3SceneOrientations(scene);
}
- (void)scene:(UIScene *)scene willConnectToSession:(UISceneSession *)session options:(UISceneConnectionOptions *)options {
    self.window = [[UIWindow alloc] initWithWindowScene:(UIWindowScene *)scene];
    self.window.rootViewController = [G3Controller new];
    [self.window makeKeyAndVisible];
}
- (void)updateActive:(BOOL)active {
#ifdef G3_IOS_FIRST_BATTLE
    if (!active && g3_mobile_state().active) g3FirstBattlePause();
#endif
    if(!active) g3AudioSessionScene(false);
    BOOL changed=g3_mobile_set_active(active);
    if(active) g3AudioSessionScene(true);
    if (changed) {
        G3MobileState state=g3_mobile_state();
        g3_mobile_log("scene-%s generation=%llu gpuPending=%u",active ? "active" : "paused",
                      (unsigned long long)state.generation,state.gpuPending);
        if (!active && state.gpuPending) {
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW,250*NSEC_PER_MSEC),dispatch_get_main_queue(), ^{
                G3MobileState pending=g3_mobile_state();
                if (!pending.active && pending.generation==state.generation && pending.gpuPending)
                    g3_mobile_log("metal-still-pending generation=%llu count=%u",
                                  (unsigned long long)pending.generation,pending.gpuPending);
            });
        }
    }
    [(G3Controller *)self.window.rootViewController setSceneActive:active];
}
- (void)windowScene:(UIWindowScene *)windowScene didUpdateEffectiveGeometry:(UIWindowSceneGeometry *)previous {
    if (previous.interfaceOrientation!=windowScene.effectiveGeometry.interfaceOrientation)
        [(G3Controller *)self.window.rootViewController resetTouchControls];
}
- (void)sceneWillResignActive:(UIScene *)scene { [self updateActive:NO]; }
- (void)sceneDidEnterBackground:(UIScene *)scene {
    [self updateActive:NO];
    g3AudioSessionBackground();
    g3_mobile_log("scene-background archive-flush-begin");
    g3_mobile_log_flush();
    [(G3Controller *)self.window.rootViewController flushPipelineArchive];
    g3_mobile_log("scene-background archive-flush-return");
}
- (void)sceneWillEnterForeground:(UIScene *)scene { g3_mobile_log("scene-foreground-waiting-active"); }
- (void)sceneDidBecomeActive:(UIScene *)scene { [self updateActive:YES]; }
- (void)sceneDidDisconnect:(UIScene *)scene { [self updateActive:NO]; }
@end
@interface G3App : UIResponder <UIApplicationDelegate,MXMetricManagerSubscriber> @end
@implementation G3App
- (BOOL)application:(UIApplication *)app didFinishLaunchingWithOptions:(NSDictionary *)options {
    [MXMetricManager.sharedManager addSubscriber:self];
    return YES;
}
- (void)didReceiveDiagnosticPayloads:(NSArray<MXDiagnosticPayload *> *)payloads {
    for (MXDiagnosticPayload *payload in payloads) for (MXCrashDiagnostic *crash in payload.crashDiagnostics) {
        g3_mobile_log("crash-metrickit build=%ld windowEnd=%.0f signal=%d exception=%d",
            (long)crash.metaData.applicationBuildVersion.integerValue,payload.timeStampEnd.timeIntervalSince1970,
            crash.signal ? crash.signal.intValue : -1,crash.exceptionType ? crash.exceptionType.intValue : -1);
        g3LogCrashFrames(crash.dictionaryRepresentation[@"callStackTree"]);
    }
}
- (UIInterfaceOrientationMask)application:(UIApplication *)application supportedInterfaceOrientationsForWindow:(UIWindow *)window {
    (void)application;
    return g3SceneOrientations(window.windowScene);
}
- (UISceneConfiguration *)application:(UIApplication *)app configurationForConnectingSceneSession:(UISceneSession *)session
                              options:(UISceneConnectionOptions *)options {
    UISceneConfiguration *config = [[UISceneConfiguration alloc] initWithName:@"Main" sessionRole:session.role];
    config.delegateClass = G3Scene.class;
    return config;
}
@end
static NSUncaughtExceptionHandler *g3PreviousExceptionHandler;
static void g3UncaughtException(NSException *exception) {
    g3_mobile_log_uncaught_objc();
    if (g3PreviousExceptionHandler) g3PreviousExceptionHandler(exception);
}

int main(int argc, char **argv) {
    @autoreleasepool {
        g_t0_ns=g3NxNow();
        NSURL *docs=directory(NSDocumentDirectory);
        NSString *version=NSBundle.mainBundle.infoDictionary[@"CFBundleShortVersionString"];
        NSError *directoryError=nil;
        BOOL directoryReady=docs && [NSFileManager.defaultManager createDirectoryAtURL:docs
                            withIntermediateDirectories:YES attributes:nil error:&directoryError];
        G3EnvSource statsSource=g3_mobile_env_load(directoryReady ? docs.fileSystemRepresentation : NULL);
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
        g3LaunchStatsSource=statsSource; // ordinary Play reports the effective setting at Start
#endif
        if (directoryReady && g3_mobile_log_start(docs.fileSystemRepresentation)) {
            // Like nxnative, rotate and route the standard console before
            // UIKit, asset probing, starting the guest or creating Metal.
            g3PreviousExceptionHandler=NSGetUncaughtExceptionHandler();
            NSSetUncaughtExceptionHandler(g3UncaughtException);
            BOOL consoleReady=g3_mobile_log_capture_stdio();
            NSString *build=NSBundle.mainBundle.infoDictionary[@"CFBundleVersion"];
            NSURL *metadata=[NSBundle.mainBundle URLForResource:@"Build" withExtension:@"plist" subdirectory:@"Launcher"];
            NSDictionary *stamp=metadata ? [NSDictionary dictionaryWithContentsOfURL:metadata error:NULL] : nil;
            NSString *revision=stamp[@"revision"];
            if (![revision isKindOfClass:NSString.class] || revision.length<7 || revision.length>64 ||
                strspn(revision.UTF8String,"0123456789abcdef")!=revision.length) revision=@"unknown";
            g3_mobile_log("launch app=%s version=%s build=%s platform=iOS console=%s revision=%s",
                          NSBundle.mainBundle.bundleIdentifier.UTF8String ?: "unknown",version.UTF8String ?: "unknown",
                          build.UTF8String ?: "unknown",consoleReady ? "host-stdio" : "structured-only",revision.UTF8String);
            if (!g3_mobile_log_install_signals()) g3_mobile_log("fatal-signal-coverage incomplete");
#if !defined(GOW3_IOS_PLAY) || defined(G3_IOS_FIRST_BATTLE)
            if (statsSource!=G3EnvNone)
                g3_mobile_log("Metal 4 replay diagnostics enabled (%s)",
                              statsSource==G3EnvFile ? "Documents/env.txt" : "launch environment");
#endif
        }
        else NSLog(@"GOW3: could not open Documents/log.txt (directory status %ld)",(long)directoryError.code);
#ifdef GOW3_IOS_PLAY
        g3StartMetalCacheMaintenance();
        const BOOL installed=g3InstallMobilePlayDefaults();
        const char *cpQoS=getenv("PS4_GNM_CP_QOS");
        g3_mobile_log("native Play request defaults installed=%d cp_qos_requested=%d",installed,
                      cpQoS && !strcmp(cpQoS,"1"));
        // Screen and Replay log the effective texture mode and cached split.
#endif
        return UIApplicationMain(argc,argv,nil,NSStringFromClass(G3App.class));
    }
}
