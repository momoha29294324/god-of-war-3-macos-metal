// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>
#include "AdaptiveScene.h"

static G3AdaptiveScene state;
static uint64_t now=1, draws, gpu, invalid;
static bool fastTopStep;
static unsigned ceiling=540;
static unsigned sourceFPS=60;

static unsigned frames(unsigned n,unsigned wallUs,unsigned gpuUs) {
    for (unsigned i=0;i<n;i++) {
        now+=wallUs*1000ull;
        gpu+=gpuUs*1000ull;
        g3AdaptiveStep(&state,ceiling,now,++draws,gpu,invalid,fastTopStep,sourceFPS);
    }
    return state.preset;
}

int main(void) {
    G3PlayExtent wide={1560,720}, tablet={1280,960};
    assert(g3SameSize(g3AdaptiveExtent(432,wide),(G3PlayExtent){936,432}));
    assert(g3SameSize(g3AdaptiveExtent(360,tablet),(G3PlayExtent){640,480}));
    assert(g3SameSize(g3AdaptiveExtent(540,wide),(G3PlayExtent){1170,540}));
    assert(g3AdaptiveStep(&state,ceiling,now,draws,gpu,invalid,fastTopStep,sourceFPS)==432);
    // A slow CPU alone cannot lower resolution. One GPU spike can't either.
    assert(frames(90,52070,8000)==432);
    assert(frames(1,160000,150000)==432);
    assert(frames(29,16667,10000)==432);
    // Same load as the phone log. No three-second wait to drop one level.
    assert(frames(11,52070,48020)==432);
    assert(frames(1,52070,48020)==360);
    assert(frames(61,60000,42000)==360);
    assert(frames(239,16667,9000)==360);
    assert(frames(1,16667,9000)==432);
    assert(frames(241,16667,9000)==540);
    assert(frames(241,16667,9000)==540);
    // Discard partial windows on pause, missing timestamps and repeat flips.
    assert(frames(6,44000,39000)==540);
    now+=5000000000ull;
    assert(frames(7,44000,39000)==540);
    ++invalid;
    assert(frames(7,44000,39000)==540);
    for (unsigned i=0;i<100;i++) {
        now+=20000000;
        assert(g3AdaptiveStep(&state,ceiling,now,draws,gpu,invalid,fastTopStep,sourceFPS)==540);
    }
    assert(frames(11,44000,39000)==540);
    assert(frames(1,44000,39000)==360);
    // A mixed pair only steps once. Mild pressure still uses long windows.
    assert(frames(482,16667,9000)==540);
    assert(frames(7,44000,39000)==540);
    assert(frames(6,23000,18000)==432);
    assert(frames(60,19000,15000)==432);
    assert(frames(1,19000,15000)==360);
    // Only the Mac top level reacts to two short ~50 FPS GPU bursts.
    assert(frames(482,16667,9000)==540);
    assert(frames(13,20000,14500)==540);
    fastTopStep=true;
    ++invalid;
    assert(frames(13,20000,10000)==540);
    assert(frames(6,20000,14500)==540);
    assert(frames(6,16667,9000)==540);
    assert(frames(11,20000,14500)==540);
    assert(frames(1,20000,14500)==432);
    assert(frames(13,20000,14500)==432);
    // A larger cap permits further promotions. A lower cap takes effect
    // even before enough new GPU samples have accumulated.
    state=(G3AdaptiveScene){0};
    ceiling=1080;
    assert(frames(241,16667,9000)==540);
    assert(frames(241,16667,9000)==720);
    assert(frames(241,16667,9000)==900);
    assert(frames(241,16667,9000)==1080);
    assert(frames(241,16667,9000)==1080);
    assert(frames(13,44000,39000)==720);
    ceiling=360;
    assert(frames(1,16667,9000)==360);
    assert(frames(241,16667,9000)==360);
    ceiling=180;
    assert(frames(1,16667,9000)==180);
    ceiling=1080;
    assert(frames(1,16667,9000)==432);

    // Use the live source cadence. Never count a fixed-step movie's
    // sample or a previous rate's accumulated pressure toward a new rate.
    fastTopStep=false;
    ceiling=720;
    state=(G3AdaptiveScene){.preset=720};
    assert(frames(61,9600,9140)==720);
    sourceFPS=120;
    assert(frames(60,9600,9140)==720);
    assert(frames(1,9600,9140)==540);
    assert(frames(61,16000,5200)==540); // CPU stall alone
    assert(frames(60,8750,7600)==540); // exactly at the slow threshold
    assert(frames(30,9000,7400)==540);
    sourceFPS=60;
    assert(frames(61,16667,9000)==540);
    sourceFPS=120;
    assert(frames(31,9000,7400)==540);
    assert(frames(30,9000,7400)==432);
    assert(frames(241,8333,5000)==432);
    assert(frames(239,8333,4600)==432);
    assert(frames(1,8333,4600)==540);
    assert(frames(6,12000,9000)==540);
    sourceFPS=80;
    assert(frames(13,12000,9000)==540);
    assert(frames(18,12000,9000)==540);
    assert(frames(60,14000,11200)==432);
    sourceFPS=120;
    fastTopStep=true;
    state=(G3AdaptiveScene){.preset=720};
    assert(frames(13,9600,9140)==540);
    sourceFPS=0;
    assert(frames(61,9600,9140)==540);
    sourceFPS=30;
    assert(frames(61,33333,9000)==540);
    G3PlayExtent fullHD=g3PlayExtent(1080,16,9), tall=g3PlayExtent(1080,4,3);
    assert(g3SameSize(fullHD,(G3PlayExtent){1920,1080}));
    assert(g3SameSize(tall,(G3PlayExtent){1920,1440}));
    assert(g3AdaptiveCeiling(tall)==1080);
    G3PlayExtent limits[]={fullHD,tall,{2736,1260},{941,539},{1358,736},{319,178},{1,1},{16384,16384}};
    for (unsigned i=0;i<sizeof(limits)/sizeof(*limits);i++) {
        G3PlayExtent limit=limits[i];
        unsigned max=g3AdaptiveCeiling(limit);
        unsigned level=max<360 ? max : 360;
        for (;;) {
            G3PlayExtent size=g3AdaptiveExtent(level,limit);
            assert(g3ValidScene(size) && size.width<=limit.width && size.height<=limit.height);
            if (level==max) { assert(g3SameSize(size,limit)); break; }
            unsigned up=g3AdaptiveLevel(level,max,true);
            assert(up>level && up<=max && g3AdaptiveLevel(up,max,false)==level);
            level=up;
        }
    }
    return 0;
}
