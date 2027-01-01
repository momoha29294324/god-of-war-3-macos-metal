// SPDX-License-Identifier: GPL-2.0-or-later
#import <GameController/GameController.h>
#include <stdatomic.h>
#include <time.h>
#include "MobileLifecycle.h"
#include "FirstBattleReplay.h"
#include "../../src/runtime_pad_types.h"

extern const char *runtime_symbol(const char *name);
static atomic_bool initialized, opened;
static __weak GCDeviceLight *activeLight;
static GCColor *originalColor;

#ifdef GOW3_IOS_PLAY
#import <CoreHaptics/CoreHaptics.h>
#if TARGET_OS_IOS
#import <AVFAudio/AVFAudio.h>
#endif
#include "PadRumble.h"
// One atomic snapshot prevents a multi-touch change from splitting across reads.
static _Atomic uint64_t virtualState = UINT64_C(0x8080808000000000);
static _Atomic uint32_t virtualTapButtons;
void g3_queue_pad_tap(uint32_t button) { atomic_fetch_or(&virtualTapButtons,button); }
void g3_clear_pad_taps(uint32_t mask) { atomic_fetch_and(&virtualTapButtons,~mask); }
void g3_set_pad(uint32_t buttons, uint8_t lx, uint8_t ly, uint8_t rx, uint8_t ry) {
    virtualState = buttons | (uint64_t)lx<<32 | (uint64_t)ly<<40 | (uint64_t)rx<<48 | (uint64_t)ry<<56;
}

#if TARGET_OS_IOS
#include "PadSwipe.h"
static _Atomic(G3PadSwipe) virtualSwipe;
static uint32_t swipeTimeMS(void) {
    return (uint32_t)(clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/NSEC_PER_MSEC);
}
void g3_queue_pad_swipe(uint8_t x, uint8_t y) {
    // Keep the latest direction without extending a held stroke on each move.
    G3PadSwipe previous=virtualSwipe;
    bool start=!previous.active || (x-128)*(previous.x-128)+(y-128)*(previous.y-128)<=0;
    virtualSwipe=(G3PadSwipe){.startedMS=start ? swipeTimeMS() : previous.startedMS,
                              .x=x,.y=y,.active=true};
}
void g3_clear_pad_swipe(void) {
    virtualSwipe=(G3PadSwipe){0};
}
static uint64_t applySwipe(uint64_t input, uint32_t nowMS) {
    if ((uint16_t)(input>>48)!=0x8080) return input;
    G3PadSwipe swipe=virtualSwipe;
    if (!g3_pad_swipe_live(swipe,nowMS)) return input;
    return (input & UINT64_C(0x0000ffffffffffff)) | (uint64_t)swipe.x<<48 | (uint64_t)swipe.y<<56;
}
#endif
#endif

static GCExtendedGamepad *currentPad(void) {
    GCExtendedGamepad *pad = GCController.current.extendedGamepad;
    if (pad) return pad;
    for (GCController *controller in GCController.controllers) {
        if (controller.extendedGamepad) return controller.extendedGamepad;
    }
    return nil;
}

#ifdef GOW3_IOS_PLAY
static void initRumble(void);
#endif

static int32_t initPad(void) {
    (void)GCController.controllers;
#ifdef GOW3_IOS_PLAY
    initRumble();
#endif
    initialized = true;
    return 0;
}

static int32_t openPad(int32_t user, int32_t type, int32_t index, const void *options) {
    (void)options;
    if (!initialized) return ERR_NOT_INITIALIZED;
    if (user != 1 || (type && type != 2) || index) return ERR_INVALID_ARG;
    if (atomic_exchange(&opened,true)) return ERR_ALREADY_OPENED;
    puts("iOS GameController: user 1 opened the controller port");
    return PAD_HANDLE;
}

static int32_t resetLight(int32_t handle) {
    if (handle != PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    @synchronized (GCController.class) {
        if (originalColor) activeLight.color = originalColor;
        originalColor = nil;
        activeLight = nil;
    }
    return 0;
}

static int32_t setLight(int32_t handle, const uint8_t *rgb) {
    if (handle != PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!rgb) return ERR_INVALID_ARG;
    @synchronized (GCController.class) {
        GCDeviceLight *light = currentPad().controller.light;
        if (light != activeLight) {
            if (originalColor) activeLight.color = originalColor;
            originalColor = light.color;
            activeLight = light;
        }
        if (light) light.color = [[GCColor alloc] initWithRed:rgb[0]/255.f green:rgb[1]/255.f blue:rgb[2]/255.f];
    }
    return 0;
}

#ifdef GOW3_IOS_PLAY
// One serial queue owns the engine and player. Invalidate pending reports before
// switching hardware, closing the port or leaving the foreground.
static dispatch_queue_t rumbleQueue;
static atomic_uint_fast64_t rumbleGeneration;
static atomic_uint rumblePercent = G3RumbleFullStrength;
static bool phoneHaptics;
static GCController *rumbleController;
static CHHapticEngine *rumbleEngine;
static id<CHHapticPatternPlayer> rumblePlayer;
static uint64_t pulseEnd;
static G3Rumble rumble;

static NSArray<CHHapticDynamicParameter *> *rumbleParameters(G3Rumble level) {
    return @[
        [[CHHapticDynamicParameter alloc] initWithParameterID:CHHapticDynamicParameterIDHapticIntensityControl
                                                        value:level.intensity relativeTime:0],
        [[CHHapticDynamicParameter alloc] initWithParameterID:CHHapticDynamicParameterIDHapticSharpnessControl
                                                        value:level.sharpness - .5f relativeTime:0]];
}

static void discardRumbleEngine(void) {
    rumblePlayer = nil;
    rumbleEngine = nil;
    rumbleController = nil;
    rumble = (G3Rumble){0};
}

static void stopRumble(bool releaseEngine) {
    if (!rumbleEngine) return;
    rumble = (G3Rumble){0};
    @try {
        // Silence the motors first. Some controller drivers retain the last
        // nonzero level when a continuous event is stopped mid-pulse.
        if (rumbleController && rumblePlayer)
            [rumblePlayer sendParameters:rumbleParameters(rumble) atTime:CHHapticTimeImmediate error:NULL];
        [rumblePlayer stopAtTime:CHHapticTimeImmediate error:NULL];
        if (releaseEngine) [rumbleEngine stopWithCompletionHandler:nil];
    } @catch (NSException *exception) {
        // An interrupted engine can raise instead of returning an NSError.
        releaseEngine = true;
    }
    rumblePlayer = nil;
    if (releaseEngine) discardRumbleEngine();
}

void g3_pad_stop_vibration(void) {
    if (!initialized) return;
    atomic_fetch_add(&rumbleGeneration,1);
    dispatch_async(rumbleQueue, ^{ stopRumble(true); });
}

void g3_pad_set_vibration_percent(unsigned percent) {
    unsigned previous = atomic_exchange(&rumblePercent,percent);
    if (previous && !percent) g3_pad_stop_vibration();
}

static void initRumble(void) {
    static dispatch_once_t once;
    dispatch_once(&once, ^{
        rumbleQueue = dispatch_queue_create("gow3.pad.rumble",dispatch_queue_attr_make_with_autorelease_frequency(
            DISPATCH_QUEUE_SERIAL,DISPATCH_AUTORELEASE_FREQUENCY_WORK_ITEM));
#if TARGET_OS_IOS
        phoneHaptics = CHHapticEngine.capabilitiesForHardware.supportsHaptics;
#endif
        NSNotificationCenter *center = NSNotificationCenter.defaultCenter;
        for (NSNotificationName name in @[GCControllerDidConnectNotification, GCControllerDidDisconnectNotification,
                                          GCControllerDidBecomeCurrentNotification, GCControllerDidStopBeingCurrentNotification]) {
            [center addObserverForName:name object:nil queue:nil usingBlock:^(NSNotification *note) {
                (void)note;
                g3_pad_stop_vibration();
            }];
        }
    });
}

static bool startRumbleEngine(GCController *controller, G3RumbleTarget target) {
    if (!rumbleEngine) {
        if (target == G3RumbleController)
            rumbleEngine = [controller.haptics createEngineWithLocality:GCHapticsLocalityDefault];
#if TARGET_OS_IOS
        else if (target == G3RumblePhone)
            rumbleEngine = [[CHHapticEngine alloc] initWithAudioSession:AVAudioSession.sharedInstance error:NULL];
#endif
        if (!rumbleEngine) return false;
        rumbleController = controller;
        rumbleEngine.playsHapticsOnly = YES;
        rumbleEngine.autoShutdownEnabled = YES;
        // A service reset invalidates all players. A late callback for the
        // previous controller must not tear down the new controller's engine.
        __weak CHHapticEngine *source = rumbleEngine;
        void (^reset)(void) = ^{
            dispatch_async(rumbleQueue, ^{
                if (rumbleEngine && source == rumbleEngine) discardRumbleEngine();
            });
        };
        rumbleEngine.resetHandler = reset;
        rumbleEngine.stoppedHandler = ^(CHHapticEngineStoppedReason reason) { (void)reason; reset(); };
    }
    return [rumbleEngine startAndReturnError:NULL];
}

static void playRumble(GCController *controller, G3Rumble request, uint64_t generation) {
    if (generation != rumbleGeneration || !opened) return;
    if (controller != rumbleController) stopRumble(true);
    if (request.target == G3RumbleOff) { stopRumble(false); return; }
    @try {
        // The hardware can finish before the queue delivers its timer.
        if (rumblePlayer && clock_gettime_nsec_np(CLOCK_UPTIME_RAW) >= pulseEnd) rumblePlayer = nil;
        if (rumblePlayer) {
            // Frame-by-frame motor updates need not restart a running pulse.
            if ((request.intensity != rumble.intensity || request.sharpness != rumble.sharpness) &&
                ![rumblePlayer sendParameters:rumbleParameters(request) atTime:CHHapticTimeImmediate error:NULL]) {
                stopRumble(true);
                return;
            }
            rumble = request;
            return;
        }
        if (!startRumbleEngine(controller,request.target)) { stopRumble(true); return; }
        double duration = g3RumbleRemaining(request,clock_gettime_nsec_np(CLOCK_UPTIME_RAW));
        if (duration <= 0 || generation != rumbleGeneration) return;
        CHHapticEvent *event = [[CHHapticEvent alloc] initWithEventType:CHHapticEventTypeHapticContinuous parameters:@[
            [[CHHapticEventParameter alloc] initWithParameterID:CHHapticEventParameterIDHapticIntensity value:1],
            [[CHHapticEventParameter alloc] initWithParameterID:CHHapticEventParameterIDHapticSharpness value:.5f]]
            relativeTime:0 duration:duration];
        CHHapticPattern *pattern = [[CHHapticPattern alloc] initWithEvents:@[event]
            parameters:rumbleParameters(request) error:NULL];
        id<CHHapticPatternPlayer> pulse = pattern ? [rumbleEngine createPlayerWithPattern:pattern error:NULL] : nil;
        if (![pulse startAtTime:CHHapticTimeImmediate error:NULL]) { stopRumble(true); return; }
        rumblePlayer = pulse;
        pulseEnd = request.deadline;
        rumble = request;
        // Use finite events even if the game never sends a stop. Only a newer
        // motor report can extend playback beyond this pulse.
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW,(int64_t)(duration * NSEC_PER_SEC)),rumbleQueue,^{
            if (rumblePlayer != pulse) return;
            rumblePlayer = nil;
            if (rumble.deadline > clock_gettime_nsec_np(CLOCK_UPTIME_RAW) && currentPad().controller == controller)
                playRumble(controller,rumble,generation);
        });
    } @catch (NSException *exception) {
        discardRumbleEngine();
    }
}

static int32_t vibrate(int32_t handle, const uint8_t *motors) {
    uint64_t generation = rumbleGeneration;
    if (handle != PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!motors) return ERR_INVALID_ARG;
    if (!rumblePercent) return 0;
#if TARGET_OS_IOS
    if (!g3_mobile_state().active) return 0;
#endif
    uint8_t large = motors[0], small = motors[1];
    uint64_t sent = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    dispatch_async(rumbleQueue, ^{
        if (generation != rumbleGeneration || !opened) return;
        if (!(large | small)) { stopRumble(false); return; }
        GCController *controller = currentPad().controller;
        G3Rumble request = g3RumbleRequest(large,small,sent,controller != nil,controller.haptics != nil,phoneHaptics);
        playRumble(controller,g3RumbleAtStrength(request,rumblePercent),generation);
    });
    return 0;
}
#endif

static int32_t closePad(int32_t handle) {
    int32_t error = resetLight(handle);
    if (!error) {
        opened = false;
#ifdef GOW3_IOS_PLAY
        g3_pad_stop_vibration();
#endif
    }
    return error;
}

void g3_pad_restore(void) {
    closePad(PAD_HANDLE);
}

static uint8_t axis(float value) {
    return (uint8_t)lrintf(fminf(255, fmaxf(0, (value+1) * 127.5f)));
}

static int32_t readState(int32_t handle, PadData *out) {
    if (handle != PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!out) return ERR_INVALID_ARG;
#if TARGET_OS_IOS
    if (!g3_mobile_state().active) {
        *out=(PadData){.left_x=128,.left_y=128,.right_x=128,.right_y=128,.orientation={0,0,0,1},
                      .timestamp=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000,.connected=1,.connected_count=1};
        return 0;
    }
#endif
    @autoreleasepool {
        GCExtendedGamepad *pad = currentPad();
        *out = (PadData){.left_x=axis(pad.leftThumbstick.xAxis.value), .left_y=axis(-pad.leftThumbstick.yAxis.value),
                         .right_x=axis(pad.rightThumbstick.xAxis.value), .right_y=axis(-pad.rightThumbstick.yAxis.value),
                         .timestamp=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000, .orientation={0,0,0,1}};
#ifdef GOW3_IOS_PLAY
        uint64_t input = virtualState;
#if TARGET_OS_IOS
        input=applySwipe(input,(uint32_t)(out->timestamp/1000));
#endif
#ifdef G3_IOS_FIRST_BATTLE
        uint64_t replay;
        if (g3FirstBattleRead(pad!=nil || input!=G3_BATTLE_NEUTRAL,&replay)) {
            *out=(PadData){.buttons=(uint32_t)replay,.left_x=replay>>32,.left_y=replay>>40,
                           .right_x=replay>>48,.right_y=replay>>56,.orientation={0,0,0,1},
                           .timestamp=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)/1000,.connected=1,.connected_count=1};
            return 0;
        }
#endif
        uint32_t virtualButtons=(uint32_t)input | atomic_exchange(&virtualTapButtons,0);
        out->buttons=virtualButtons;
        if (!pad || (uint16_t)(input>>32)!=0x8080) {
            out->left_x = input>>32;
            out->left_y = input>>40;
        }
        if (!pad || (uint16_t)(input>>48)!=0x8080) {
            out->right_x = input>>48;
            out->right_y = input>>56;
        }
#else
        if (!pad) return 0;
#endif
        out->connected = out->connected_count = 1;
        out->l2 = (uint8_t)lrintf(pad.leftTrigger.value * 255);
        out->r2 = (uint8_t)lrintf(pad.rightTrigger.value * 255);
        if (out->buttons & BTN_L2) out->l2 = 255;
        if (out->buttons & BTN_R2) out->r2 = 255;
#define BUTTON(key, mask) if (pad.key.isPressed) out->buttons |= mask
        BUTTON(buttonA,BTN_CROSS);
        BUTTON(buttonB,BTN_CIRCLE);
        BUTTON(buttonX,BTN_SQUARE);
        BUTTON(buttonY,BTN_TRIANGLE);
        BUTTON(buttonMenu,BTN_OPTIONS);
        BUTTON(buttonOptions,BTN_TOUCHPAD);
        BUTTON(dpad.up,BTN_UP);
        BUTTON(dpad.down,BTN_DOWN);
        BUTTON(dpad.left,BTN_LEFT);
        BUTTON(dpad.right,BTN_RIGHT);
        BUTTON(leftShoulder,BTN_L1);
        BUTTON(rightShoulder,BTN_R1);
        BUTTON(leftTrigger,BTN_L2);
        BUTTON(rightTrigger,BTN_R2);
        BUTTON(leftThumbstickButton,BTN_L3);
        BUTTON(rightThumbstickButton,BTN_R3);
#undef BUTTON
#if defined(GOW3_IOS_PLAY) && !TARGET_OS_OSX
        static atomic_bool playing, moving;
        // Inspect hardware before virtual axes can mask it. Leave guest values
        // and the existing button-takeover notification untouched.
        bool physicalMotion=pad && (fabsf(pad.leftThumbstick.xAxis.value)>.2f ||
            fabsf(pad.leftThumbstick.yAxis.value)>.2f ||
            fabsf(pad.rightThumbstick.xAxis.value)>.2f ||
            fabsf(pad.rightThumbstick.yAxis.value)>.2f);
        if (!atomic_exchange(&moving,physicalMotion) && physicalMotion) {
            dispatch_async(dispatch_get_main_queue(), ^{
                [NSNotificationCenter.defaultCenter postNotificationName:@"G3PhysicalStickActive" object:nil];
            });
        }
        bool active = pad && (out->buttons & ~virtualButtons);
        if (!atomic_exchange(&playing,active) && active) {
            dispatch_async(dispatch_get_main_queue(), ^{
                [NSNotificationCenter.defaultCenter postNotificationName:@"G3PhysicalPadActive" object:nil];
            });
        }
#endif
    }
    return 0;
}

#if TARGET_OS_OSX && defined(GOW3_IOS_PLAY)
// The game reads the Create button as its touchpad. The real touchpad click is
// free: the Mac window uses it to keep a picture of the moment.
bool g3_pad_touchpad_clicked(void) {
    static bool held;
    bool down=false;
    @autoreleasepool {
        GCExtendedGamepad *pad=currentPad();
        if ([pad isKindOfClass:GCDualSenseGamepad.class]) down=((GCDualSenseGamepad *)pad).touchpadButton.isPressed;
    }
    bool clicked=down && !held;
    held=down;
    return clicked;
}
#endif

static int32_t readPad(int32_t handle, PadData *data, int count) {
    if (count < 1 || count > 64) return ERR_INVALID_ARG;
    int32_t error = readState(handle,data);
    return error ? error : 1;
}

static int32_t information(int32_t handle, ControllerInfo *out) {
    if (handle != PAD_HANDLE || !opened) return ERR_INVALID_HANDLE;
    if (!out) return ERR_INVALID_ARG;
#ifdef GOW3_IOS_PLAY
    BOOL connected = YES;
#else
    BOOL connected = currentPad() != nil;
#endif
    *out = (ControllerInfo){.pixel_density=44.86f, .resolution_x=1920, .resolution_y=943,
                            .dead_zone_left=2, .dead_zone_right=2,
                            .connected_count=connected, .connected=connected};
    return 0;
}

uintptr_t runtime_pad_resolve(const char *name) {
    const char *symbol = runtime_symbol(name);
    if (!symbol) return 0;
    if (!strcmp(symbol,"scePadInit")) return (uintptr_t)initPad;
    if (!strcmp(symbol,"scePadOpen")) return (uintptr_t)openPad;
    if (!strcmp(symbol,"scePadClose")) return (uintptr_t)closePad;
    if (!strcmp(symbol,"scePadRead")) return (uintptr_t)readPad;
    if (!strcmp(symbol,"scePadReadState")) return (uintptr_t)readState;
    if (!strcmp(symbol,"scePadGetControllerInformation")) return (uintptr_t)information;
#ifdef GOW3_IOS_PLAY
    if (!strcmp(symbol,"scePadSetVibration")) return (uintptr_t)vibrate;
#endif
    if (!strcmp(symbol,"scePadSetLightBar")) return (uintptr_t)setLight;
    if (!strcmp(symbol,"scePadResetLightBar")) return (uintptr_t)resetLight;
    return 0;
}
int runtime_pad_describe(void) { return currentPad() ? 1 : 0; }
void runtime_pad_report(void) { printf("GameController port open: %d\n",(int)opened); }
