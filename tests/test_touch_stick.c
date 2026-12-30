// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/TouchStick.h"
#include "../packaging/ios/PadSwipe.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    assert(g3_touch_lane(12,800,false,false,false)==G3TouchLeft);
    assert(g3_touch_lane(400,800,false,true,false)==G3TouchRight);
    assert(g3_touch_lane(750,800,true,true,true)==G3TouchButton);
    assert(g3_touch_lane(750,800,false,true,true)==G3TouchIgnored);
    assert(g3_touch_lane(-1,800,false,false,false)==G3TouchIgnored);
    G3StickTravel movement=g3_touch_travel(false,false,1);
    G3StickTravel tablet=g3_touch_travel(true,false,1);
    assert(movement.radius==61.6);
    assert(tablet.radius==60 && tablet.full==48 && tablet.dead==6);
    G3StickPoint left={5,150}, right={795,150};
    G3StickPoint out=g3_touch_stick(&left,left,movement);
    assert(g3_touch_axis(out.x)==128 && g3_touch_axis(out.y)==128);
    out=g3_touch_stick(&left,(G3StickPoint){5,154},movement);
    assert(out.y==0);
    out=g3_touch_stick(&left,(G3StickPoint){5,150+61.6*.20},movement);
    assert(fabs(out.y-pow(.13/.64,.30))<1e-12);
    out=g3_touch_stick(&left,(G3StickPoint){-65,150},movement);
    assert(out.x==-1 && left.x==5 && g3_touch_axis(out.x)==0);
    out=g3_touch_stick(&right,(G3StickPoint){795,70},tablet);
    assert(out.y==-1 && right.y==130 && g3_touch_axis(out.y)==0);
    out=g3_touch_stick(&right,(G3StickPoint){795,175},tablet);
    assert(out.y>.9 && out.y<1);
    out=g3_touch_stick(&right,(G3StickPoint){795,220},tablet);
    assert(out.y==1 && right.y==160 && g3_touch_axis(out.y)==255);
    out=g3_touch_stick(&right,(G3StickPoint){825,190},tablet);
    assert(out.x>0 && out.y>0 && fabs(out.x-out.y)<1e-12);
    // Full tilt, the visible ring and travel back to neutral are distinct.
    for (int i=0;i<2;i++) {
        double scale=i ? 1.45 : 1;
        G3StickTravel walk=g3_touch_travel(false,true,scale);
        G3StickTravel dodge=g3_touch_travel(true,true,scale);
        assert(walk.radius==61.6*scale);
        G3StickPoint center={100,100};
        out=g3_touch_stick(&center,(G3StickPoint){104,100},walk);
        assert(!out.x && !out.y);
        out=g3_touch_stick(&center,(G3StickPoint){108,100},walk);
        assert(out.x>0 && out.x<1 && center.x==100);
        out=g3_touch_stick(&center,(G3StickPoint){140,100},walk);
        assert(out.x==1 && center.x==100);
        out=g3_touch_stick(&center,(G3StickPoint){100,100},walk);
        assert(!out.x && !out.y);
        for (int n=0;n<6;n++) {
            out=g3_touch_stick(&center,(G3StickPoint){116,100},walk);
            assert(out.x==1 && center.x==100);
            out=g3_touch_stick(&center,(G3StickPoint){84,100},walk);
            assert(out.x==-1 && center.x==100);
        }
        // Move 25 pt past the ring along a 3:4 diagonal, then pull back.
        double d=walk.radius+25;
        out=g3_touch_stick(&center,(G3StickPoint){100+.6*d,100+.8*d},walk);
        assert(fabs(center.x-115)<1e-9 && fabs(center.y-120)<1e-9);
        assert(fabs(out.x-.6)<1e-9 && fabs(out.y-.8)<1e-9);
        out=g3_touch_stick(&center,(G3StickPoint){115,120},walk);
        assert(!out.x && !out.y);
        out=g3_touch_stick(&center,(G3StickPoint){99,120},walk);
        assert(g3_touch_axis(out.x)==0 && g3_touch_axis(out.y)==128);

        G3StickPoint finger={600,100};
        out=g3_touch_stick(&finger,(G3StickPoint){604,100},dodge);
        assert(!out.x && g3_touch_short_tap(.15,4,dodge.dead));
        out=g3_touch_stick(&finger,(G3StickPoint){605,100},dodge);
        assert(out.x==1 && !g3_touch_short_tap(.15,5,dodge.dead));
        out=g3_touch_stick(&finger,(G3StickPoint){660,100},dodge);
        assert(out.x==1 && finger.x==660-dodge.radius);
        out=g3_touch_stick(&finger,(G3StickPoint){648,100},dodge);
        assert(out.x==-1 && g3_touch_axis(out.x)==0);
        out=g3_touch_stick(&finger,(G3StickPoint){finger.x+6,finger.y-8},dodge);
        assert(fabs(out.x-.6)<1e-12 && fabs(out.y+.8)<1e-12);
    }
    G3PadSwipe flick={.startedMS=UINT32_MAX-19,.active=true};
    assert(g3_pad_swipe_live(flick,99) && !g3_pad_swipe_live(flick,100));
    assert(g3_touch_near_button(96,26) && !g3_touch_near_button(96.01,26));
    assert(g3_touch_short_tap(.35,4.2,4.3));
    assert(!g3_touch_short_tap(.351,0,4.3));
    assert(!g3_touch_short_tap(.15,4.4,4.3));
    assert(g3_touch_double(.2,48,1));
    assert(!g3_touch_double(.201,0,1) && !g3_touch_double(.10,48.01,1));
    puts("GOW3 floating stick and tap guards: passed");
}
