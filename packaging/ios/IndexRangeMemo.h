// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <string.h>
#include "VertexInput.h"
#define G3_INDEX_MEMO_BYTES 16384
typedef struct {
    uint32_t size,count,offset,last;
    _Alignas(4) unsigned char data[G3_INDEX_MEMO_BYTES];
} G3IndexRangeMemo;
// Caller supplies an immutable draw snapshot, never a live guest mapping.
static inline int g3IndexMemoBound(G3IndexRangeMemo *m,const void *p,uint32_t width,
                                   uint32_t n,uint32_t base,uint32_t *last,int *hit) {
    *hit=0;
    uint64_t bytes=(uint64_t)width*n;
    if (!p || (width!=2 && width!=4) || !n || bytes>sizeof m->data)
        return g3LastVertex(p,width,n,base,last);
    if (m->size==width && m->count==n && m->offset==base && !memcmp(p,m->data,(size_t)bytes)) {
        *last=m->last;
        *hit=1;
        return 1;
    }
    if (!g3LastVertex(p,width,n,base,last)) return 0;
    memcpy(m->data,p,(size_t)bytes);
    m->size=width; m->count=n; m->offset=base; m->last=*last;
    return 1;
}
