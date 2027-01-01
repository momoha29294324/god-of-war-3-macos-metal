// SPDX-License-Identifier: GPL-2.0-or-later
// Run the mobile profile, image reader, controls and final Metal 4 pass on Mac.
// Input and snapshots stay local in the test working directory.
#import <AppKit/AppKit.h>
#import <Carbon/Carbon.h>
#import "Screen.h"
#import "MetalArchive.h"
#include "SceneSize.h"
#if G3_PLAY_ASPECT
#import "PlayOutput.h"
#import "QueueOrder.h"
#import "PlayCheats.h"
#import "TextureTraceUI.h"
#include "../src/thread_qos.h"
static NSURL *traceReport;
NSURL *g3TraceReportURL(void) { return traceReport; }
#import "PlaySceneSettings.h"
#import "ColorMenu.h"
#include "PlayFrameRate.h"
#import <MetalFX/MetalFX.h>
#endif
#include "RenderDiagnostic.h"
#include "RenderOptions.h"
#include "NativePlayDefaults.h"
#import "FPSHUD.h"
#import "Volumes.h"
#import "PixelCompare.h"
#include "../src/runtime_pad_types.h"
#include "BenchPad.h"
#include <stdatomic.h>
#include <time.h>
#include <unistd.h>
extern void g3_set_pad(uint32_t, uint8_t, uint8_t, uint8_t, uint8_t);
static uint64_t gameFrames;
static __weak G3Screen *readbackScreen;
static _Atomic unsigned currentOutput;
static _Atomic uint64_t hostDraws, hostVideoOutSize;
static BOOL benchmark,benchPadSocket;
static atomic_bool keepMoment; // set on the main thread, read after the next picture
static BOOL interactive;
#if G3_AIR_CHECKPOINT_READ
extern bool g3AirCheckpointPayloadRead(void);
static BOOL airGaiaManual;
static _Atomic bool airGaiaShot;
#endif
static _Atomic bool windowClosed;
static __weak NSWindow *interactiveWindow;
static uint64_t changed,previousChanged,compareNS;

#if G3_PLAY_ASPECT
typedef struct {
    NSInteger preset;
    G3PlayExtent replaySize; // Exact pixels are only accepted by headless replay.
    BOOL adaptive;
} G3HostScene;

static G3HostScene hostScene={.preset=G3SceneDefault};

static G3PlayExtent hostSceneSize(G3HostScene choice,CGSize view) {
    if (choice.replaySize.width) return choice.replaySize;
    CGFloat scale=interactive ? (interactiveWindow ? interactiveWindow.backingScaleFactor : NSScreen.mainScreen.backingScaleFactor) : 1;
    return g3ScenePresetSize(choice.preset,view,scale);
}

static BOOL changeScene(G3Screen *screen,CGSize view,G3HostScene choice) {
    if (![screen requestViewport:view scene:hostSceneSize(choice,view) adaptive:choice.adaptive]) return NO;
    hostScene=choice;
    return YES;
}

static BOOL parseHostScene(const char *text,G3HostScene *choice) {
    choice->replaySize=(G3PlayExtent){0};
    if (!strcmp(text,"native")) { choice->preset=G3SceneNative; return YES; }
    for (NSNumber *value in g3ScenePresets()) {
        if (!strcmp(text,g3SceneLabel(value.integerValue).UTF8String)) {
            choice->preset=value.integerValue;
            return YES;
        }
    }
    return !interactive && g3ParseScene(text,&choice->replaySize);
}
#endif

// Key state lives on the AppKit thread. Controller.m atomically combines this
// virtual pad with a connected GameController when the guest reads it.
@interface G3HostView : MTKView
@property(nonatomic,strong) G3FPSHUD *fpsHUD;
- (void)releaseKeys;
@end

@implementation G3HostView {
    BOOL _keys[128];
#if G3_PLAY_ASPECT
    unsigned _outputHeight;
#endif
}
#if G3_PLAY_ASPECT
- (instancetype)initWithFrame:(CGRect)frame device:(id<MTLDevice>)device {
    if (!(self=[super initWithFrame:frame device:device])) return nil;
    // G3_OUTPUT_HEIGHT: 720, 900, 1080 or 0 for every pixel of the window.
    const char *height=getenv("G3_OUTPUT_HEIGHT");
    _outputHeight=height ? (unsigned)atoi(height) : G3OutputDefaultHeight;
    return self;
}
- (void)layout {
    [super layout];
    G3Screen *screen=readbackScreen;
    if (screen.showVideo && !self.inLiveResize && !NSIsEmptyRect(self.bounds) &&
        (!CGSizeEqualToSize(screen.playViewport,self.bounds.size) ||
         !g3SameSize(screen.requestedSceneSize,hostSceneSize(hostScene,self.bounds.size))) &&
        !changeScene(screen,self.bounds.size,hostScene))
        NSBeep();
    if (_outputHeight) g3ApplyOutput(self,_outputHeight);
}
- (void)viewDidChangeBackingProperties {
    [super viewDidChangeBackingProperties];
    if (hostScene.preset==G3SceneNative) self.needsLayout=YES;
}
- (void)viewDidEndLiveResize {
    [super viewDidEndLiveResize];
    self.needsLayout=YES;
}
- (void)changeCheat:(NSButton *)sender {
    g3SetCheat((G3Cheat)sender.tag,sender.state==NSControlStateValueOn);
}
- (void)chooseCheats {
    NSAlert *alert=[NSAlert new];
    alert.messageText=@"Triches";
    alert.informativeText=g3CheatNotice;
    NSView *options=[[NSView alloc] initWithFrame:NSMakeRect(0,0,260,G3CheatCount*26)];
    for (unsigned i=0;i<G3CheatCount;++i) {
        NSButton *toggle=[NSButton checkboxWithTitle:g3CheatNames[i] target:self action:@selector(changeCheat:)];
        toggle.tag=i;
        toggle.state=g3CheatEnabled(i) ? NSControlStateValueOn : NSControlStateValueOff;
        toggle.frame=NSMakeRect(0,(G3CheatCount-1-i)*26,260,24);
        [options addSubview:toggle];
    }
    alert.accessoryView=options;
    [alert addButtonWithTitle:@"OK"];
    [alert addButtonWithTitle:@"Tout désactiver"];
    [self releaseKeys];
    [alert beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse choice) {
        if (choice==NSAlertSecondButtonReturn) g3DisableCheats();
    }];
}
- (void)chooseOutput {
    NSAlert *alert=[NSAlert new];
    alert.messageText=@"Affichage";
    alert.informativeText=@"Réglages valables pour cette partie. MetalFX agit seulement quand l'image est agrandie.";
    CGFloat extra=34*G3ColorCount;
    NSView *options=[[NSView alloc] initWithFrame:NSMakeRect(0,0,260,60+extra)];
    NSPopUpButton *sizes=[[NSPopUpButton alloc] initWithFrame:NSMakeRect(0,34+extra,260,26) pullsDown:NO];
    for (unsigned i=0;i<G3OutputModeCount;++i) {
        [sizes addItemWithTitle:g3OutputLabel(g3OutputHeights[i])];
        if (g3OutputHeights[i]==_outputHeight) [sizes selectItemAtIndex:i];
    }
    NSPopUpButton *fx=[[NSPopUpButton alloc] initWithFrame:NSMakeRect(0,extra,260,26) pullsDown:NO];
    fx.autoenablesItems=NO;
    for (G3UpscaleMode mode=G3UpscaleOff;mode<=G3UpscaleHybrid;mode++) {
        [fx addItemWithTitle:[@"MetalFX  ·  " stringByAppendingString:g3UpscaleLabel(mode)]];
        fx.lastItem.enabled=g3SupportsUpscale(self.device,mode);
    }
    [fx selectItemAtIndex:readbackScreen.upscaleMode];
    [options addSubview:sizes];
    [options addSubview:fx];
    G3DisplaySettings current=readbackScreen.displaySettings;
    NSMutableArray<NSPopUpButton *> *colors=[NSMutableArray array];
    for (unsigned i=0;i<G3ColorCount;++i) {
        NSRect frame=NSMakeRect(0,extra-34*(i+1),260,26);
        NSPopUpButton *menu=[[NSPopUpButton alloc] initWithFrame:frame pullsDown:NO];
        for (unsigned n=g3ColorOptions[i].min;n<=g3ColorOptions[i].max;n+=g3ColorOptions[i].step) {
            [menu addItemWithTitle:[NSString stringWithFormat:@"%@  ·  %@",g3ColorNames[i],g3ColorLabel(i,n)]];
            menu.lastItem.tag=n;
        }
        [menu selectItemWithTag:current.value[i]];
        [options addSubview:menu];
        [colors addObject:menu];
    }
    alert.accessoryView=options;
    [alert addButtonWithTitle:@"Appliquer"];
    [alert addButtonWithTitle:@"Annuler"];
    [self releaseKeys];
    [alert beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse choice) {
        if (choice!=NSAlertFirstButtonReturn) return;
        self->_outputHeight=g3OutputHeights[sizes.indexOfSelectedItem];
        G3DisplaySettings display=current;
        for (unsigned i=0;i<G3ColorCount;++i) display.value[i]=(unsigned)colors[i].selectedTag;
        readbackScreen.displaySettings=display;
        readbackScreen.upscaleMode=(G3UpscaleMode)fx.indexOfSelectedItem;
        g3ApplyOutput(self,self->_outputHeight);
        [self setNeedsDisplay:YES];
    }];
}
#endif
- (BOOL)acceptsFirstResponder { return YES; }
- (void)sendKeys {
    if (benchmark) return;
    uint32_t buttons=0;
#define KEY(key,mask) do { if (_keys[key]) buttons|=(mask); } while (0)
    KEY(kVK_UpArrow,BTN_UP); KEY(kVK_DownArrow,BTN_DOWN);
    KEY(kVK_LeftArrow,BTN_LEFT); KEY(kVK_RightArrow,BTN_RIGHT);
    KEY(kVK_ANSI_I,BTN_TRIANGLE); KEY(kVK_ANSI_J,BTN_SQUARE);
    KEY(kVK_ANSI_K,BTN_CROSS); KEY(kVK_Space,BTN_CROSS); KEY(kVK_ANSI_L,BTN_CIRCLE);
    KEY(kVK_ANSI_Q,BTN_L1); KEY(kVK_ANSI_E,BTN_R1);
    KEY(kVK_ANSI_U,BTN_L2); KEY(kVK_ANSI_O,BTN_R2);
    KEY(kVK_ANSI_Z,BTN_L3); KEY(kVK_ANSI_X,BTN_R3);
    KEY(kVK_Return,BTN_OPTIONS); KEY(kVK_Escape,BTN_OPTIONS); KEY(kVK_Tab,BTN_TOUCHPAD);
#undef KEY
    int lx=(int)_keys[kVK_ANSI_D]-(int)_keys[kVK_ANSI_A];
    int ly=(int)_keys[kVK_ANSI_S]-(int)_keys[kVK_ANSI_W];
    int rx=(int)_keys[kVK_ANSI_Keypad6]-(int)_keys[kVK_ANSI_Keypad4];
    int ry=(int)_keys[kVK_ANSI_Keypad2]-(int)_keys[kVK_ANSI_Keypad8];
    g3_set_pad(buttons,lx<0 ? 0 : lx>0 ? 255 : 128,ly<0 ? 0 : ly>0 ? 255 : 128,
                      rx<0 ? 0 : rx>0 ? 255 : 128,ry<0 ? 0 : ry>0 ? 255 : 128);
}
- (void)releaseKeys { memset(_keys,0,sizeof(_keys)); [self sendKeys]; }
- (void)keyDown:(NSEvent *)event {
    if (!benchmark && (event.modifierFlags & NSEventModifierFlagCommand) && !event.isARepeat) {
        // No menu bar: the usual shortcuts live here, by character (AZERTY).
        NSString *key=event.charactersIgnoringModifiers.lowercaseString;
        if ([key isEqualToString:@"q"]) { [self releaseKeys]; [self.window performClose:nil]; return; }
        if ([key isEqualToString:@"f"]) { [self releaseKeys]; [self.window toggleFullScreen:nil]; return; }
    }
    if ([self.fpsHUD consumeKeyDown:event]) return;
#if G3_PLAY_ASPECT
    if ((event.modifierFlags & NSEventModifierFlagCommand) && event.keyCode==kVK_ANSI_T) {
        if (event.isARepeat) return;
        G3TraceState state=g3TraceState();
        NSAlert *alert=[NSAlert new];
        alert.messageText=[@"Suivi des textures · " stringByAppendingString:g3TraceLabel(state)];
        alert.informativeText=[NSString stringWithFormat:@"%@\n%@",g3TraceHelp,traceReport.path];
        BOOL busy=state==G3TraceRequested || state==G3TraceCapturing;
        if (!busy) [alert addButtonWithTitle:@"Capturer l'image suivante"];
        [alert addButtonWithTitle:@"Retour"];
        if (!busy) [alert addButtonWithTitle:state==G3TraceRecording ? @"Arrêter" : @"Enregistrer"];
        NSModalResponse choice=[alert runModal];
        if (!busy && choice==NSAlertFirstButtonReturn) {
            g3TraceCaptureNow();
        } else if (choice==NSAlertThirdButtonReturn) {
            if (state==G3TraceRecording) g3TraceStop();
            else g3TraceStart();
        }
        return;
    }
    if ((event.modifierFlags & NSEventModifierFlagCommand) && event.keyCode==kVK_ANSI_G) {
        if (!event.isARepeat) [self chooseCheats];
        return;
    }
    if ((event.modifierFlags & NSEventModifierFlagCommand) && event.keyCode==kVK_ANSI_O) {
        if (!event.isARepeat) [self chooseOutput];
        return;
    }
    if ((event.modifierFlags & NSEventModifierFlagCommand) && event.keyCode==kVK_ANSI_R) {
        if (event.isARepeat) return;
        G3Screen *screen=readbackScreen;
        NSAlert *alert=[NSAlert new];
        alert.messageText=@"Résolution du jeu";
        alert.informativeText=@"Avec la résolution dynamique, ce choix est le maximum.";
        NSView *options=[[NSView alloc] initWithFrame:NSMakeRect(0,0,260,60)];
        NSPopUpButton *sizes=[[NSPopUpButton alloc] initWithFrame:NSMakeRect(0,34,260,26) pullsDown:NO];
        for (NSNumber *value in g3ScenePresets()) {
            [sizes addItemWithTitle:g3SceneLabel(value.integerValue)];
            sizes.lastItem.tag=value.integerValue;
        }
        [sizes selectItemWithTag:hostScene.preset];
        NSButton *dynamic=[NSButton checkboxWithTitle:@"Résolution dynamique" target:nil action:NULL];
        dynamic.state=hostScene.adaptive ? NSControlStateValueOn : NSControlStateValueOff;
        [dynamic sizeToFit];
        [options addSubview:sizes];
        [options addSubview:dynamic];
        alert.accessoryView=options;
        [alert addButtonWithTitle:@"Appliquer"];
        [alert addButtonWithTitle:@"Annuler"];
        [self releaseKeys];
        [alert beginSheetModalForWindow:self.window completionHandler:^(NSModalResponse choice) {
            if (choice!=NSAlertFirstButtonReturn) return;
            G3HostScene next={.preset=sizes.selectedItem.tag,.adaptive=dynamic.state==NSControlStateValueOn};
            if (!changeScene(screen,self.bounds.size,next)) NSBeep();
        }];
        return;
    }
#endif
#if G3_AIR_CHECKPOINT_READ
    if (airGaiaManual && event.keyCode==kVK_F8) {
        if(g3AirCheckpointPayloadRead()) atomic_store(&airGaiaShot,true);
        else fprintf(stderr,"AIR_GAIA_MENU action=f8_before_load rejected=1\n");
        return;
    }
#endif
    if (!benchmark && event.keyCode==kVK_F9) {
        if (!event.isARepeat) atomic_store(&keepMoment,true);
        return;
    }
    if ((event.modifierFlags & NSEventModifierFlagCommand) && event.keyCode==kVK_ANSI_W) {
        [self.window performClose:nil]; return;
    }
    if (event.keyCode<128 && !_keys[event.keyCode]) { _keys[event.keyCode]=YES; [self sendKeys]; }
}
- (void)keyUp:(NSEvent *)event {
    if (event.keyCode<128 && _keys[event.keyCode]) { _keys[event.keyCode]=NO; [self sendKeys]; }
}
@end

// AppKit pushes a new window back inside the screen. The corner mode wants it past the edge.
@interface G3CornerWindow : NSWindow
@end
@implementation G3CornerWindow
- (NSRect)constrainFrameRect:(NSRect)frame toScreen:(NSScreen *)screen { (void)screen; return frame; }
@end

@interface G3HostWindow : NSObject <NSWindowDelegate,NSApplicationDelegate>
@property(nonatomic,strong) NSWindow *window;
@property(nonatomic,strong) G3HostView *view;
@property(nonatomic,weak) G3Screen *preparing;
- (void)requestStop;
@end

@implementation G3HostWindow
- (void)requestStop {
    if (atomic_exchange(&windowClosed,true)) return;
    [_view releaseKeys];
    [_preparing cancelPipelinePreparation];
    [_window orderOut:nil];
    gow3_ios_post_stop("Mac window closed");
}
- (BOOL)windowShouldClose:(NSWindow *)sender { (void)sender; [self requestStop]; return NO; }
- (void)windowDidEnterFullScreen:(NSNotification *)notification { (void)notification; [NSCursor setHiddenUntilMouseMoves:YES]; }
- (void)windowDidResignKey:(NSNotification *)notification { (void)notification; [_view releaseKeys]; }
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)sender {
    (void)sender; [self requestStop]; return NSTerminateCancel;
}
@end
// A flip can reuse a previously drawn frame. In benchmark mode only,
// compare the complete scanout pixels after GPU completion. Keep two
// reusable buffers. No compression, screenshots or disk I/O in the window.
static void compareOutput(id<MTLTexture> image, int rendered) {
    static G3PixelCompare *comparison;
    static BOOL loggedDirect,loggedFallback;
    uint64_t t=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    if (!comparison) comparison=[G3PixelCompare new];
    BOOL different=NO,direct=NO;
    G3PixelReadback staged=nil;
    if (image.storageMode==MTLStorageModePrivate) {
        staged=^BOOL(id<MTLTexture> t,void *bytes,NSUInteger row){
            return [readbackScreen readTexture:t region:MTLRegionMake2D(0,0,t.width,t.height)
                                        bytes:bytes row:row];
        };
    }
    if (![comparison compare:image different:&different direct:&direct reader:staged]) {
        gow3_ios_post_stop("Mac pixel comparison failed");
        return;
    }
    if (rendered && different) ++changed;
    compareNS+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-t;
    if (direct && !loggedDirect) { puts("Mac pixel comparison path: shared buffer"); loggedDirect=YES; }
    if (!direct && !loggedFallback) { puts(staged ? "Mac pixel comparison path: staged buffer" : "Mac pixel comparison path: getBytes fallback"); loggedFallback=YES; }
}

extern void g3_dialog_finish(int choice,const char *text);
void g3_show_dialog(const char *title, const char *text, const char *const *items,
                    unsigned count, int focus) {
    if (!interactive) {
        // A benchmark can stage a single checkpoint in its private User
        // directory. Answer only the first stock Load dialog. The guest
        // still selects, mounts and reads the slot through the normal path.
        static atomic_flag loaded=ATOMIC_FLAG_INIT;
        const char *load=getenv("G3_BENCH_LOAD_ONLY_SLOT");
        if (benchmark && load && !strcmp(load,"1") && title && !strcmp(title,"Load game") &&
            !text && items && count==1 && !atomic_flag_test_and_set(&loaded)) {
            g3_dialog_finish(0,NULL);
            return;
        }
        fprintf(stderr,"System dialog needs interaction: %s (%u options)\n",title,count);
        gow3_ios_post_stop("Interactive system dialog");
        return;
    }
    @autoreleasepool {
        BOOL hasText=text!=NULL;
        NSString *heading=title ? [NSString stringWithUTF8String:title] : @"";
        NSString *initial=text ? [NSString stringWithUTF8String:text] : nil;
        NSMutableArray<NSString *> *choices=[NSMutableArray array];
        for (unsigned i=0;i<count;i++) {
            NSString *choice=items && items[i] ? [NSString stringWithUTF8String:items[i]] : nil;
            [choices addObject:choice ?: @""];
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            NSWindow *window=interactiveWindow;
            if (!window || !window.isVisible || window.attachedSheet) { g3_dialog_finish(-2,NULL); return; }
            NSAlert *alert=[NSAlert new];
            alert.messageText=heading ?: @"";
            NSTextField *field=nil;
            if (hasText) {
                field=[NSTextField textFieldWithString:initial ?: @""];
                field.frame=NSMakeRect(0,0,320,24);
                alert.accessoryView=field;
                [alert addButtonWithTitle:@"OK"];
            }
            for (NSString *choice in choices) [alert addButtonWithTitle:choice];
            [alert addButtonWithTitle:@"Cancel"];
            [alert beginSheetModalForWindow:window completionHandler:^(NSModalResponse response) {
                NSInteger index=response-NSAlertFirstButtonReturn;
                if (field && index==0) g3_dialog_finish(0,field.stringValue.UTF8String);
                else if (!field && index>=0 && (NSUInteger)index<choices.count) g3_dialog_finish((int)index,NULL);
                else g3_dialog_finish(-2,NULL);
            }];
            if (field) [alert.window makeFirstResponder:field];
            else if (focus>=0 && (NSUInteger)focus<choices.count) [alert.window makeFirstResponder:alert.buttons[focus]];
        });
    }
}

static unsigned frames, stopAfter, lastVisible;
static _Atomic bool finished;
static unsigned interval = 60;
static uint64_t last;
static unsigned previous;
static uint64_t previousFlips;
#if G3_PLAY_ASPECT || G3_INTERNAL_RASTER_METRICS
@interface G3Screen (PictureTest)
- (BOOL)renderSource:(id<MTLTexture>)source target:(id<MTLTexture>)target drawable:(id<CAMetalDrawable>)drawable
          completion:(void (^)(NSError *))completion retire:(void (^)(void))retire accepted:(BOOL *)accepted error:(NSError **)error;
@end
#endif

#if G3_PLAY_ASPECT
// Exercise the final Metal pass for a live viewport change. Keep the raw
// VideoOut readback used by normal captures and timing checks unchanged.
static id<MTLTexture> pictureOutput(id<MTLTexture> source) {
    G3PlayExtent picture=readbackScreen.playExtent;
    if (source.width==picture.width && source.height==picture.height) return source;
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:picture.width height:picture.height mipmapped:NO];
    desc.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> result=[readbackScreen.device newTextureWithDescriptor:desc];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block NSError *failure=nil;
    if (!result || ![readbackScreen renderSource:source target:result drawable:nil completion:^(NSError *error) {
        failure=error;
        dispatch_semaphore_signal(done);
    } retire:nil accepted:NULL error:NULL] || dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)) || failure)
        return nil;
    return result;
}
#endif
#if G3_PLAY_ASPECT
// Compare a direct drawable with the private MetalFX output from the
// very same input. A comparison runs once per request, outside timing.
void g3_host_check_scale(id<MTL4CommandBuffer> cb,MTL4CommitOptions *options,
                         id<MTL4FXSpatialScaler> fx,id<MTLTexture> output,BOOL generated) {
    static int enabled=-1;
    if (enabled<0) enabled=benchmark && g3RenderFlag("G3_VERIFY_SCALE");
    if (!enabled || unlink(generated ? "check-mid" : "check-real")) return;
    id<MTLTexture> reference=fx.outputTexture;
    const NSUInteger w=output.width,h=output.height,row=(w*4+255)&~255UL;
    id<MTLBuffer> data=[output.device newBufferWithLength:row*h*2 options:MTLResourceStorageModeShared];
    id<MTLResidencySet> set=[output.device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    if (!reference || !data || !set) return;
    [set addAllocation:reference]; [set addAllocation:data]; [set commit];
    [cb useResidencySet:set];
    [fx encodeToCommandBuffer:cb];
    id<MTL4ComputeCommandEncoder> copy=[cb computeCommandEncoder];
    orderedCompute(copy);
    for (unsigned i=0;i<2;++i)
        [copy copyFromTexture:i ? reference : output sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
            sourceSize:MTLSizeMake(w,h,1) toBuffer:data destinationOffset:i*h*row destinationBytesPerRow:row
            destinationBytesPerImage:h*row];
    [copy barrierAfterStages:MTLStageBlit beforeQueueStages:MTLStageAll visibilityOptions:MTL4VisibilityOptionDevice];
    [copy endEncoding];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        (void)set;
        if (feedback.error) return;
        const uint32_t *pixels=data.contents;
        NSUInteger errors=0;
        for (NSUInteger y=0;y<h;++y) for (NSUInteger x=0;x<w;++x) {
            NSUInteger index=y*row/4+x;
            errors+=((pixels[index]^pixels[index+h*row/4])&0xffffff)!=0;
        }
        printf("MetalFX output %s %lux%lu: %lu RGB mismatches of %lu pixels\n",generated ? "mid" : "real",
            (unsigned long)w,(unsigned long)h,(unsigned long)errors,(unsigned long)(w*h));
        NSString *name=generated ? @"display-mid.bgra" : @"display-real.bgra";
        if (row==w*4) [[NSData dataWithBytes:pixels length:h*row] writeToFile:name atomically:YES];
    }];
}

static BOOL savePicture(id<MTLTexture> image,NSString *path) {
    NSUInteger w=image.width,h=image.height;
    NSMutableData *pixels=[NSMutableData dataWithLength:w*h*4];
    if (![readbackScreen readTexture:image region:MTLRegionMake2D(0,0,w,h) bytes:pixels.mutableBytes row:4*w]) return NO;
    NSBitmapImageRep *rgb=[[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:w pixelsHigh:h bitsPerSample:8
        samplesPerPixel:3 hasAlpha:NO isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:w*3 bitsPerPixel:24];
    const uint8_t *src=pixels.bytes;
    uint8_t *dst=rgb.bitmapData;
    for (NSUInteger k=0;k<w*h;k++) for (unsigned c=0;c<3;c++) dst[k*3+c]=src[k*4+2-c];
    return [[rgb representationUsingType:NSBitmapImageFileTypePNG properties:@{}] writeToFile:path atomically:YES];
}
// "snapgen" saves the next generated picture and the real one that follows it.
static void saveRaw(id<MTLTexture> image,unsigned texel,NSString *path) {
    NSMutableData *raw=[NSMutableData dataWithLength:image.width*image.height*texel];
    if (raw.length && [readbackScreen readTexture:image region:MTLRegionMake2D(0,0,image.width,image.height) bytes:raw.mutableBytes row:image.width*texel])
        [raw writeToFile:path atomically:YES];
}
// "snapseq" keeps five pictures in a row with their motion.
void g3_host_captured(id<MTLTexture> picture,id<MTLTexture> motion,id<MTLTexture> depth,uint64_t ticket,uint64_t frame) {
    static unsigned left,run;
    if (!benchmark) return;
    // A single, uncompressed sample can verify the scene in a long replay
    // without blocking the VideoOut thread on a PNG encoder.
    if (!unlink("snapraw"))
        saveRaw(picture,4,[NSString stringWithFormat:@"raw-%llu-%lux%lu.bgra",ticket,
            (unsigned long)picture.width,(unsigned long)picture.height]);
    if (!left && !unlink("snapseq")) { left=5; ++run; }
    if (!left) return;
    --left;
    NSString *name=[NSString stringWithFormat:@"seq-%02u-%u-t%llu-f%llu",run,5-left,ticket,frame];
    saveRaw(picture,4,[name stringByAppendingString:@".bgra"]);
    if (motion) saveRaw(motion,4,[name stringByAppendingString:@".rg16f"]);
    if (depth) saveRaw(depth,4,[name stringByAppendingString:@".r32f"]);
}
void g3_host_generated(id<MTLTexture> generated,id<MTLTexture> next,id<MTLTexture> before,id<MTLTexture> motion,id<MTLTexture> depth) {
    static unsigned count;
    if (!benchmark || unlink("snapgen")) return;
    ++count;
    if (motion) saveRaw(motion,4,[NSString stringWithFormat:@"gen-%02u-mouvement.rg16f",count]);
    if (depth) saveRaw(depth,4,[NSString stringWithFormat:@"gen-%02u-profondeur.r32f",count]);
    if (before) savePicture(before,[NSString stringWithFormat:@"gen-%02u-avant.png",count]);
    savePicture(generated,[NSString stringWithFormat:@"gen-%02u-generee.png",count]);
    savePicture(next,[NSString stringWithFormat:@"gen-%02u-vraie.png",count]);
}
#endif
static void snapshot(id<MTLTexture> image) {
#if G3_PLAY_ASPECT
    // Prefer the scene-sized picture that the window really shows.
    id<MTLTexture> shown=readbackScreen.displayedPicture;
    image=shown.width>image.width ? shown : pictureOutput(image);
    if (!image) { gow3_ios_post_stop("Metal picture capture failed"); return; }
#endif
    NSUInteger w = image.width, h = image.height;
    NSMutableData *pixels = [NSMutableData dataWithLength:w*h*4];
    if (![readbackScreen readTexture:image region:MTLRegionMake2D(0,0,w,h)
                     bytes:pixels.mutableBytes row:4*w]) {
        gow3_ios_post_stop("Mac snapshot pixel readback failed");
        return;
    }
    const uint8_t *src = pixels.bytes;
    NSBitmapImageRep *rgb = [[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL
            pixelsWide:w pixelsHigh:h bitsPerSample:8 samplesPerPixel:3 hasAlpha:NO isPlanar:NO
            colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:w*3 bitsPerPixel:24];
    uint8_t *dst = rgb.bitmapData;
    unsigned lo=255,hi=0;
    for (NSUInteger k=0;k<w*h;k++) {
        lo=MIN(lo,src[4*k+2]); hi=MAX(hi,src[4*k+2]);
        for (unsigned c=0;c<3;c++) dst[k*3+c]=src[k*4+2-c];
    }
    NSData *png = [rgb representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
    NSString *path = [NSString stringWithFormat:@"frame-%06u.png",frames];
    if (!png || ![png writeToFile:path atomically:YES]) gow3_ios_post_stop("GPU snapshot write failed");
    if (hi-lo>32) lastVisible=frames;
    printf("Metal 4 output %u %lux%lu red=%u..%u\n",frames,w,h,lo,hi);
}

// Touchpad click or F9: keep this moment in the session report. The pixels are
// copied here, the PNG is written on another thread.
static void saveMoment(id<MTLTexture> image) {
    const char *folder=getenv("G3_REPORT_DIR");
    if (!folder) return;
#if G3_PLAY_ASPECT
    id<MTLTexture> shown=readbackScreen.displayedPicture;
    image=shown.width>image.width ? shown : pictureOutput(image);
#endif
    if (!image) return;
    const NSUInteger w=image.width,h=image.height;
    NSMutableData *pixels=[NSMutableData dataWithLength:w*h*4];
    if (![readbackScreen readTexture:image region:MTLRegionMake2D(0,0,w,h) bytes:pixels.mutableBytes row:4*w]) return;
    const unsigned frame=frames;
    printf("Moment kept at frame %u\n",frame);
    NSString *directory=@(folder);
    dispatch_async(dispatch_get_global_queue(QOS_CLASS_UTILITY,0),^{ @autoreleasepool {
        CGDataProviderRef data=CGDataProviderCreateWithCFData((CFDataRef)pixels);
        CGColorSpaceRef rgb=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGImageRef picture=data && rgb ? CGImageCreate(w,h,8,32,4*w,rgb,
            (CGBitmapInfo)kCGImageAlphaNoneSkipFirst|kCGBitmapByteOrder32Little,data,NULL,false,kCGRenderingIntentDefault) : NULL;
        if (picture) {
            NSDateFormatter *clock=[NSDateFormatter new];
            clock.locale=[NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"];
            clock.dateFormat=@"HH'h'mm'm'ss";
            NSString *name=[NSString stringWithFormat:@"capture-%@-image%u.png",[clock stringFromDate:NSDate.date],frame];
            NSData *png=[[[NSBitmapImageRep alloc] initWithCGImage:picture] representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
            const BOOL saved=[png writeToFile:[directory stringByAppendingPathComponent:name] atomically:YES];
            CGImageRelease(picture);
            dispatch_async(dispatch_get_main_queue(),^{ if (saved) [[NSSound soundNamed:@"Tink"] play]; else NSBeep(); });
        }
        if (rgb) CGColorSpaceRelease(rgb);
        if (data) CGDataProviderRelease(data);
    }});
}

// The callback's arrival window and the drawable's presentation time are
// distinct. A zero time is deliberately not counted as a displayed frame.
void g3_host_presented(double when) {
    if (!interactive) return;
    if (benchmark) {
        printf("Mac presentation at %u: %.9f\n",atomic_load(&currentOutput),when);
        return;
    }
    if (!(when>0) || !isfinite(when)) return;
    // The Mac feedback queue is serial, but drawable callbacks may arrive
    // on other threads. Keep positive presentation time and guest draw
    // counts separate. No pixel readback is needed during interactive play.
    @synchronized([G3HostView class]) {
        static double first, latest;
        static uint64_t previousDraws;
        static unsigned shown;
        if (!shown) { first=latest=when; previousDraws=atomic_load(&hostDraws); }
        first=fmin(first,when);
        latest=fmax(latest,when);
        ++shown;
        double elapsed=latest-first;
        if (elapsed<1) return;
        double displayRate=(shown-1)/elapsed;
        double drawRate=(atomic_load(&hostDraws)-previousDraws)/elapsed;
        shown=0;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (!atomic_load(&windowClosed))
                interactiveWindow.title=[NSString stringWithFormat:@"God of War III · Metal 4    jeu %.0f images/s    écran %.0f images/s",
                                         drawRate,displayRate];
        });
    }
}

void g3_host_video_closed(void) {
    if (interactive && !benchmark) atomic_store_explicit(&hostVideoOutSize,0,memory_order_relaxed);
}

#if G3_INTERNAL_RASTER_METRICS
static void rasterProofOutput(id<MTLTexture> source,unsigned frame) {
    const char *setting=getenv("G3_PROOF_OUTPUT_WIDTH");
    if(!setting || (frame!=30 && frame!=300)) return;
    unsigned w=(unsigned)atoi(setting),h=w*9/16;
    if(w!=1280 && w!=960) return;
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
      width:w height:h mipmapped:NO];
    desc.usage=MTLTextureUsageRenderTarget;
    id<MTLTexture> texture=[readbackScreen.device newTextureWithDescriptor:desc];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block NSError *failure=nil;
    BOOL started=[readbackScreen renderSource:source target:texture drawable:nil completion:^(NSError *error){
        failure=error;
        dispatch_semaphore_signal(done);
    } retire:nil accepted:NULL error:NULL];
    BOOL ok=started && !dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,3*NSEC_PER_SEC)) && !failure;
    printf("raster-proof final-offscreen frame=%u input=%lux%lu target=%lux%lu ok=%u\n",
           frame,source.width,source.height,texture.width,texture.height,(unsigned)ok);
}
#endif

#if G3_AIR_CAPTURE_FIT43
#include "AirFit43Pixels.h"
#endif
#if G3_AIR_CAPTURE_FIT43
#if G3_AIR_GAIA_HEADLESS
#if G3_AIR_NATIVE_STOCK_FLOW
#if !G3_AIR_CHECKPOINT_READ || !G3_AIR_CAPTURE_FIT43
#error native Gaia host must include the actual stock LOAD controls and read witness
#endif
#include "../packaging/ios/AirNativeWorldProfile.h"
#endif
static BOOL airGaiaHeadlessEnabled(void) {
    const char *mode=getenv("G3_AIR_GAIA_HEADLESS");
    return mode && !strcmp(mode,"exact-isolated-autosave-dialog-once") && !interactive && benchmark;
}
static BOOL airGaiaFrameRow(id<MTLTexture> image,size_t *row) {
#if G3_AIR_NATIVE_STOCK_FLOW
    return g3AirNativeWorldScanoutRow(g3AirNativeWorldProfile(G3_AIR_WIDE_WIDTH,G3_AIR_WIDE_HEIGHT),
                                     (unsigned)image.width,(unsigned)image.height,row);
#else
    if (image.width!=1280 || image.height!=720) return NO;
    *row=1280*4;
    return YES;
#endif
}
static BOOL airGaiaWriteRealFrame(id<MTLTexture> image,NSString *where,size_t row,BOOL final) {
    NSUInteger w=image.width,h=image.height;
    NSMutableData *pixels=[NSMutableData dataWithLength:row*h];
    if (!pixels || ![readbackScreen readTexture:image region:MTLRegionMake2D(0,0,w,h)
                           bytes:pixels.mutableBytes row:row]) return NO;
    NSBitmapImageRep *rgb=[[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:w pixelsHigh:h
            bitsPerSample:8 samplesPerPixel:3 hasAlpha:NO isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace
            bytesPerRow:w*3 bitsPerPixel:24];
    const uint8_t *src=pixels.bytes; uint8_t *dst=rgb.bitmapData;
    unsigned nonblack[4]={0};
    if(dst) for (NSUInteger y=0;y<h;y++) for (NSUInteger x=0;x<w;x++) {
        const uint8_t *p=src+y*row+x*4;
        for (unsigned c=0;c<3;c++) dst[(y*w+x)*3+c]=p[2-c];
        if (final && (p[0]|p[1]|p[2])) {
            nonblack[0]+=y<8; nonblack[1]+=y>=h-8;
            nonblack[2]+=x<8; nonblack[3]+=x>=w-8;
        }
    }
    if(final && !(nonblack[0]&&nonblack[1]&&nonblack[2]&&nonblack[3])) return NO;
    NSData *png=dst?[rgb representationUsingType:NSBitmapImageFileTypePNG properties:@{}]:nil;
    return png && [png writeToFile:where options:NSDataWritingWithoutOverwriting error:nil];
}
static void airGaiaObserveFrame(id<MTLTexture> image,int rendered) {
    static unsigned sampled;
    size_t row=0;
    if(!airGaiaHeadlessEnabled() || !rendered || sampled>=8 ||
       !airGaiaFrameRow(image,&row) || unlink("gaia-menu-picture.request"))return;
    NSString *where=[NSString stringWithFormat:@"gaia-observe-%02u.png",++sampled];
    if (!airGaiaWriteRealFrame(image,where,row,NO)) { gow3_ios_post_stop("Gaia preview readback failed"); return; }
    fprintf(stderr,"AIR_GAIA_PREVIEW id=%u frame=%u diagnostic_only=1\n",sampled,frames);
}
#if G3_AIR_NATIVE_STOCK_FLOW
#if G3_AIR_NATIVE_VERTPLUS_COMPOSITE
static atomic_bool airVertPlusWorld;
bool g3AirNativeVertPlusWorldAuthorized(void) {
    return atomic_load_explicit(&airVertPlusWorld,memory_order_acquire);
}
static void airGaiaArmVertPlusWorld(id<MTLTexture> image,int rendered) {
    if (!airGaiaHeadlessEnabled() || !rendered || !g3AirCheckpointPayloadRead() ||
        image.width!=1280 || image.height!=960 || unlink("gaia-vertplus-world.request")) return;
    atomic_store_explicit(&airVertPlusWorld,true,memory_order_release);
    fprintf(stderr,"AIR_NATIVE_VERTPLUS_WORLD verified_trigger=1\n");
}
#endif
static BOOL airGaiaCaptureNative(id<MTLTexture> image,int rendered) {
    static unsigned anchor;
    static BOOL sent;
    size_t row=0;
    if (!airGaiaHeadlessEnabled() || sent || !g3AirCheckpointPayloadRead()) return NO;
    if (!anchor) anchor=frames;
    // Only a visually reviewed real World preview may request the final still.
    if (!rendered || frames-anchor<60 || !airGaiaFrameRow(image,&row) ||
        unlink("gaia-fit43-after-scene.request")) return NO;
    sent=YES;
    const BOOL ok=airGaiaWriteRealFrame(image,@"gow3-gaia-native.png",row,YES);
    if (ok)fprintf(stderr,"AIR_NATIVE_GAIA_PNG frame=%u anchor=%u w=%lu h=%lu readback_row=%zu stock_scanout=1 visual_review_required=1\n",
        frames,anchor,(unsigned long)image.width,(unsigned long)image.height,row);
    gow3_ios_post_stop(ok ? "End of bounded native Gaia run" : "Native Gaia scanout failed full-edge capture");
    return YES;
}
#endif

#endif
static __attribute__((unused)) BOOL airCaptureFit43(id<MTLTexture> image,int rendered) {
    static BOOL attempted;
    const char *opt=getenv("G3_AIR_CAPTURE_FIT43");
    const BOOL engine=opt && !strcmp(opt,"one-verified-engine-scene-fit");
#if G3_AIR_CHECKPOINT_READ
#if G3_AIR_GAIA_HEADLESS
    const BOOL headless=airGaiaHeadlessEnabled();
#else
    const BOOL headless=NO;
#endif
    const BOOL gaia=headless || (airGaiaManual && interactive && !benchmark);
#else
    const BOOL gaia=NO;
#endif
    unsigned anchor=0;
    static G3Fit43Search gaiaSearch;
    if(gaia) {
#if G3_AIR_CHECKPOINT_READ
        static unsigned loadFrame;
        if(!g3AirCheckpointPayloadRead())return NO;
        if(!loadFrame)loadFrame=frames;
        if(attempted || !rendered || frames-loadFrame<60)return NO;
        BOOL triggered=gaiaSearch.count?NO:headless ? !unlink("gaia-fit43-after-scene.request") :
                                                     atomic_exchange(&airGaiaShot,false);
        if (!g3Fit43Sample(&gaiaSearch,frames,rendered,triggered))return NO;
        anchor=loadFrame;
#endif
    } else {
        if (!engine && (!opt || strcmp(opt,"one-confirmed-first-battle-fit"))) return NO;
        if (attempted || !rendered || interactive || !benchmark) return NO;
    FILE *f=fopen(engine?"g3-air-engine-scene-anchor.txt":"g3-shadow-battle-anchor.txt","r");
    if (!f) return NO;
    char nl=0;
    const BOOL exact=fscanf(f,"%u%c",&anchor,&nl)==2 && nl=='\n' && fgetc(f)==EOF;
    fclose(f);
    if (!exact || anchor<(engine?1500:1900) || frames<anchor || frames-anchor<(engine?8:60) || frames-anchor>240) return NO;
    }
    NSError *error=nil;
    NSData *pixels=[readbackScreen airCaptureStockFit43:image error:&error];
    // One F8 authorizes a bounded search through fresh game frames, not
    // repeated output files. Only a verified-fit but dim image can retry.
    if (gaia && !pixels && [error.domain isEqualToString:@G3_FIT43_PIXEL_ERROR] &&
        g3Fit43Defer(&gaiaSearch,(G3Fit43Pixels)error.code)) {
        fprintf(stderr,"AIR_GAIA_DIM_DEFER frame=%u sample=%u\n",frames,gaiaSearch.count);
        return NO;
    }
    attempted=YES;
    if (!pixels || pixels.length!=1024*768*4 || access("gow3-first-battle-fit-4x3.png",F_OK)==0) {
        gow3_ios_post_stop("Air stock 4:3 capture rejected");
        return YES;
    }
    NSBitmapImageRep *rgb=[[NSBitmapImageRep alloc] initWithBitmapDataPlanes:NULL pixelsWide:1024 pixelsHigh:768
         bitsPerSample:8 samplesPerPixel:3 hasAlpha:NO isPlanar:NO colorSpaceName:NSDeviceRGBColorSpace bytesPerRow:3072 bitsPerPixel:24];
    const uint8_t *src=pixels.bytes; uint8_t *dst=rgb.bitmapData;
    if (dst) for (size_t i=0;i<1024*768;i++) for (unsigned c=0;c<3;c++)dst[3*i+c]=src[4*i+2-c];
    NSData *png=dst?[rgb representationUsingType:NSBitmapImageFileTypePNG properties:@{}]:nil;
    if (!png || ![png writeToFile:@"gow3-first-battle-fit-4x3.png" options:NSDataWritingWithoutOverwriting error:&error]) {
        gow3_ios_post_stop("Air stock 4:3 capture write failed");
        return YES;
    }
    fprintf(stderr,"AIR_FIT43_PNG source_frame=%u %s_anchor=%u exact_fit=1\n",frames,gaia?"gaia_load":engine?"engine":"battle",anchor);
    gow3_ios_post_stop("End of bounded run");
    return YES;
}
#endif
#if G3_PLAY_ASPECT
static BOOL hostSceneRequest(const char *path) {
    FILE *request=fopen(path,"r");
    if (!request) return NO;
    char input[32]={};
    size_t length=fread(input,1,sizeof(input),request);
    BOOL ok=feof(request);
    if (fclose(request) || !ok) return NO;
    if (length && input[length-1]=='\n') input[--length]=0;
    if (!length || length!=strlen(input) || unlink(path)) return NO;
    G3HostScene next=hostScene;
    CGSize view=readbackScreen.playViewport;
    if (!strcmp(path,"picture-size")) {
        G3PlayExtent size;
        if (!g3ParseScene(input,&size)) return NO;
        view=CGSizeMake(size.width,size.height);
    } else if (!strcmp(path,"scene-dynamic")) {
        if (strcmp(input,"0") && strcmp(input,"1")) return NO;
        next.adaptive=input[0]=='1';
    } else if (!parseHostScene(input,&next)) return NO;
    if (!changeScene(readbackScreen,view,next)) return NO;
    G3PlayExtent limit=readbackScreen.requestedSceneSize;
    printf("Play %s=%s limit=%ux%u dynamic=%d\n",path,input,limit.width,limit.height,next.adaptive);
    return YES;
}
#endif

void g3_host_frame(id<MTLTexture> image,int rendered) {
    // Volatile benchmark evidence only. Emit after the bounded run, not
    // during timing. The ring covers the whole selected 720-output window.
    // Keep the opening and a full ten-minute 60 Hz combat window.
    enum { PaceSamples=65536 };
    static struct { unsigned frame; uint64_t ns; bool fresh, pixelChanged; } pace[PaceSamples];
    static uint64_t precedingOutput;
    if (rendered) {
        ++gameFrames;
#if G3_INTERNAL_RASTER_METRICS
        rasterProofOutput(image,gameFrames);
#endif
    }
    ++frames;
#if G3_PLAY_ASPECT
    if (!interactive) {
        const char *path=!access("picture-size",F_OK) ? "picture-size" :
                         !access("scene-size",F_OK) ? "scene-size" :
                         !access("scene-dynamic",F_OK) ? "scene-dynamic" : NULL;
        if (path && !hostSceneRequest(path)) gow3_ios_post_stop("Invalid or rejected picture or scene request");
    }
#endif
#if G3_AIR_NATIVE_UI_TRACE && G3_AIR_GAIA_HEADLESS
    extern void g3AirNativeUiTraceFrame(unsigned,bool);
    if (airGaiaHeadlessEnabled())
        g3AirNativeUiTraceFrame(frames,rendered && !unlink("gaia-ui-trace.request"));
#endif
#if G3_AIR_CAPTURE_FIT43
#if G3_AIR_GAIA_HEADLESS
    airGaiaObserveFrame(image,rendered);
#endif
#if G3_AIR_NATIVE_STOCK_FLOW
#if G3_AIR_NATIVE_VERTPLUS_COMPOSITE
    airGaiaArmVertPlusWorld(image,rendered);
#endif
    if (airGaiaCaptureNative(image,rendered)) return;
#else
    if (airCaptureFit43(image,rendered)) return;
#endif
#endif
    static unsigned duration;
    if (interactive) {
        atomic_store(&currentOutput,frames);
        if (!benchmark && rendered) {
            // Screen has verified that this scanout copy and the game target
            // have identical dimensions. AppKit's output drawable may differ.
            uint64_t size=g3VideoOutSize((uint32_t)image.width,(uint32_t)image.height);
#if G3_PLAY_ASPECT
            size=g3PackScene(readbackScreen.currentSceneSize);
#endif
            atomic_store_explicit(&hostVideoOutSize,size,memory_order_relaxed);
        }
        atomic_store(&hostDraws,gameFrames);
    }
    G3BenchPad pad={0,1,128,128,128,128};
    int fields=0;
    // Optional frame-indexed replay. Input never depends on shell sleeps
    // or the speed of the previous run. Use the same pad path as manual tests.
    static FILE *sequence;
    static unsigned next;
    if (benchmark && frames==1 && !benchPadSocket) sequence=fopen("pad-sequence.txt","r");
    if (sequence) {
        if (!next && fscanf(sequence,"%u",&next)!=1) {
            fclose(sequence);
            sequence=NULL;
        } else if (frames>=next) {
            fields=fscanf(sequence,"%x %u %u %u %u %u",&pad.buttons,&pad.hold,&pad.lx,&pad.ly,&pad.rx,&pad.ry);
            if (fields!=6 || frames!=next) gow3_ios_post_stop("Invalid benchmark pad sequence");
            next=0;
        }
    } else if (benchPadSocket) {
        fields=g3ReadBenchPad(STDIN_FILENO,&pad);
        if (fields<0) {
            perror("benchmark pad input");
            exit(2);
        }
    } else if (!interactive || benchmark) {
        FILE *f=fopen("pad.txt","r");
        if (f) {
            fields=fscanf(f,"%x %u %u %u %u %u",&pad.buttons,&pad.hold,&pad.lx,&pad.ly,&pad.rx,&pad.ry);
            fclose(f);
            unlink("pad.txt");
            if (fields<1) fields=-1;
        }
    }
    if (fields) {
        if (fields>0 && pad.lx<256 && pad.ly<256 && pad.rx<256 && pad.ry<256) {
            duration=MAX(1,pad.hold);
            printf("Pad at frame %u: buttons=%x left=%u,%u hold=%u\n",frames,pad.buttons,pad.lx,pad.ly,duration);
            g3_set_pad(pad.buttons,pad.lx,pad.ly,pad.rx,pad.ry);
        }
    } else if (duration && !--duration) g3_set_pad(0,128,128,128,128);
    uint64_t changedBefore=changed;
    // G3_NO_COMPARE=1 : garde le pilotage par script sans relire ni comparer chaque image.
    static int noCompare=-1; if (noCompare<0) noCompare=getenv("G3_NO_COMPARE")!=NULL;
    if (benchmark && !noCompare) compareOutput(image,rendered);
    uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    if (benchmark) {
        if (precedingOutput) {
            pace[frames%PaceSamples] = (__typeof__(pace[0])){
                frames,now-precedingOutput,rendered!=0,changed!=changedBefore};
        }
        precedingOutput=now;
    }
    if (!last || (benchmark ? frames%60==0 : now-last>=5000000000ull)) {
        uint64_t flips = gameFrames;
#if G3_PLAY_ASPECT
        static uint64_t previousGenerated;
        uint64_t generated=readbackScreen.generatedPresented;
        if (last && readbackScreen.frameGeneration)
            printf("Host frame %u: rendered %.2f FPS, Metal output %.2f/s, generated shown %.2f/s\n",
                   frames,(flips-previousFlips)*1e9/(now-last),(frames-previous)*1e9/(now-last),
                   (generated-previousGenerated)*1e9/(now-last));
        else
#endif
        if (last) printf("Host frame %u: rendered %.2f FPS, Metal output %.2f/s, generated 0\n",
                         frames,(flips-previousFlips)*1e9/(now-last),(frames-previous)*1e9/(now-last));
        if (last && benchmark) {
            printf("Mac pixel check at %u: %llu different, %u outputs, %.3f FPS distinct, %.3f ms readback per output\n",
                frames,changed-previousChanged,frames-previous,(changed-previousChanged)*1e9/(now-last),
                compareNS/(1e6*(frames-previous)));
            printf("Mac raw outputs at %u: %llu new, %u total, %llu ns, 0 generated\n",
                frames,(unsigned long long)(flips-previousFlips),frames-previous,(unsigned long long)(now-last));
        }
#if G3_PLAY_ASPECT
        previousGenerated=generated;
#endif
        previousChanged=changed;
        compareNS=0;
        last=now; previous=frames; previousFlips=flips;
    }
#if G3_PLAY_ASPECT
    if (!interactive && atomic_load_explicit(&g3TraceActive,memory_order_relaxed) && !unlink("trace-textures"))
        g3TraceRequest();
#endif
    if ((!interactive && !benchmark && (frames==1 || frames==stopAfter || (interval && !(frames%interval)))) || !unlink("snapshot"))
        snapshot(image);
    if (interactive && !benchmark) {
        extern bool g3_pad_touchpad_clicked(void);
        const bool clicked=g3_pad_touchpad_clicked();
        // A file named "moment" asks for the same picture from a script.
        const bool asked=!(frames%30) && !unlink("moment");
        if (clicked | asked | atomic_exchange(&keepMoment,false)) saveMoment(image);
    }
    if ((stopAfter && frames>=stopAfter) || !unlink("finish")) {
        if (benchmark && !finished) {
            unsigned first=frames>=PaceSamples ? frames-PaceSamples+1 : 2;
            for (unsigned i=first;i<=frames;++i) {
                const __typeof__(pace[0]) sample=pace[i%PaceSamples];
                if (sample.frame==i)
                    printf("Mac exact output %u: %llu ns, drawn=%u, changed=%u, generated=0\n",
                           i,(unsigned long long)sample.ns,(unsigned)sample.fresh,(unsigned)sample.pixelChanged);
            }
        }
        finished=true;
        gow3_ios_post_stop("End of bounded run");
    }
}

static int reportRun(int code,G3BootReport report,NSDictionary *pins) {
    char shaderReport[512]; g3_render_shader_report(shaderReport,sizeof(shaderReport));
    if (shaderReport[0]) fprintf(stderr,"Metal 4 shader/resource failure:%s\n",shaderReport);
    printf("Mobile result=%d modules=%llu functions=%llu flips=%llu pending=%s error=%s\n",
           code,report.modules,report.functions,report.flips,report.missing,report.error);
    printf("New game frames=%llu last non-flat sample=%u\n",gameFrames,lastVisible);
    if (interactive && atomic_load(&windowClosed) &&
        (!strcmp(report.missing,"Mac window closed") || !strcmp(report.error,"Mac window closed"))) return 1;
    return finished && report.modules==2 && report.functions==[pins[@"functions"] unsignedLongLongValue] &&
           report.flips && !strcmp(report.missing,"End of bounded run") &&
           (interactive || frames<1000 || (gameFrames*10>=frames*9 && (benchmark ? changed>0 : lastVisible>=700)));
}

#if G3_PLAY_ASPECT
// The adaptive budget check needs the actual launch aspect ratio.
static BOOL configureScene(G3Screen *screen) {
    const char *scene=getenv("G3_SCENE_SIZE");
    const char *dynamic=getenv("G3_SCENE_DYNAMIC");
    if (scene && !strcmp(scene,"auto60")) hostScene.adaptive=YES;
    else if (scene && !parseHostScene(scene,&hostScene)) return NO;
    if (dynamic && strcmp(dynamic,"0") && strcmp(dynamic,"1")) return NO;
    if (dynamic) hostScene.adaptive=dynamic[0]=='1';
    return changeScene(screen,screen.playViewport,hostScene);
}
#endif

// The guest thread observes the same publication barrier as iPhone. Keep
// AppKit responsive during a cold build, including close/cancel requests.
static void waitForPipelines(G3Screen *screen,G3HostWindow *host) {
    __block NSProgressIndicator *bar=nil;
    __block NSString *original=nil;
    [screen observeStartupWarmup:^(NSUInteger done,NSUInteger total,NSUInteger failed) {
        if (total) fprintf(stderr,"g3-pso-startup %lu/%lu failed=%lu\n",
            (unsigned long)done,(unsigned long)total,(unsigned long)failed);
        if (!host || (total && done==total)) return;
        dispatch_async(dispatch_get_main_queue(),^{
            if (atomic_load(&windowClosed)) return;
            if (!bar) {
                original=host.window.title;
                bar=[[NSProgressIndicator alloc] initWithFrame:NSZeroRect];
                bar.translatesAutoresizingMaskIntoConstraints=NO;
                [host.view addSubview:bar];
                [NSLayoutConstraint activateConstraints:@[
                    [bar.centerXAnchor constraintEqualToAnchor:host.view.centerXAnchor],
                    [bar.centerYAnchor constraintEqualToAnchor:host.view.centerYAnchor],
                    [bar.widthAnchor constraintEqualToAnchor:host.view.widthAnchor multiplier:.5]]];
            }
            bar.indeterminate=!total;
            if (total) {
                [bar stopAnimation:nil];
                bar.maxValue=total;
                bar.doubleValue=done;
                host.window.title=[NSString stringWithFormat:@"Préparation des effets  %lu / %lu",
                    (unsigned long)done,(unsigned long)total];
            } else {
                host.window.title=@"Vérification des effets";
                [bar startAnimation:nil];
            }
        });
    }];
    if (host) dispatch_async(dispatch_get_main_queue(),^{
        host.preparing=nil;
        [bar removeFromSuperview];
        if (original) host.window.title=original;
    });
}

// AppKit and MTKView stay on the main thread; the guest entry point must not
// block that run loop. The callback is delivered on main after a VideoOut flip.
static int runWindow(G3Screen *screen,NSDictionary *pins,const char **argv) {
    NSRunningApplication *previous=NSWorkspace.sharedWorkspace.frontmostApplication;
    NSApplication *app=[NSApplication sharedApplication];
    // Measurements can run in a corner while the desktop stays in use: full size,
    // mostly past the screen edge, and never taking the keyboard.
    const char *cornerSetting=getenv("G3_WINDOW_CORNER");
    const BOOL corner=benchmark && cornerSetting && !strcmp(cornerSetting,"1");
    [app setActivationPolicy:corner ? NSApplicationActivationPolicyAccessory : NSApplicationActivationPolicyRegular];
    G3HostWindow *host=[G3HostWindow new];
    NSRect bounds=NSMakeRect(0,0,1280,720);
#if G3_PLAY_ASPECT
    NSSize desktop=NSScreen.mainScreen.frame.size;
    if (desktop.width<=0 || desktop.height<=0) return 5;
    const CGFloat scale=MIN(1,MIN(1280/desktop.width,900/desktop.height));
    bounds.size=NSMakeSize(round(desktop.width*scale),round(desktop.height*scale));
    // The logical projection rounds to four pixels. At native output a
    // one-point mismatch forces a second full-screen resample after MetalFX.
    // Grow the initial window by at most two points, never shrink or crop it.
    const BOOL spatialPair=screen.frameGeneration && screen.upscaleMode==G3UpscaleSpatial;
    const char *output=getenv("G3_OUTPUT_HEIGHT");
    if (spatialPair && output && !strcmp(output,"0")) {
        G3PlayExtent logical=g3PlayExtent(720,bounds.size.width,bounds.size.height);
        if (logical.width>=bounds.size.width && logical.width<=bounds.size.width+2 &&
            logical.height>=bounds.size.height && logical.height<=bounds.size.height+2)
            bounds.size=CGSizeMake(logical.width,logical.height);
    }
    screen.playViewport=bounds.size;
    if (!configureScene(screen)) return 2;
#endif
    host.window=[[(corner ? G3CornerWindow.class : NSWindow.class) alloc] initWithContentRect:bounds
        styleMask:NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable|NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    host.view=[[G3HostView alloc] initWithFrame:bounds device:screen.device];
    if (!host.window || !host.view) return 5;
    host.window.title=@"God of War III — Metal 4";
#if G3_AIR_CHECKPOINT_READ
    if(airGaiaManual)host.window.title=@"God of War III — Isolated Gaia Test";
#endif
    host.preparing=screen;
    host.window.delegate=host;
    host.window.contentView=host.view;
    host.window.releasedWhenClosed=NO;
    host.view.colorPixelFormat=MTLPixelFormatBGRA8Unorm;
#if G3_PLAY_ASPECT
    if (spatialPair && g3RenderSwitch("G3_DIRECT_SCALE",true)) {
        // The window shows opaque VideoOut RGB, just like g3_screen_fragment.
        host.view.framebufferOnly=NO;
        host.view.layer.opaque=YES;
    }
#endif
    host.view.enableSetNeedsDisplay=YES;
    host.view.paused=YES;
    host.view.autoResizeDrawable=YES;
    screen.showVideo=YES;
    interactiveWindow=host.window;
    app.delegate=host;
    __weak G3HostView *weakView=host.view;
    __weak G3Screen *weakScreen=screen;
    if (!benchmark) {
        G3FPSHUD *hud=[[G3FPSHUD alloc] initWithSample:^G3HUDFrame {
            return (G3HUDFrame){.count=atomic_load_explicit(&hostDraws,memory_order_acquire),
                                .size=atomic_load_explicit(&hostVideoOutSize,memory_order_relaxed)};
        }];
        host.view.fpsHUD=hud;
        G3FPSLabel *label=hud.label;
        label.translatesAutoresizingMaskIntoConstraints=NO;
        [host.view addSubview:label];
        NSLayoutConstraint *preferredWidth=[label.widthAnchor constraintEqualToConstant:G3FPSHUDWidth];
        preferredWidth.priority=NSLayoutPriorityDefaultHigh;
        [NSLayoutConstraint activateConstraints:@[
            [label.leadingAnchor constraintEqualToAnchor:host.view.safeAreaLayoutGuide.leadingAnchor constant:8],
            [label.topAnchor constraintEqualToAnchor:host.view.safeAreaLayoutGuide.topAnchor constant:8],
            [label.trailingAnchor constraintLessThanOrEqualToAnchor:host.view.safeAreaLayoutGuide.trailingAnchor constant:-8],
            preferredWidth, [label.heightAnchor constraintEqualToConstant:G3FPSHUDHeight]]];
        const char *setting=getenv("G3_FPS_HUD");
        [hud setVisible:!setting || strcmp(setting,"0")!=0];
    }
    screen.frameAvailable=^(BOOL textured) {
        (void)textured;
        G3HostView *view=weakView;
        G3Screen *display=weakScreen;
        if (!view || !display || !view.window.isVisible) return;
        // Before the first flip there is no VideoOut texture to present.
        if (!view.delegate) view.delegate=display;
#if G3_PLAY_ASPECT
        if (display.frameGeneration && [display requestFrameGeneration:view]) return;
#endif
        [view setNeedsDisplay:YES];
    };
    // Open on the desktop in use. A window on another one counts as hidden.
    host.window.collectionBehavior=NSWindowCollectionBehaviorMoveToActiveSpace|NSWindowCollectionBehaviorFullScreenPrimary;
    [host.window center];
    if (corner) {
        const NSRect desk=NSScreen.mainScreen.frame;
        [host.window setFrameTopLeftPoint:NSMakePoint(NSMaxX(desk)-280,NSMinY(desk)+230)];
    }
    if (benchmark) {
        // A covered window stops frame generation and falsifies a measurement.
        host.window.level=NSFloatingWindowLevel;
        if (corner) [host.window orderFrontRegardless];
        else [host.window orderFront:nil];
        NSNumber *screenID=host.window.screen.deviceDescription[@"NSScreenNumber"];
        CGDisplayModeRef mode=screenID ? CGDisplayCopyDisplayMode(screenID.unsignedIntValue) : NULL;
        printf("G3 texuse window visible=%d display=%u refresh_hz=%.3f\n",
               host.window.isVisible,screenID.unsignedIntValue,mode ? CGDisplayModeGetRefreshRate(mode) : 0);
        if (mode) CGDisplayModeRelease(mode);
    }
    else [host.window makeKeyAndOrderFront:nil];
    [host.window makeFirstResponder:host.view];
    if (!benchmark) [app activate];
    const char *full=getenv("G3_FULLSCREEN");
    if (!benchmark && full && !strcmp(full,"1")) [host.window toggleFullScreen:nil];
    // AppKit can still bring a program started from a shell to the front.
    if (corner && previous && ![previous isEqual:NSRunningApplication.currentApplication]) {
        __block id token=[NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidBecomeActiveNotification
            object:app queue:NSOperationQueue.mainQueue usingBlock:^(NSNotification *note) {
                (void)note;
                if (token) [NSNotificationCenter.defaultCenter removeObserver:token];
                token=nil; // once: a later click is the player's choice
                [app yieldActivationToApplication:previous];
                [previous activateFromApplication:NSRunningApplication.currentApplication options:0];
            }];
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC),dispatch_get_main_queue(),^{
            if (token) [NSNotificationCenter.defaultCenter removeObserver:token];
            token=nil;
        });
    }
    puts("Mac controls: WASD left stick; arrows D-pad; I/J/K/L triangle/square/cross/circle; Q/E L1/R1; U/O L2/R2; Z/X L3/R3; Return or Escape Options; Tab touchpad; keypad 8/2/4/6 right stick; F toggles FPS HUD; Cmd-R changes scene size; Cmd-W closes.");
#if G3_PLAY_ASPECT
    CGSize launchPixels=g3OutputPixels(host.view.bounds.size,G3OutputDefaultHeight,1);
#endif
    __block int exitCode=5;
    NSThread *guest=[[NSThread alloc] initWithBlock:^{
        @autoreleasepool {
#if G3_PLAY_ASPECT
            if (!benchmark) [screen prepareTemporalForOutput:launchPixels error:NULL];
#endif
            waitForPipelines(screen,host);
            G3BootReport report={0};
            int ok=1;
            if (!atomic_load(&windowClosed)) {
                int code=gow3_ios_boot(argv[4],argv[1],argv[5],screen.display,&report);
                ok=reportRun(code,report,pins);
            }
            dispatch_async(dispatch_get_main_queue(), ^{
                exitCode=ok ? 0 : 5;
#if G3_PLAY_ASPECT
                [screen stopFrameGeneration];
#endif
                screen.frameAvailable=nil;
                host.view.delegate=nil;
                [host.view releaseKeys];
                if (!ok && !benchmark && !atomic_load(&windowClosed)) {
                    NSAlert *alert=[NSAlert new];
                    alert.messageText=@"Le jeu s'est arrêté";
                    const char *reason=report.error[0] ? report.error : report.missing;
                    alert.informativeText=[NSString stringWithUTF8String:reason] ?: @"Metal 4";
                    [alert addButtonWithTitle:@"Fermer"];
                    [alert runModal];
                }
                [host.window orderOut:nil];
                [app stop:nil];
                [app postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined location:NSZeroPoint
                    modifierFlags:0 timestamp:0 windowNumber:0 context:nil subtype:0 data1:0 data2:0] atStart:NO];
            });
        }
    }];
    guest.name=@"GNM guest entry";
    guest.stackSize=16u<<20;
    guest.qualityOfService=(NSQualityOfService)g3_thread_qos("GNM guest entry",QOS_CLASS_USER_INITIATED);
    [guest start];
    [app run];
    return exitCode;
}

static void airGaiaTiming(const char *stage) {
#if G3_AIR_CHECKPOINT_READ && TARGET_OS_OSX
    const char *manual=getenv("G3_AIR_GAIA_VISIBLE");
    if(manual && !strcmp(manual,"explicit-isolated-owner-menu"))
        fprintf(stderr,"AIR_GAIA_TIMING stage=%s ns=%llu\n",stage,
                (unsigned long long)clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW));
#else
    (void)stage;
#endif
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc!=6) return 2;
        setvbuf(stdout,NULL,_IOLBF,0);
        airGaiaTiming("main_entry");
        g3StartMetalCacheMaintenance();
        // Preserve the established Mini harness QoS as an explicit host setting.
        setenv("PS4_GNM_CP_QOS",G3_NATIVE_PLAY_CP_QOS,0);
        benchmark=getenv("G3_BENCH_NO_AUTO_CAPTURE")!=NULL;
        benchPadSocket=benchmark && getenv("G3_BENCH_PAD_SOCKET")!=NULL;
        const char *window=getenv("G3_MAC_WINDOW");
        interactive=window && !strcmp(window,"1");
#if G3_PLAY_ASPECT
        traceReport=[[NSURL fileURLWithPath:@(argv[5]) isDirectory:YES] URLByAppendingPathComponent:@"TextureTrace.json"];
        const char *trace=getenv("G3_TEXTURE_TRACE");
        if (!interactive && trace && !strcmp(trace,"1")) g3TraceStart();
#endif
        if (getenv("G3_HOST_FRAMES")) stopAfter=atoi(getenv("G3_HOST_FRAMES"));
        if (getenv("G3_CAPTURE_INTERVAL")) interval=atoi(getenv("G3_CAPTURE_INTERVAL"));
        NSDictionary *pins=[NSDictionary dictionaryWithContentsOfFile:@(argv[3])];
        NSString *problem=nil;
        NSURL *sharedGame=[NSURL fileURLWithPath:@(argv[3])].URLByDeletingLastPathComponent;
        airGaiaTiming("mount_begin");
        NSDictionary *assets=G3ReadVolumesWithBundle([NSURL fileURLWithPath:@(argv[1])],
            [NSURL fileURLWithPath:@(argv[2])],pins,sharedGame,&problem);
        if (!assets || ![pins[@"play"] boolValue]) { NSLog(@"Mount failed %@",problem); return 3; }
        airGaiaTiming("mount_verified");
        G3Screen *screen=[G3Screen new];
#if G3_PLAY_ASPECT
        if (interactive) screen.upscaleMode=g3SupportsUpscale(screen.device,G3UpscaleDefault) ? G3UpscaleDefault : G3UpscaleOff;
        const char *upscale=getenv("G3_UPSCALE");
        if (interactive && upscale) for (G3UpscaleMode mode=G3UpscaleOff;mode<=G3UpscaleHybrid;mode++)
            if (!strcmp(upscale,(const char *[]){"off","spatial","temporal","hybrid"}[mode]) && g3SupportsUpscale(screen.device,mode))
                screen.upscaleMode=mode;
        int limit=g3MacFPSLimit(getenv("G3_MAC_FPS_LIMIT"));
        const char *fg=getenv("G3_FRAMEGEN");
        if (limit<0 || (fg && strcmp(fg,"1") && strcmp(fg,"0"))) {
            fprintf(stderr,"Invalid G3_MAC_FPS_LIMIT or G3_FRAMEGEN\n");
            return 2;
        }
        const char *buffering=getenv("G3_FRAME_BUFFERING");
        if (buffering && strcmp(buffering,"1") && strcmp(buffering,"0")) {
            fprintf(stderr,"Invalid G3_FRAME_BUFFERING\n");
            return 2;
        }
        screen.frameBuffering=!buffering || !strcmp(buffering,"1");
        screen.mobilePresentationFPSCap=limit;
        screen.frameGeneration=fg && !strcmp(fg,"1");
        if (screen.frameGeneration && (!interactive || !g3CanGenerate(limit))) {
            fprintf(stderr,"Frame generation requires a window and a 24/30/40/48/60 source rate\n");
            return 2;
        }
        if (!interactive) {
            const char *viewport=getenv("G3_TEST_VIEWPORT");
            G3PlayExtent view={1280,720};
            if (viewport && !g3ParseScene(viewport,&view)) return 2;
            screen.playViewport=CGSizeMake(view.width,view.height);
            if (!configureScene(screen)) return 2;
        }
#endif
        readbackScreen=screen;
        // Benchmark the same copy-before-deadline path as the Mac window.
        screen.orderedPresentationSink=interactive || benchmark;
#if G3_AIR_CHECKPOINT_READ
        const char *manual=getenv("G3_AIR_GAIA_VISIBLE");
        if(manual) {
            if(strcmp(manual,"explicit-isolated-owner-menu") || !interactive || benchmark ||
               !getenv("G3_AIR_CHECKPOINT_EXPECTED")) return 2;
            airGaiaManual=YES;
            // Still an independent real scanout; retain the one input texture
            // that can be composed synchronously without touching a UI drawable.
            screen.orderedPresentationSink=NO;
        }
#endif
        // Install the Mac threshold before Replay caches it during prepare.
        if (!g3InstallNativePlayPassDefault()) {
            perror("DM_NVN_PASS_SPLIT");
            return 4;
        }
        NSError *error=nil;
        airGaiaTiming("screen_prepare_begin");
        if (![screen prepare:assets error:&error]) { NSLog(@"Metal 4: %@",error); return 4; }
#if G3_AIR_CAPTURE_FIT43
        const char *preflight=getenv("G3_AIR_CAPTURE_FIT43_PREFLIGHT");
        if (preflight) {
            if (strcmp(preflight,"fixture-no-guest") || interactive || getenv("G3_AIR_CAPTURE_FIT43")) return 2;
            MTLTextureDescriptor *texture=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                        width:1280 height:720 mipmapped:NO];
            texture.storageMode=MTLStorageModeShared; texture.usage=MTLTextureUsageShaderRead;
            id<MTLTexture> fixture=[screen.device newTextureWithDescriptor:texture];
            NSMutableData *pattern=[NSMutableData dataWithLength:1280*720*4];
            if (!fixture || !pattern) return 4;
            uint32_t *data=pattern.mutableBytes;
            for (unsigned y=0;y<720;y++) for(unsigned x=0;x<1280;x++)
                data[y*1280+x]=0xff400001u | ((y%127)<<8) | ((x%127)<<16);
            [fixture replaceRegion:MTLRegionMake2D(0,0,1280,720) mipmapLevel:0 withBytes:data bytesPerRow:5120];
            NSData *pixels=[screen airCaptureStockFit43:fixture error:&error];
            fprintf(stderr,"AIR_FIT43_FIXTURE stock=%u guest=0 png=0\n",pixels!=nil);
            fflush(NULL);
            _Exit(pixels?0:6);
        }
#endif
        if (!interactive) waitForPipelines(screen,nil);
        airGaiaTiming("screen_ready");
        NSLog(@"Mac Metal 4 ready on %@, split threshold %s",screen.device.name,
              getenv("DM_NVN_PASS_SPLIT") ?: "upstream");
        if (interactive) {
            airGaiaTiming("window_dispatch");
            int result=runWindow(screen,pins,argv);
#if G3_TRAIN_AOT
            // Same reason as below: _Exit bypasses LLVM's atexit hook.
            extern int __llvm_profile_write_file(void);
            if (__llvm_profile_write_file()) fprintf(stderr,"Could not write guest AOT counters\n");
#endif
            if (getenv("G3_LIVE_PSO_TRACE")) [screen waitForTestPipelineArchive];
            fflush(NULL);
            _Exit(result);
        }
        G3BootReport report={0};
        int code=gow3_ios_boot(argv[4],argv[1],argv[5],screen.display,&report);
        int ok=reportRun(code,report,pins);
        if (getenv("G3_LIVE_PSO_TRACE")) [screen waitForTestPipelineArchive];
#if G3_TRAIN_AOT
        // The bounded replay uses _Exit, which bypasses LLVM's atexit hook.
        extern int __llvm_profile_write_file(void);
        if (ok && __llvm_profile_write_file()) {
            fprintf(stderr,"Could not write guest AOT counters\n");
            ok=0;
        }
#endif
        fflush(NULL);
        _Exit(ok ? 0 : 5); // No teardown of live guest threads.
    }
}
