// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

// One main-queue writer. System, private route, and reset holds are
// independent: scene activation alone cannot clear any of them.
typedef struct {
    bool scene, playing, interrupted, routeInterrupted, privateRouteLost;
    bool mediaLost, mediaReset, awaitingSystem;
    uint64_t revision;
} G3AudioIntent;

typedef enum { G3AudioSystemInterruption, G3AudioRouteInterruption, G3AudioAppSuspended } G3AudioInterruption;

static inline bool g3AudioWantsOutput(G3AudioIntent s) {
    return s.scene && s.playing && !s.interrupted && !s.routeInterrupted &&
           !s.privateRouteLost && !s.mediaLost && !s.mediaReset && !s.awaitingSystem;
}
static inline bool g3AudioSetScene(G3AudioIntent *s,bool active) {
    if(s->scene==active) return false;
    s->scene=active;
    ++s->revision;
    return true;
}
static inline bool g3AudioSetPlaying(G3AudioIntent *s,bool playing) {
    if(s->playing==playing) return false;
    s->playing=playing;
    if(playing) {
        // An actual new Play is user intent, but cannot override a current
        // system interruption or a failed media server.
        s->mediaReset=s->privateRouteLost=s->awaitingSystem=false;
        s->routeInterrupted=false;
    }
    ++s->revision;
    return true;
}
static inline bool g3AudioBeginInterruption(G3AudioIntent *s,G3AudioInterruption reason) {
    if (reason==G3AudioAppSuspended) return false; // delayed notice of normal scene suspension
    bool *flag=reason==G3AudioRouteInterruption ? &s->routeInterrupted : &s->interrupted;
    if (*flag) return false;
    *flag=true;
    ++s->revision;
    return true;
}
// A running game can resume after an interruption even without ShouldResume.
// An unmatched recommendation must not mute a running game or invalidate
// its pending retry. A route disconnect still needs a safe return.
static inline bool g3AudioEndInterruption(G3AudioIntent *s,G3AudioInterruption reason,
                                         bool shouldResume,bool authoritative) {
    if (reason==G3AudioAppSuspended) return false;
    if (reason==G3AudioRouteInterruption) {
        if (!s->routeInterrupted || !shouldResume) return false;
        s->routeInterrupted=false;
    } else {
        // After a priority rejection we may receive a recommendation or
        // a positive legacy Ended without a corresponding Began.
        bool eligible=s->awaitingSystem && (authoritative || shouldResume);
        if (!s->interrupted && !eligible) return false;
        s->interrupted=false;
        s->awaitingSystem=false;
    }
    ++s->revision;
    return true;
}
static inline bool g3AudioPrivateRoute(G3AudioIntent *s,bool lost) {
    if (lost==s->privateRouteLost && (lost || !s->routeInterrupted)) return false;
    s->privateRouteLost=lost;
    if (!lost) s->routeInterrupted=false;
    ++s->revision;
    return true;
}
// The UIKit adapter computes an exact set of AVAudioSession output UIDs.
// The state machine never interprets a different headset, a speaker, or a
// provisional/unknown route as the missing private output.
static inline bool g3AudioObserveRoute(G3AudioIntent *s,bool expectedPrivate,bool currentPrivate,
                                      bool exactReturn,bool allowReturn,bool anyOutput) {
    if (expectedPrivate && !currentPrivate) {
        (void)g3AudioPrivateRoute(s,true);
        return false;
    }
    if (s->privateRouteLost || s->routeInterrupted) {
        if (!allowReturn || !currentPrivate || !exactReturn) return false;
        (void)g3AudioPrivateRoute(s,false);
    }
    return anyOutput;
}

static inline void g3AudioMediaLost(G3AudioIntent *s) {
    s->mediaLost=true;
    ++s->revision;
}
static inline void g3AudioMediaReset(G3AudioIntent *s) {
    s->mediaLost=false;
    if(s->playing) s->mediaReset=true;
    ++s->revision;
}
static inline bool g3AudioWaitingForEligibility(G3AudioIntent *s) {
    if (s->awaitingSystem) return false;
    s->awaitingSystem=true;
    ++s->revision;
    return true;
}
static inline bool g3AudioExplicitUnmute(G3AudioIntent *s) {
    // A system-generated explicit user intent is not a normal game touch
    // and can't change the route or interrupt another session.
    if (!s->scene || !s->playing || s->interrupted || s->routeInterrupted ||
        s->privateRouteLost || s->mediaLost || s->awaitingSystem || !s->mediaReset)
        return false;
    s->mediaReset=false;
    ++s->revision;
    return true;
}
