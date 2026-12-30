// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "Bootstrap.h"
#include <stdbool.h>
enum {G3AirRectWidth=1560,G3AirRectHeight=720,G3AirRectPitch=1664};
static inline bool g3AirRectGate(const G3Draw *d,unsigned vertices,unsigned instances,
    unsigned primitive,bool indexed,unsigned primary,unsigned secondary,unsigned pitch,
    unsigned pixels,unsigned attrib,unsigned db,bool dbAttached,bool restricted) {
    return d && d->address && d->vs==UINT64_C(0x2bde139b2d7fe5be) &&
        d->ps==UINT64_C(0x2bde139bde4ef56e) && d->width==G3AirRectWidth &&
        d->height==G3AirRectHeight && d->format==0x28828 &&
        vertices==3 && instances==1 && primitive==17 && !indexed && primary==15 && secondary==15 &&
        pitch==G3AirRectPitch && pixels==1277952 && (attrib&31u)==10 &&
        !((attrib>>12)&7u) && !((attrib>>15)&3u) && db==0x772 && !dbAttached && !restricted;
}
#if G3_AIR_WIDE_FIRST_RECT
bool g3AirWideDrawOnce(const G3Draw *,uint64_t);
bool g3AirWideFragment(uintptr_t,void *);
#endif
