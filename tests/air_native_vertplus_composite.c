// SPDX-License-Identifier: GPL-2.0-or-later
#include "AirNativeVertPlusComposite.h"
#include <assert.h>
#include <string.h>
int main(void) {
    const float exact[]={-1,-.75f,.99f,0,960, -1,.75f,.99f,0,0,
                         1,-.75f,.99f,1280,960, 1,.75f,.99f,1280,0};
    float verts[20];
    memcpy(verts,exact,sizeof exact);
    const G3AirVertPlusComposite good={1280,960,1280,960,4,0,0x28e28,10,
        0x6d2dc8a4d84593a1ULL,0x6d2dc8a47f6d9c23ULL,true};
    G3AirVertPlusComposite bad=good;
    bad.sceneAuthorized=false;
    assert(!g3AirVertPlusExpandComposite(bad,verts) && !memcmp(verts,exact,sizeof exact));
    bad=good;bad.ps^=1;
    assert(!g3AirVertPlusExpandComposite(bad,verts));
    bad=good;bad.slot=16;
    assert(!g3AirVertPlusExpandComposite(bad,verts));
    bad=good;bad.source_height=720;
    assert(!g3AirVertPlusExpandComposite(bad,verts));
    verts[19]=1;
    assert(!g3AirVertPlusExpandComposite(good,verts));
    memcpy(verts,exact,sizeof exact);
    assert(g3AirVertPlusExpandComposite(good,verts));
    for(unsigned i=0;i<20;++i)
        assert(i%5==1 ? verts[i]==(i/5&1?1:-1) : verts[i]==exact[i]);
    assert(!g3AirVertPlusExpandComposite(good,verts)); // nonmatching next rectangle
}
