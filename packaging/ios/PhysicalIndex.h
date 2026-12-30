// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "third_party/nxnative/dm/gfx/nvn/nvn_hmap.h"

// Private adapter for the allocation hooks used in nxnative's original
// vrange routines. Preserve the upstream fatal allocation policy.
static inline void *g3RangeGrow(void *p,size_t n,const char *label) {
    (void)label;
    void *out=realloc(p,n);
    if (!out) abort();
    return out;
}
#define MDIE(...) abort()
#define realloc_or_die g3RangeGrow
#include "third_party/nxnative/dm/gfx/nvn/vrange.inc"
#undef realloc_or_die
#undef MDIE

// One worker and one table, indexed by physical offset. Objects are stable
// through removal. Using a physical address as the key would lose aliases.
enum { G3BufferRange=1, G3ImageRange, G3TargetRange, G3WritebackRange };
typedef struct {
    uint64_t lo,hi,lastRead,lastWrite,version,visit,pendingLabel;
    uintptr_t guest;
    unsigned kind,invalidation; // First writer that made this owner stale.
} G3Span;
typedef struct { vrange_tab table; uint64_t capacity,visit; } G3PhysicalIndex;

static inline int g3IndexInit(G3PhysicalIndex *t,uint64_t capacity) {
    if (!capacity || capacity>(1ull<<40)) return 0;
    t->capacity=capacity;
    nvn_hm_init(&t->table.cells,sizeof(uint64_t));
    nvn_hm_init(&t->table.map,sizeof(uint64_t));
    return 1;
}
static inline void g3FreeCell(void *value) {
    vrange_cell *cell=value;
    free(cell->e);
    free(cell);
}
static inline void g3IndexDestroy(G3PhysicalIndex *index) {
    vrange_tab *t=&index->table;
    nvn_hm_clear(&t->cells,g3FreeCell);
    free(t->cells.keys); free(t->cells.vals);
    free(t->map.keys); free(t->map.vals);
    free(t->large); free(t->ent);
    *index=(G3PhysicalIndex){0};
}
static inline int g3IndexUpdate(G3PhysicalIndex *t,G3Span *r,int add) {
    uint64_t key=(uintptr_t)r;
    if (!add) return vrange_del(&t->table,key,NULL,NULL);
    if (r->lo>=r->hi || r->hi>t->capacity) return 0;
    return vrange_put(&t->table,key,t,r->lo,r->hi);
}

typedef void (^G3Hit)(G3Span *);
// vrange_overlaps stops at the first overlap. Writers must update *all*
// overlapping views. Follow the same large-query and large-item paths,
// deduplicating views that span cell boundaries.
static inline void g3IndexVisit(G3PhysicalIndex *index,uint64_t lo,uint64_t bytes,G3Hit hit) {
    vrange_tab *t=&index->table;
    if (!t->n || !bytes || bytes>UINT64_MAX-lo) return;
    uint64_t hi=lo+bytes,c0=lo>>VRANGE_SHIFT,c1=(hi-1)>>VRANGE_SHIFT;
    uint64_t stamp=++index->visit;
    if (c1-c0+1>VRANGE_LARGE_CELLS) {
        for (size_t i=0;i<t->n;i++)
            if (t->ent[i].lo<hi && t->ent[i].hi>lo) hit((G3Span *)(uintptr_t)t->ent[i].key);
        return;
    }
    for (size_t i=0;i<t->large_n;i++)
        if (t->large[i].lo<hi && t->large[i].hi>lo) hit((G3Span *)(uintptr_t)t->large[i].key);
    for (uint64_t c=c0;c<=c1;c++) {
        const vrange_cell *cell=nvn_hm_get(&t->cells,&c);
        if (!cell) continue;
        for (uint32_t i=0;i<cell->n;i++) {
            const vrange_item *e=cell->e+i;
            if (e->lo>=hi || e->hi<=lo) continue;
            G3Span *r=(G3Span *)(uintptr_t)e->key;
            if (r->visit==stamp) continue;
            r->visit=stamp;
            hit(r);
        }
    }
}
