// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirWideEopAudit.h"
#include <assert.h>
int main(void) {
    uint32_t p[5]={0x62f,0x1000,0x21000001,0xdeadbeef,0x1234};
    const uint32_t empty[1]={0};
    assert(!g3AirEopAudit(0x47,5,empty).complete);
    assert(!g3AirEopAudit(0x48,6,empty).complete);
    assert(!g3AirEopAudit(0x47,6,0).complete);
    G3AirEopAudit a=g3AirEopAudit(0x47,6,p);
    assert(a.complete && a.event_type==0x2f && a.event_index==6 &&
           a.source==1 && a.interrupt==1 && !a.release_shape && a.address_present && a.address_aligned);
    p[2]=0x82000001;
    assert(g3AirEopAudit(0x47,6,p).release_shape);
    p[2]=0xa2000001;
    assert(!g3AirEopAudit(0x47,6,p).release_shape);
    p[1]=1;
    assert(!g3AirEopAudit(0x47,6,p).address_aligned);
    p[0]=0x504; p[1]=0x1000; p[2]=0x22000001;
    a=g3AirEopAudit(0x47,6,p);
    assert(g3AirEopEligible(a,true,true,18,18));
    assert(!g3AirEopEligible(a,true,true,18,20) && !g3AirEopEligible(a,true,true,19,19));
    assert(!g3AirEopEligible(a,false,true,18,18) && !g3AirEopEligible(a,true,false,18,18));
    assert(g3AirBlankExact(1,-1,1,true,true,18,18));
    assert(!g3AirBlankExact(1,0,1,true,true,18,18) && !g3AirBlankExact(2,-1,1,true,true,18,18));
    assert(!g3AirBlankExact(1,-1,2,true,true,18,18) && !g3AirBlankExact(1,-1,1,true,true,18,20));
    G3AirLabelOwner owner={0};
    g3AirObserveOwner(&owner,false,16,0,64,3);
    g3AirObserveOwner(&owner,true,62,0,64,3);
    g3AirObserveOwner(&owner,true,0,1,64,3);
    assert(!owner.owner_count);
    g3AirObserveOwner(&owner,true,60,0,64,3);
    assert(owner.owner_count==1 && owner.owner_type==3);
    g3AirObserveOwner(&owner,true,60,60,4,2);
    assert(owner.owner_count==2 && !owner.owner_type);
    uint32_t wait[7]={0xc0053c00u,0x13,0x1000,1,0x44,0xff,0};
    assert(g3AirWaitSuccessor(wait,7,0x100001000ull,0x4444)==G3AirWaitSameSatisfied);
    assert(g3AirWaitSuccessor(wait,7,0x100001000ull,0x43)==G3AirWaitSameNotSatisfied);
    assert(g3AirWaitSuccessor(wait,7,0x100002000ull,0x44)==G3AirWaitDifferent);
    assert(g3AirWaitSuccessor(wait,6,0x100001000ull,0x44)==G3AirWaitMalformed);
    wait[1]=0x14;
    assert(g3AirWaitSuccessor(wait,7,0x100001000ull,0x44)==G3AirWaitSameNotSatisfied);
    wait[0]=0xc0051000u;
    assert(g3AirWaitSuccessor(wait,7,0x100001000ull,0x44)==G3AirWaitOther);
    uint32_t copied[]={0x80000000u,0xc0053c00u,0x13,0x1000,1,0x44,0xff,0,0x80000000u};
    G3AirWaitCandidates c=g3AirWaitIngress(copied,9);
    assert(c.complete && c.count==1 && g3AirWaitSuccessor(c.wait[0],7,0x100001000ull,0x44)==G3AirWaitSameSatisfied);
    assert(!g3AirWaitIngress(copied,7).complete && !g3AirWaitIngress(copied,2049).complete);
    copied[0]=0;
    assert(!g3AirWaitIngress(copied,9).complete);
    return 0;
}
