// SPDX-License-Identifier: GPL-2.0-or-later
#include "AirNativeWorldProfile.h"
#include <assert.h>
int main(void) {
    size_t row=0;
    G3AirNativeWorldProfile h=g3AirNativeWorldProfile(1680,720);
    G3AirNativeWorldProfile v=g3AirNativeWorldProfile(1280,960);
    assert(g3AirNativeWorldScanoutRow(h,1680,720,&row)&&row==6912);
    assert(g3AirNativeWorldScanoutRow(v,1280,960,&row)&&row==5120);
    assert(!g3AirNativeWorldScanoutRow(v,1280,720,&row));
    assert(!g3AirNativeWorldScanoutRow(v,1680,720,&row));
    assert(!g3AirNativeWorldScanoutRow(h,1680,720,0));
    h.guestPitch=1680;
    assert(!g3AirNativeWorldScanoutRow(h,1680,720,&row));
    return 0;
}
