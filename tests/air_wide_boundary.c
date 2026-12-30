// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirWideBoundary.h"
#include <assert.h>
int main(void) {
    G3WideBoundary d={.width=1560,.height=720,.instances=1,.primitive=17,.vertices=3,
        .clear=3,.db_info=7,.stencil_info=1,.depth_write=0x10000,.stencil_write=0x20000};
    assert(g3WideBoundaryRole(d)==G3WideDepthClear);
    d.stencil_write=0;
    assert(g3WideBoundaryRole(d)==G3WideUnknown);
    G3WideBoundary c={.width=780,.height=360,.pitch=832,.format=0x28e28,.instances=1,.primitive=4,
        .vertices=3,.mask=15,.mask2=15,.depth_control=0x30,.color=0x10000,.vs=1,.ps=2,
        .texture_format=10,.texture_word=0x94a00f2e,.texture_word8=0x100012,.texture_word10=0x2500000};
    assert(g3WideBoundaryRole(c)==G3WideHalfColor);
    c.indexed=1;
    assert(g3WideBoundaryRole(c)==G3WideUnknown);
    c.indexed=0;c.width=720;
    assert(g3WideBoundaryRole(c)==G3WideUnknown);
    c.mask=c.mask2=255;c.color2=c.color;
    assert(g3WideBoundaryRole(c)==G3WideUnknown);
    c.color2=0x20000;
    assert(g3WideBoundaryRole(c)==G3WideDualColor);
    c.mask=c.mask2=15;c.depth_control=0x76;c.format=0x60710;c.depth_write=0x10000;c.texture_word=0xe4110204;
    assert(g3WideBoundaryRole(c)==G3WideDepthReduce);
    c.cs=0x2bde139b09d577bcull;
    assert(g3WideBoundaryRole(c)==G3WideLayoutCopy);
    return 0;
}
