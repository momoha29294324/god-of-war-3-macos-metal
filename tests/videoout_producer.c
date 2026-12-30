// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/VideoOutProducer.h"
#include <assert.h>

int main(void) {
    G3VideoProducer p={0}; G3VideoVersion v,w;
    G3VideoExpectation expect,old; G3VideoRead read,repeat;
    G3VideoDependency wait,same={1,0,0},other={1,7,11};
    assert(g3VideoRegister(&p.order,0,1) && !g3VideoRegister(&p.order,1,1));
    uint64_t generation=p.order.slots[0].generation;
    assert(g3VideoJobAccept(&p)==1 && g3VideoJobAccept(&p)==2);
    assert(!g3VideoExpect(&p,0,0,generation,&expect) && !g3VideoExpect(&p,3,0,generation,&expect));
    assert(g3VideoExpect(&p,1,0,generation,&expect) && expect.prefix==2);
    assert(!g3VideoJobBegin(&p,2) && g3VideoJobBegin(&p,1));
    assert(!g3VideoProducerWrite(&p,2,0,generation,&v));
    assert(g3VideoProducerWrite(&p,1,0,generation,&v));
    assert(!g3VideoProducerEnqueued(&p,1,v,same));
    assert(g3VideoProducerSeal(&p,1,v));
    assert(!g3VideoJobEnd(&p,1) && !g3VideoAcquireExpected(&p,expect,1,&wait,&read));
    assert(g3VideoProducerEnqueued(&p,1,v,same) && g3VideoJobEnd(&p,1));
    assert(!g3VideoAcquireExpected(&p,expect,1,&wait,&read)); // pending earlier-than-flip job
    assert(g3VideoJobBegin(&p,2) && g3VideoJobEnd(&p,2));
    assert(!g3VideoAcquireExpected(&p,expect,2,&wait,&read)); // no cross-queue signal
    assert(g3VideoAcquireExpected(&p,expect,1,&wait,&read) && !wait.queue);
    assert(g3VideoAcquireExpected(&p,expect,1,&wait,&repeat)); // repeated flip, independent reader
    assert(g3VideoJobAccept(&p)==3 && g3VideoJobBegin(&p,3));
    assert(!g3VideoProducerWrite(&p,3,0,generation,&w));
    assert(!g3VideoRegister(&p.order,0,2));
    assert(g3VideoRelease(&p.order,read) && !g3VideoRelease(&p.order,read));
    assert(!g3VideoProducerWrite(&p,3,0,generation,&w));
    assert(g3VideoRelease(&p.order,repeat) && g3VideoProducerWrite(&p,3,0,generation,&w));
    assert(!g3VideoAcquireExpected(&p,expect,1,&wait,&read)); // later overwrite
    assert(g3VideoProducerSeal(&p,3,w) && g3VideoProducerEnqueued(&p,3,w,other));
    assert(g3VideoExpect(&p,3,0,generation,&old) && !g3VideoAcquireExpected(&p,old,2,&wait,&read));
    assert(g3VideoJobEnd(&p,3) && g3VideoAcquireExpected(&p,old,2,&wait,&read));
    assert(wait.event==7 && wait.value==11 && g3VideoRelease(&p.order,read));
    assert(g3VideoRegister(&p.order,0,2) && !g3VideoAcquireExpected(&p,old,2,&wait,&read));
    assert(!g3VideoProducerSeal(&p,3,w) && !g3VideoProducerEnqueued(&p,3,w,other));
}
