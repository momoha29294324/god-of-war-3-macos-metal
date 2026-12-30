// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "GuestAux.h"
#include <string.h>

static inline unsigned g3AirTitlePSRoute(uint64_t program,const char *alias) {
    if (!alias) return 0;
    if (program==0xeb50917148e7d775ULL && !strcmp(alias,"g3_eb50917148e7d775_1")) return 1;
    if (program==0xb82b5d27788ca516ULL && !strcmp(alias,"g3_b82b5d27788ca516_1")) return 2;
    if (program==0x37a92f12625e805dULL && !strcmp(alias,"g3_37a92f12625e805d_2")) return 3;
    return 0;
}

// Observe the shared scene writer. A diagnostic must never repair its own input.
static inline bool g3AirTitleFragmentAux(const G3GuestAux *aux,unsigned route,size_t width,size_t height,
                                         unsigned base,unsigned buffers,unsigned images,unsigned samplers) {
    static const unsigned expectImages[]={0,3,2,4},expectSamplers[]={0,2,1,3};
    const uint32_t scene=1680u|(720u<<16);
    return aux && route>=1 && route<=3 && width==1680 && height==720 && !base && buffers==1 &&
        images==expectImages[route] && samplers==expectSamplers[route] &&
        aux->sceneSize==scene && aux->logicalSceneSize==scene;
}
