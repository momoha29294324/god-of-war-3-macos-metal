// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/VideoOutOrder.h"
#include <assert.h>
int main(void) {
    G3VideoOrder o={0}; G3VideoVersion a,b; G3VideoRead r[16],invalid;
    G3VideoDependency same={1,0,0},cross={1,2,3},wait;
    assert(g3VideoRegister(&o,0,100) && !g3VideoRegister(&o,1,100));
    uint64_t gen=o.slots[0].generation;
    assert(g3VideoWrite(&o,0,gen,&a));
    assert(!g3VideoEnqueued(&o,a,same) && g3VideoSeal(&o,a));
    assert(!g3VideoAcquire(&o,a,1,&wait,r) && g3VideoEnqueued(&o,a,same));
    assert(!g3VideoAcquire(&o,a,2,&wait,r) && g3VideoAcquire(&o,a,1,&wait,r) && !wait.event);
    assert(g3VideoRelease(&o,r[0]) && !g3VideoRelease(&o,r[0]));
    assert(g3VideoWrite(&o,0,gen,&b) && !g3VideoSeal(&o,a) && !g3VideoEnqueued(&o,a,same));
    assert(!g3VideoAcquire(&o,a,1,&wait,r) && g3VideoSeal(&o,b) && g3VideoEnqueued(&o,b,cross));
    for(unsigned i=0;i<16;++i) {
        assert(g3VideoAcquire(&o,b,2,&wait,&r[i]) && wait.queue==1 && wait.event==2 && wait.value==3);
    }
    assert(!g3VideoAcquire(&o,b,2,&wait,&invalid));
    invalid=r[4]; ++invalid.version.write; assert(!g3VideoRelease(&o,invalid));
    for(unsigned i=16;i>1;--i) assert(g3VideoRelease(&o,r[i-1]));
    assert(!g3VideoWrite(&o,0,gen,&a) && !g3VideoRegister(&o,0,200));
    assert(g3VideoRelease(&o,r[0]) && g3VideoRegister(&o,0,200));
    assert(!g3VideoWrite(&o,0,gen,&a) && !g3VideoRelease(&o,r[0]));
    assert(!g3VideoAcquire(&o,b,1,&wait,r));
}
