// SPDX-License-Identifier: GPL-2.0-or-later
// Mix game audio with other apps while retaining Playback silent-switch behavior.
// Resume policy separates OS eligibility from private-route and reset holds.
#import <AVFAudio/AVFAudio.h>
#include "Audio.h"
#include "AudioSessionPolicy.h"

static G3AudioIntent g3AudioIntent;
static BOOL g3AudioSessionOwned,g3AudioSessionReady,g3SessionMutedByUs;
static NSSet<NSString *> *g3PrivateOutput;
static BOOL g3AudioApplying,g3AudioDeferredApply;
static void g3ApplyAudioSession(unsigned attempt);

static BOOL g3BuiltInAudioPort(AVAudioSessionPortDescription *port) {
    return [port.portType isEqualToString:AVAudioSessionPortBuiltInSpeaker] ||
           [port.portType isEqualToString:AVAudioSessionPortBuiltInReceiver];
}

// Only a complete set of identified non-speaker outputs can prove that
// the private destination returned. Never select/override a system route.
static NSSet<NSString *> *g3PrivateRoute(AVAudioSessionRouteDescription *route) {
    NSMutableSet<NSString *> *uids=[NSMutableSet set];
    for(AVAudioSessionPortDescription *p in route.outputs) {
        if(g3BuiltInAudioPort(p) || !p.UID.length) return nil;
        [uids addObject:p.UID];
    }
    return uids.count ? [uids copy] : nil;
}

static BOOL g3SyncAudioRoute(AVAudioSessionRouteDescription *route,BOOL returned) {
    NSSet<NSString *> *external=g3PrivateRoute(route);
    BOOL held=g3AudioIntent.privateRouteLost || g3AudioIntent.routeInterrupted;
    BOOL ready=g3AudioObserveRoute(&g3AudioIntent,g3PrivateOutput!=nil,external!=nil,
                                    external && [g3PrivateOutput isEqualToSet:external],
                                    returned,route.outputs.count!=0);
    BOOL heldNow=g3AudioIntent.privateRouteLost || g3AudioIntent.routeInterrupted;
    if(!held && heldNow) g3_mobile_log("audio-route-held-private-device-disconnected");
    if(held && !heldNow) g3_mobile_log("audio-route-recovered-private-device");
    return ready;
}

static void g3AudioReady(BOOL ready) {
    g3AudioSessionReady=ready;
    g3_audio_set_output_ready(ready);
}

static void g3RetryAudioSession(unsigned attempt) {
    // Retry transient failures after 0.5, 1 and 2 seconds, then every 30 seconds.
    uint64_t revision=g3AudioIntent.revision;
    uint64_t delay=attempt<3 ? ((NSEC_PER_SEC/2)<<attempt) : 30*NSEC_PER_SEC;
    unsigned next=attempt<3 ? attempt+1 : attempt;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,delay),dispatch_get_main_queue(),^{
        if(revision==g3AudioIntent.revision && !g3AudioSessionReady && g3AudioWantsOutput(g3AudioIntent))
            g3ApplyAudioSession(next);
    });
}

static void g3ApplyAudioSessionOnce(unsigned attempt) {
    AVAudioSession *session=AVAudioSession.sharedInstance;
    BOOL route=session.currentRoute.outputs.count!=0;
    if(g3AudioSessionReady && g3AudioIntent.scene && g3AudioIntent.playing)
        route=g3SyncAudioRoute(session.currentRoute,NO);
    if(!g3AudioWantsOutput(g3AudioIntent)) {
        g3AudioReady(NO);
        // Official session-only mute supplies a system user-intent event.
        // No app CTA, system volume changes, or speaker-route override.
        if(g3AudioIntent.scene && g3AudioIntent.playing && !g3AudioIntent.mediaLost &&
           g3AudioIntent.mediaReset && !g3SessionMutedByUs && !session.outputMuted)
            g3SessionMutedByUs=[session setOutputMuted:YES error:nil];
        return;
    }
    if(g3AudioSessionReady && route) return;
    // Keep the writer parked while iOS establishes the actual route; an
    // inactive session can expose a provisional route before activation.
    g3AudioReady(NO);
    NSError *error=nil;
    if(![session setCategory:AVAudioSessionCategoryPlayback
                 withOptions:AVAudioSessionCategoryOptionMixWithOthers error:&error]) {
        g3_mobile_log("audio-session-category-error code=%ld",(long)error.code);
        // Retry configuration without activating an exclusive session.
        g3RetryAudioSession(attempt);
        return;
    }
    error=nil;
    if(![session setPreferredSampleRate:48000 error:&error])
        g3_mobile_log("audio-session-rate-preference-error code=%ld",(long)error.code);
    error=nil;
    if(![session setPreferredIOBufferDuration:.005 error:&error])
        g3_mobile_log("audio-session-quantum-preference-error code=%ld",(long)error.code);
    error=nil;
    if(![session setPrefersInterruptionOnRouteDisconnect:YES error:&error])
        g3_mobile_log("audio-session-route-protection-error code=%ld",(long)error.code);
    error=nil;
    BOOL activated=[session setActive:YES error:&error];
    if(activated) {
        g3AudioSessionOwned=YES;
        BOOL ready=g3SyncAudioRoute(session.currentRoute,NO) && g3AudioWantsOutput(g3AudioIntent);
        if(ready && g3SessionMutedByUs) {
            if([session setOutputMuted:NO error:&error]) g3SessionMutedByUs=NO;
            else { ready=NO; g3_mobile_log("audio-session-unmute-error code=%ld",(long)error.code); }
        }
        g3AudioReady(ready);
        if(ready) g3PrivateOutput=g3PrivateRoute(session.currentRoute);
        g3_mobile_log("audio-session-active ready=%d categoryPlayback=%d mixWithOthers=%d sampleRate=%.0f ioMs=%.2f outputs=%lu",
                      ready,[session.category isEqualToString:AVAudioSessionCategoryPlayback],
                      (session.categoryOptions & AVAudioSessionCategoryOptionMixWithOthers)!=0,
                      session.sampleRate,session.IOBufferDuration*1000,
                      (unsigned long)session.currentRoute.outputs.count);
        if(ready || !g3AudioWantsOutput(g3AudioIntent)) return;
    } else {
        g3AudioReady(NO);
        g3_mobile_log("audio-session-activation-error code=%ld retry=%u",(long)error.code,attempt);
        if(error.code==AVAudioSessionErrorCodeInsufficientPriority) {
            // The system owns eligibility. No timer/foreground probe while
            // a higher priority session is known to have rejected us.
            g3AudioWaitingForEligibility(&g3AudioIntent);
            return;
        }
    }
    g3RetryAudioSession(attempt);
}

static void g3ApplyAudioSession(unsigned attempt) {
    // Session/category setters can synchronously deliver a notification on
    // main. Do not recursively activate the same session from such a call.
    if (g3AudioApplying) {
        g3AudioDeferredApply=YES;
        return;
    }
    g3AudioApplying=YES;
    g3ApplyAudioSessionOnce(attempt);
    g3AudioApplying=NO;
    if(g3AudioDeferredApply) {
        g3AudioDeferredApply=NO;
        uint64_t revision=g3AudioIntent.revision;
        dispatch_async(dispatch_get_main_queue(), ^{
            if(revision==g3AudioIntent.revision) g3ApplyAudioSession(0);
        });
    }
}

static void g3AudioInterruption(G3AudioInterruption reason,BOOL began,BOOL resume,BOOL authoritative) {
    if(began) {
        g3AudioSessionOwned=NO;
        g3AudioReady(NO);
        if(reason==G3AudioAppSuspended) {
            g3_mobile_log("audio-session-suspension-notice");
            // A delayed suspension notice isn't an ongoing call. Don't
            // clear a separate interruption, route, or reset hold.
            ++g3AudioIntent.revision;
            g3ApplyAudioSession(0);
        } else if(g3AudioBeginInterruption(&g3AudioIntent,reason)) {
            g3_mobile_log("audio-interruption-began reason=%u",(unsigned)reason);
        }
        return;
    }
    if(g3AudioEndInterruption(&g3AudioIntent,reason,resume,authoritative)) {
        g3_mobile_log("audio-interruption-ended shouldResume=%d source=%s",resume,authoritative?"recommendation":"legacy");
        g3ApplyAudioSession(0);
    }
}

#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
static G3AudioInterruption g3InterruptionReason(AVAudioSessionInterruptionReason reason) {
    if(reason==AVAudioSessionInterruptionReasonAppWasSuspended) return G3AudioAppSuspended;
    return reason==AVAudioSessionInterruptionReasonRouteDisconnected ? G3AudioRouteInterruption : G3AudioSystemInterruption;
}

static void g3WatchLegacyAudio(NSNotificationCenter *center,NSOperationQueue *main) {
    [center addObserverForName:AVAudioSessionInterruptionNotification object:nil queue:main usingBlock:^(NSNotification *n){
        NSNumber *type=n.userInfo[AVAudioSessionInterruptionTypeKey];
        if(!type || type.unsignedIntegerValue>AVAudioSessionInterruptionTypeBegan) return;
        BOOL began=type.unsignedIntegerValue==AVAudioSessionInterruptionTypeBegan;
        NSNumber *raw=n.userInfo[AVAudioSessionInterruptionReasonKey];
        G3AudioInterruption reason=g3InterruptionReason(raw.unsignedIntegerValue);
        if(!began && !raw && !g3AudioIntent.interrupted && g3AudioIntent.routeInterrupted) reason=G3AudioRouteInterruption;
        BOOL resume=([n.userInfo[AVAudioSessionInterruptionOptionKey] unsignedIntegerValue]&
                     AVAudioSessionInterruptionOptionShouldResume)!=0;
        g3AudioInterruption(reason,began,resume,NO);
    }];
}
#pragma clang diagnostic pop

static void g3AudioSessionWatch(void) {
    static dispatch_once_t once;
    dispatch_once(&once,^{
        NSNotificationCenter *center=NSNotificationCenter.defaultCenter;
        NSOperationQueue *main=NSOperationQueue.mainQueue;
        // Keep iPhone Play's static imports: Clang lowers @available here
        // to an availability helper that resolves symbols through dlsym.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunguarded-availability-new"
        BOOL modern=NSProcessInfo.processInfo.operatingSystemVersion.majorVersion>=27 &&
            &AVAudioSessionDidBecomeInactiveNotification && &AVAudioSessionDeactivationContextKey &&
            &AVAudioSessionResumptionRecommendationNotification && &AVAudioSessionResumptionContextKey;
        if(modern) {
            [center addObserverForName:AVAudioSessionDidBecomeInactiveNotification object:nil queue:main usingBlock:^(NSNotification *n){
                AVAudioSessionDeactivationContext *ctx=n.userInfo[AVAudioSessionDeactivationContextKey];
                if(ctx.source!=AVAudioSessionDeactivationSourceSystem) return; // ignore our own deactivation
                AVAudioSessionInterruptionContext *interrupt=ctx.interruptionContext;
                if(interrupt) g3AudioInterruption(g3InterruptionReason(interrupt.reason),YES,NO,YES);
                else if(!g3AudioIntent.scene) g3AudioInterruption(G3AudioAppSuspended,YES,NO,YES);
                else {
                    // A system deactivation without context while active
                    // is not evidence that immediately retrying is safe.
                    g3AudioSessionOwned=NO;
                    g3AudioReady(NO);
                    if(g3AudioWaitingForEligibility(&g3AudioIntent))
                        g3_mobile_log("audio-session-waiting-for-recommendation");
                }
            }];
            [center addObserverForName:AVAudioSessionResumptionRecommendationNotification object:nil queue:main usingBlock:^(NSNotification *n){
                AVAudioSessionResumptionContext *ctx=n.userInfo[AVAudioSessionResumptionContextKey];
                if(!ctx) return;
                G3AudioInterruption reason=(!g3AudioIntent.interrupted && g3AudioIntent.routeInterrupted) ?
                    G3AudioRouteInterruption : G3AudioSystemInterruption;
                g3AudioInterruption(reason,NO,ctx.recommendation==AVAudioSessionResumptionRecommendationShouldResume,YES);
            }];
        } else g3WatchLegacyAudio(center,main);
#pragma clang diagnostic pop
        [center addObserverForName:AVAudioSessionUserIntentToUnmuteOutputNotification object:nil queue:main usingBlock:^(NSNotification *n){
            (void)n;
            if(g3SessionMutedByUs && g3AudioExplicitUnmute(&g3AudioIntent)) {
                g3_mobile_log("audio-session-os-explicit-unmute");
                g3ApplyAudioSession(0);
            }
        }];
        [center addObserverForName:AVAudioSessionMediaServicesWereLostNotification object:nil queue:main usingBlock:^(NSNotification *n){
            (void)n;
            if(g3AudioIntent.playing) g3_mobile_log("audio-media-services-lost");
            g3AudioMediaLost(&g3AudioIntent);
            g3AudioSessionOwned=NO;
            g3AudioReady(NO);
        }];
        [center addObserverForName:AVAudioSessionMediaServicesWereResetNotification object:nil queue:main usingBlock:^(NSNotification *n){
            (void)n;
            if(g3AudioIntent.playing) g3_mobile_log("audio-media-services-reset");
            g3AudioMediaReset(&g3AudioIntent);
            g3AudioSessionOwned=NO;
            g3SessionMutedByUs=NO;
            g3AudioReady(NO);
            g3ApplyAudioSession(0);
        }];
        [center addObserverForName:AVAudioSessionRouteChangeNotification object:nil queue:main usingBlock:^(NSNotification *n){
            if(!g3AudioIntent.playing) return;
            AVAudioSession *s=AVAudioSession.sharedInstance;
            AVAudioSessionRouteDescription *previous=n.userInfo[AVAudioSessionRouteChangePreviousRouteKey];
            NSUInteger reason=[n.userInfo[AVAudioSessionRouteChangeReasonKey] unsignedIntegerValue];
            // Preserve the known previous device even if the app did not
            // have a successful active-session snapshot before the loss.
            if(reason==AVAudioSessionRouteChangeReasonOldDeviceUnavailable && !g3PrivateOutput)
                g3PrivateOutput=g3PrivateRoute(previous);
            BOOL returned=reason==AVAudioSessionRouteChangeReasonNewDeviceAvailable ||
                          reason==AVAudioSessionRouteChangeReasonRouteConfigurationChange;
            BOOL route=g3SyncAudioRoute(s.currentRoute,returned);
            if(!route || !g3AudioWantsOutput(g3AudioIntent)) {
                g3AudioReady(NO);
            } else if(returned || reason==AVAudioSessionRouteChangeReasonOldDeviceUnavailable ||
                      reason==AVAudioSessionRouteChangeReasonOverride) {
                if(g3AudioSessionReady) g3PrivateOutput=g3PrivateRoute(s.currentRoute);
                g3_audio_wake_recovery();
                if(!g3AudioSessionReady) {
                    uint64_t revision=++g3AudioIntent.revision;
                    dispatch_async(dispatch_get_main_queue(), ^{
                        if(revision==g3AudioIntent.revision && !g3AudioSessionReady &&
                           g3AudioWantsOutput(g3AudioIntent)) g3ApplyAudioSession(0);
                    });
                }
            }
            g3_mobile_log("audio-route-changed reason=%lu sampleRate=%.0f ioMs=%.2f outputs=%lu",
                (unsigned long)reason,s.sampleRate,s.IOBufferDuration*1000,(unsigned long)s.currentRoute.outputs.count);
        }];
    });
}

static void g3AudioDeactivate(void) {
    if(!g3AudioSessionOwned) return;
    NSError *error=nil;
    if(![AVAudioSession.sharedInstance setActive:NO
                 withOptions:AVAudioSessionSetActiveOptionNotifyOthersOnDeactivation error:&error])
        g3_mobile_log("audio-session-deactivate-error code=%ld",(long)error.code);
    g3AudioSessionOwned=NO;
}
static void g3AudioSessionSetRunning(bool playing) {
    g3AudioSessionWatch();
    if(!g3AudioSetPlaying(&g3AudioIntent,playing)) return;
    if(playing) g3PrivateOutput=nil; // a new explicit Play establishes a new route
    g3ApplyAudioSession(0);
    if(!playing) g3AudioDeactivate();
}
static void g3AudioSessionScene(bool active) {
    if(!g3AudioSetScene(&g3AudioIntent,active)) return;
    if(active && (g3AudioIntent.privateRouteLost || g3AudioIntent.routeInterrupted))
        g3SyncAudioRoute(AVAudioSession.sharedInstance.currentRoute,YES);
    g3ApplyAudioSession(0);
}
static void g3AudioSessionBackground(void) {
    g3AudioReady(NO);
    g3AudioDeactivate();
}
