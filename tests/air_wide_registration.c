// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirWideRegistration.h"
#include <assert.h>
int main(void){
    uint64_t n=g3AirWideBytes(1560,720,1664);
    assert(n==5111808 && g3AirWideBytes(1440,720,1536)==4718592);
    assert(!g3AirWideBytes(1560,720,1536));
    const uint64_t pool=7449083904;
    G3AirWideSpan s[3];
    for(unsigned i=0;i<3;i++){
        uint64_t offset=(uint64_t)i*n, v=offset+UINT64_C(0x7000000000);
        s[i]=(G3AirWideSpan){v,v,v+n,offset,offset,n};
    }
    assert(g3AirWideSpans(s,n,pool)); assert(!g3AirWideSpans(s,n,pool+1));
    --s[1].vhi;assert(!g3AirWideSpans(s,n,pool)); ++s[1].vhi;
    s[1].phys=s[1].plo=0;assert(!g3AirWideSpans(s,n,pool));
}
