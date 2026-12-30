// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AudioSessionPolicy.h"
#include "../packaging/ios/AudioPacePolicy.h"
#include <assert.h>

static G3AudioIntent playing(void) {
    G3AudioIntent s={0};
    assert(g3AudioSetScene(&s,true) && !g3AudioWantsOutput(s));
    assert(g3AudioSetPlaying(&s,true) && g3AudioWantsOutput(s));
    return s;
}

int main(void) {
    G3AudioIntent s=playing();
    uint64_t play=s.revision;
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption) && !g3AudioWantsOutput(s) && s.revision>play);
    assert(!g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(g3AudioSetScene(&s,false) && g3AudioSetScene(&s,true));
    assert(!g3AudioWantsOutput(s) && !g3AudioExplicitUnmute(&s)); // active call
    assert(!g3AudioBeginInterruption(&s,G3AudioAppSuspended) && !g3AudioWantsOutput(s));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,true,false) && g3AudioWantsOutput(s));
    assert(!g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,false)); // stale duplicate
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(g3AudioSetScene(&s,false));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,true,false) && !g3AudioWantsOutput(s));
    assert(g3AudioSetScene(&s,true) && g3AudioWantsOutput(s));

    assert(g3AudioObserveRoute(&s,true,true,true,false,true));
    assert(!g3AudioObserveRoute(&s,true,false,false,false,true)); // speaker after private unplug
    assert(!g3AudioObserveRoute(&s,true,false,false,true,false)); // unknown output not a safe return
    assert(!g3AudioObserveRoute(&s,true,true,false,true,true)); // different headset not consent
    assert(!g3AudioObserveRoute(&s,true,true,true,false,true)); // stale snapshot not new event
    assert(g3AudioBeginInterruption(&s,G3AudioRouteInterruption));
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(!g3AudioExplicitUnmute(&s));
    assert(g3AudioObserveRoute(&s,true,true,true,true,true) && !g3AudioWantsOutput(s)); // exact return preserves call
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,true,true) && g3AudioWantsOutput(s));
    assert(g3AudioPrivateRoute(&s,true));
    assert(!g3AudioEndInterruption(&s,G3AudioRouteInterruption,true,true) && !g3AudioWantsOutput(s));
    assert(g3AudioPrivateRoute(&s,false) && g3AudioWantsOutput(s));

    // iOS 27: music interrupted play, then two negative recommendations
    // arrived just before the game became active again.
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(g3AudioSetScene(&s,false));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,true));
    uint64_t ended=s.revision;
    assert(!g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,true) && s.revision==ended);
    assert(!g3AudioWantsOutput(s));
    assert(g3AudioSetScene(&s,true) && g3AudioWantsOutput(s));
    // iOS 26: a matching Ended without ShouldResume also releases game audio.
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,false) && g3AudioWantsOutput(s));
    assert(!g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,true) && g3AudioWantsOutput(s));

    assert(g3AudioBeginInterruption(&s,G3AudioRouteInterruption));
    assert(!g3AudioEndInterruption(&s,G3AudioRouteInterruption,false,true) && !g3AudioWantsOutput(s));
    assert(g3AudioObserveRoute(&s,true,true,true,true,true) && g3AudioWantsOutput(s));
    assert(g3AudioWaitingForEligibility(&s) && !g3AudioWantsOutput(s));
    assert(!g3AudioExplicitUnmute(&s));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,true,true) && g3AudioWantsOutput(s));

    assert(g3AudioWaitingForEligibility(&s));
    assert(!g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,false) && !g3AudioWantsOutput(s));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,true,false) && g3AudioWantsOutput(s));

    g3AudioMediaLost(&s);
    assert(!g3AudioExplicitUnmute(&s) && !g3AudioWantsOutput(s));
    g3AudioMediaReset(&s);
    assert(!g3AudioWantsOutput(s) && s.mediaReset);
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,false,true) && !g3AudioWantsOutput(s));
    assert(g3AudioPrivateRoute(&s,true) && !g3AudioExplicitUnmute(&s));
    assert(g3AudioPrivateRoute(&s,false) && !g3AudioWantsOutput(s));
    assert(g3AudioExplicitUnmute(&s) && g3AudioWantsOutput(s));
    assert(g3AudioBeginInterruption(&s,G3AudioSystemInterruption));
    assert(g3AudioSetPlaying(&s,false) && !g3AudioWantsOutput(s));
    assert(g3AudioSetPlaying(&s,true) && !g3AudioWantsOutput(s));
    assert(g3AudioEndInterruption(&s,G3AudioSystemInterruption,true,true) && g3AudioWantsOutput(s));

    assert(g3AudioReserve(256)==8 && g3AudioReserve(2048)==1);
    assert(g3AudioWake(100,0,100)==100);
    assert(g3AudioWake(100,95,100)==180);
    assert(g3AudioWake(200,95,100)==200);
}
