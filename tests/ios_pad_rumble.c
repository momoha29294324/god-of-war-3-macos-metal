// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/PadRumble.h"
#include <assert.h>
#include <math.h>

int main(void) {
    const uint64_t start = UINT64_C(5000000000);
    // Identical game reports before, during and after a controller connection.
    G3Rumble phone = g3RumbleRequest(255,128,start,false,false,true);
    assert(phone.target == G3RumblePhone && phone.intensity == 1);
    assert(fabsf(phone.sharpness - .502f) < .001f);
    G3Rumble pad = g3RumbleRequest(255,128,start,true,true,true);
    assert(pad.target == G3RumbleController);
    assert(pad.intensity == phone.intensity && pad.sharpness == phone.sharpness);
    G3Rumble reduced = g3RumbleAtStrength(pad,35);
    assert(reduced.target == G3RumbleController && reduced.intensity == .35f);
    assert(reduced.sharpness == pad.sharpness && reduced.deadline == pad.deadline);
    assert(g3RumbleAtStrength(pad,0).target == G3RumbleOff);
    assert(g3RumbleAtStrength(pad,150).intensity == 1);
    assert(g3RumbleRequest(255,128,start,true,false,true).target == G3RumbleOff);
    assert(g3RumbleRequest(255,128,start,false,false,true).target == G3RumblePhone);

    // A Mac or iPad without a built-in actuator still drives a physical pad.
    assert(g3RumbleRequest(255,0,start,false,false,false).target == G3RumbleOff);
    pad = g3RumbleRequest(64,0,start,true,true,false);
    assert(pad.target == G3RumbleController && pad.sharpness == 0);
    assert(fabsf(pad.intensity - .251f) < .001f);
    phone = g3RumbleRequest(0,128,start,false,false,true);
    assert(phone.sharpness == 1 && fabsf(phone.intensity - .502f) < .001f);
    reduced = g3RumbleAtStrength(phone,50);
    assert(reduced.target == G3RumblePhone && reduced.intensity == phone.intensity / 2);
    assert(g3RumbleAtStrength(phone,100).intensity == phone.intensity);
    assert(g3RumbleAtStrength(phone,0).target == G3RumbleOff);

    // Late delivery consumes the safety window. Only another report extends it.
    assert(g3RumbleRemaining(phone,start + 250000000) == .75);
    assert(g3RumbleRemaining(phone,start + 1000000000) == 0);
    assert(g3RumbleRemaining(phone,start + 1100000000) == 0);
    phone = g3RumbleRequest(0,128,start + 750000000,false,false,true);
    assert(g3RumbleRemaining(phone,start + 1000000000) == .75);
    for (int connected = 0; connected <= 1; ++connected) {
        G3Rumble stop = g3RumbleRequest(0,0,start,connected,true,true);
        assert(stop.target == G3RumbleOff && !stop.intensity && !stop.sharpness);
        assert(g3RumbleRemaining(stop,start) == 0);
    }
}
