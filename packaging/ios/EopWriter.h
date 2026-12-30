// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
// For diagnostics only. These are render-target write observations; no texture
// ownership/retention and no CPU/compute/alias authority is implied.
typedef struct { uint64_t job,storage,write; unsigned slot; uint64_t snapshot; } G3ObservedWriter;
typedef struct { uint64_t storage[16],write[16],job[16]; } G3ObservedSlots;
static inline void g3ObservedBind(G3ObservedSlots *p,unsigned s) {
    if (s>=16) return;
    if (p->storage[s]!=UINT64_MAX) ++p->storage[s];
    p->write[s]=p->job[s]=0;
}
static inline void g3ObservedWrite(G3ObservedSlots *p,unsigned s,uint64_t job) {
    if (s>=16) return;
    if (p->write[s]!=UINT64_MAX) ++p->write[s];
    p->job[s]=job;
}
static inline G3ObservedWriter g3ObservedWriter(const G3ObservedSlots *p,uint64_t job) {
    G3ObservedWriter r={.job=job,.slot=16};
    if (!job) return r;
    for (unsigned s=0;s<16;s++) if (p->job[s]==job && p->storage[s] && p->write[s]) {
        if (r.slot<16 || p->storage[s]==UINT64_MAX || p->write[s]==UINT64_MAX)
            return (G3ObservedWriter){.job=job,.slot=16};
        r=(G3ObservedWriter){.job=job,.storage=p->storage[s],.write=p->write[s],.slot=s};
    }
    return r;
}
static inline int g3ObservedMatches(const G3ObservedSlots *p,G3ObservedWriter v,int s) {
    return s>=0 && s<16 && (unsigned)s==v.slot && v.job && p->job[s]==v.job &&
           v.storage && p->storage[s]==v.storage && v.write && p->write[s]==v.write;
}
