// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/GameFPS.h"
#include <assert.h>
int main(void) {
    assert(!g3VideoOutSize(0,720) && !g3VideoOutSize(1280,0));
    uint64_t resolution=g3VideoOutSize(1920,1080);
    assert((resolution>>32)==1920 && (uint32_t)resolution==1080);
    assert(g3HudShortEdge(g3VideoOutSize(1280,720))==720);
    assert(g3HudShortEdge(g3VideoOutSize(960,540))==540);
    assert(g3HudShortEdge(g3VideoOutSize(1080,1920))==1080);
    assert(!g3HudShortEdge(g3VideoOutSize(0,1920)) && !g3HudShortEdge(0));
    _Atomic(unsigned) slots=0;
    slots|=1u<<1; slots|=1u<<1; slots|=1u<<15;
    assert(!g3TakeRenderedSlot(&slots,-1) && !g3TakeRenderedSlot(&slots,16));
    assert(!g3TakeRenderedSlot(&slots,0));
    assert(g3TakeRenderedSlot(&slots,1) && !g3TakeRenderedSlot(&slots,1));
    assert(g3TakeRenderedSlot(&slots,15) && !slots);
    G3FPSSample prev={150,10};
    assert(g3GameFPS(&prev,210,11)==60);
    assert(g3GameFPS(&prev,210,12)==0); // redraws or a stalled game
    assert(g3GameFPS(&prev,240,13.5)==20); // delayed UI timer
    assert(g3GameFPS(&prev,241,13.5)<0);
    assert(g3GameFPS(&prev,240,15)<0);
}
