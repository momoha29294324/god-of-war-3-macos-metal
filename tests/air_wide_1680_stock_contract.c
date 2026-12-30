// SPDX-License-Identifier: GPL-2.0-or-later
/* Independent 21:9 source contract: registration is not a resolve receipt. */
#include "../packaging/ios/AirWideRegistration.h"
#include "../packaging/ios/DualColorLayout.h"
#include "../packaging/ios/AirWideEopAudit.h"
#include <assert.h>
int main(void) {
    assert(g3AirWideBytes(1680,720,1792)==5505024);
    assert(!g3AirWideBytes(1680,720,1680));
    assert(!g3AirWideBytes(1680,720,1664));
    /* The observed pitch belongs to a 32-bit, single-sample VideoOut span.
     * Neither a pre-existing width nor plugging it into stock 2x proves the
     * actual following texture descriptor, mapping or producer. */
    assert(!g3DualColorBytes(1680,720,1792,false));
    assert(!g3DualColorBytes(1680,720,1792,true));
    assert(g3DualColorBytes(1680,720,1680,false)==10321920);
    assert(g3DualColorBytes(1280,720,1280,false)==7864320);
    assert(g3DualColorBytes(960,540,1024,true)==4718592);
    uint32_t eop[5]={0x504,0x1000,0x22000001,1,0};
    G3AirEopAudit a=g3AirEopAudit(0x47,6,eop);
    assert(g3AirEopExactShape(a));
    /* Valid packet syntax without a completed producer is not a release. */
    assert(!g3AirEopEligible(a,true,false,18,18));
    assert(!g3AirEopEligible(a,true,true,18,20));
    return 0;
}
