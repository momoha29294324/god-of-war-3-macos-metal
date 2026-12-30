// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirWide1680Metadata.h"
#include "../packaging/ios/AirWideEopAudit.h"
#include "../packaging/ios/TileLayout.h"
#include <assert.h>
int main(void) {
    uint32_t c[0x400]={0};
    G3Air1680Draw x=g3Air1680Draw(c);
    assert(x.pitch==8 && x.tiles==64 && !x.color && !x.color2 && !x.depth_read && !x.depth_write);
    c[0x319]=223; c[0x31a]=42; c[0x318]=9; c[0x327]=8;
    c[0x13]=12; c[0x15]=17; c[0x200]=0x135; c[0x31d]=0x101;
    x=g3Air1680Draw(c);
    assert(x.pitch==1792 && x.tiles==2752 && x.color && x.color2 && x.depth_read && x.depth_write);
    assert(x.depth==0x135 && x.attrib==0x101);
    unsigned stride=0,bytes=0;
    assert(g3_tile_layout(10,1680,720,1792,32,&stride,&bytes));
    assert(stride==7168 && bytes==5505024);
    assert(!g3_tile_layout(10,1680,720,1664,32,&stride,&bytes));
    assert(g3_tile_layout(10,1280,960,1280,32,&stride,&bytes) && stride==5120 && bytes==4915200);
    const uint64_t vs=UINT64_C(0x2bde139b2d7fe5be),ps=UINT64_C(0x2bde139bde4ef56e);
    const G3Air1680Draw first={.pitch=1792,.tiles=1376256,.format=0x28828,.attrib=0x1ca,
        .mask=15,.depth=0x772,.color=1};
    assert(g3AirNativeFirstRect(first,1680,720,17,3,1,0,vs,ps,1,false));
    assert(!g3AirNativeFirstRect(first,1560,720,17,3,1,0,vs,ps,1,false));
    assert(!g3AirNativeFirstRect(first,1680,720,17,3,1,0,vs,ps,0,false));
    assert(!g3AirNativeFirstRect(first,1680,720,17,3,1,1,vs,ps,1,false));
    assert(!g3AirNativeFirstRect(first,1680,720,17,3,1,0,vs,ps^1,1,false));
    G3Air1680Draw mutated=first; mutated.depth_read=1;
    assert(!g3AirNativeFirstRect(mutated,1680,720,17,3,1,0,vs,ps,1,false));
    mutated=first;mutated.pitch=1280;mutated.tiles=1228800;
    assert(g3AirNativeFirstRect(mutated,1280,960,17,3,1,0,vs,ps,1,true));
    assert(!g3AirNativeFirstRect(mutated,1280,960,17,3,1,0,vs,ps,1,false));
    assert(!g3AirNativeFirstRect(mutated,1280,720,17,3,1,0,vs,ps,1,true));
    mutated=first; mutated.color2=1;
    assert(!g3AirNativeFirstRect(mutated,1680,720,17,3,1,0,vs,ps,1,false));
    uint32_t s[0x400]={0},*t=s+0x10;
    assert(!g3Air1680Source(s).has_source && !g3Air1680Source(s).known_encoding);
    t[0]=1;t[1]=0x24a<<20;t[2]=(719u<<14)|1679u;t[3]=0xe4e10f2e;t[4]=1791u<<13;
    G3Air1680Source src=g3Air1680Source(s);
    assert(src.has_source && src.known_encoding && src.width==1680 && src.height==720 && src.pitch==1792);
    t[3]=0;assert(!g3Air1680Source(s).known_encoding);
    uint32_t p[5]={0x123,8,0x41000000,0,0};
    assert(!g3AirEopAudit(0x47,5,p).complete && !g3AirEopAudit(0x48,6,p).complete);
    G3AirEopAudit a=g3AirEopAudit(0x47,6,p);
    assert(a.complete && a.event_type==35 && a.source==2 && a.interrupt==1);
    assert(!g3AirEopExactShape(a)); // 1560's prior case is not assumed.
    assert(!g3AirEopMayInspect4(a,18)); // Source 2 is not a four-byte label.
    p[2]=0x22000000;
    a=g3AirEopAudit(0x47,6,p);
    assert(g3AirEopMayInspect4(a,18) && !g3AirEopExactShape(a));
    assert(!g3AirEopMayInspect4(a,19) && !g3AirEopMayInspect4(a,0));
    p[1]=12;
    assert(!g3AirEopMayInspect4(g3AirEopAudit(0x47,6,p),18));
    assert(!g3AirEopMayInspect4(g3AirEopAudit(0x47,5,p),18));

}
