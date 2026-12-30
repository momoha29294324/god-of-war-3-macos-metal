// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirTitleFragmentAux.h"
#include <assert.h>

int main(void) {
    G3GuestAux aux={.logicalImageSizes={8|(8u<<16),256|(256u<<16)}};
    unsigned route=g3AirTitlePSRoute(0xeb50917148e7d775ULL,"g3_eb50917148e7d775_1");
    assert(route==1 && !g3AirTitleFragmentAux(&aux,route,1680,720,0,1,3,2));
    assert(g3GuestScene(&aux,1680,720));
    const G3GuestAux original=aux;
    assert(g3AirTitleFragmentAux(&aux,route,1680,720,0,1,3,2));
    assert(!g3AirTitleFragmentAux(&aux,route,1280,720,0,1,3,2));
    assert(!g3AirTitleFragmentAux(&aux,route,1560,720,0,1,3,2));
    assert(!g3AirTitleFragmentAux(&aux,route,1680,720,1,1,3,2));
    assert(!g3AirTitleFragmentAux(&aux,route,1680,720,0,1,4,2));
    assert(!g3AirTitlePSRoute(0xeb50917148e7d775ULL,"g3_eb50917148e7d775_0"));
    assert(!g3AirTitlePSRoute(0xeb50917148e7d775ULL,"g3_b82b5d27788ca516_1"));
    assert(!g3AirTitlePSRoute(0xeb50917148e7d775ULL,NULL));
    route=g3AirTitlePSRoute(0xb82b5d27788ca516ULL,"g3_b82b5d27788ca516_1");
    assert(route==2 && g3AirTitleFragmentAux(&aux,route,1680,720,0,1,2,1));
    route=g3AirTitlePSRoute(0x37a92f12625e805dULL,"g3_37a92f12625e805d_2");
    assert(route==3 && g3AirTitleFragmentAux(&aux,route,1680,720,0,1,4,3));
    assert(!memcmp(&original,&aux,sizeof(aux)));
    assert(g3GuestDimensions(&aux,1680,720,1280,720));
    assert(!g3AirTitleFragmentAux(&aux,route,1680,720,0,1,4,3));
}
