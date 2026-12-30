// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
typedef struct {uint64_t va,vlo,vhi,phys,plo,plen;} G3AirWideSpan;
static inline uint64_t g3AirWideBytes(unsigned w,unsigned h,unsigned pitch) {
    // For the separate Vert+ candidate, read a real pitch from VideoOut.
    // Bounds admit a checked observation, never assert a known stock pitch.
    if (w==1280 && h==960) return pitch>=w && pitch<=1536 && !(pitch&7)
        ? (uint64_t)pitch*h*4 : 0;
    if (h!=720 || !((w==1440 && pitch==1536)||(w==1560 && pitch==1664)||(w==1680 && pitch==1792))) return 0;
    return (uint64_t)pitch*768*4;
}
static inline bool g3AirWideWithin(uint64_t lo,uint64_t size,uint64_t address,uint64_t span) {
    return size && span && size<=UINT64_MAX-lo && address>=lo &&
       address-lo<=size && span<=size-(address-lo);
}
static inline bool g3AirWideSpans(const G3AirWideSpan s[3],uint64_t n,uint64_t pool) {
    if (!n || pool!=UINT64_C(7449083904)) return false;
    for (unsigned i=0;i<3;++i) {
        const G3AirWideSpan *a=s+i;
        if(!a->va || a->vhi<=a->vlo || !g3AirWideWithin(a->vlo,a->vhi-a->vlo,a->va,n) ||
            !g3AirWideWithin(0,pool,a->plo,a->plen) || !g3AirWideWithin(a->plo,a->plen,a->phys,n)) return false;
        for(unsigned j=0;j<i;++j) {
            const G3AirWideSpan *b=s+j;
            uint64_t v=a->va>b->va?a->va-b->va:b->va-a->va;
            uint64_t p=a->phys>b->phys?a->phys-b->phys:b->phys-a->phys;
            if(v<n || p<n) return false;
        }
    }
    return true;
}
#if G3_AIR_WIDE_REGISTRATION
bool g3AirWideInspect(const uintptr_t addresses[3],uint64_t span);
#endif
