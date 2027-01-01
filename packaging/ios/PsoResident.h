// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <TargetConditionals.h>
#include "third_party/nxnative/dm/gfx/nvn/nvn_hmap.h"

// Preserve the previous number of PSO owners without the whole-table cliff.
// The vendor map is exact and grows on demand. A bounded second-chance ring
// only chooses a single old entry under pressure; hits don't move list nodes.
#if TARGET_OS_OSX
enum { G3PsoResidentLimit=4096 };
#else
enum { G3PsoResidentLimit=1024 };
#endif
typedef struct G3PsoSlot {
    void *value;
    uint32_t index;
    bool recent;
    unsigned char key[];
} G3PsoSlot;
typedef struct {
    nvn_hmap map;
    G3PsoSlot **slots;
    uint32_t limit, capacity, hand;
} G3PsoResident;
typedef void (*G3PsoKeyGone)(void *, const void *);

static inline void g3PsoResidentInit(G3PsoResident *r, uint32_t keyBytes, uint32_t limit) {
    *r=(G3PsoResident){.limit=limit};
    nvn_hm_init(&r->map,keyBytes);
}
static inline void *g3PsoResidentGet(G3PsoResident *r,const void *key) {
    G3PsoSlot *s=nvn_hm_get(&r->map,key);
    if (!s) return NULL;
    if (!s->recent) s->recent=true;
    return s->value;
}
static inline void g3PsoResidentForget(G3PsoResident *r,G3PsoSlot *s, void (*release)(void *),
                                       G3PsoKeyGone gone,void *context) {
    nvn_hm_del(&r->map,s->key);
    r->slots[s->index]=NULL;
    if (gone) gone(context,s->key);
    release(s->value);
    free(s);
}
static inline void g3PsoResidentDelete(G3PsoResident *r,const void *key,void (*release)(void *),
                                       G3PsoKeyGone gone,void *context) {
    G3PsoSlot *s=nvn_hm_get(&r->map,key);
    if (s) g3PsoResidentForget(r,s,release,gone,context);
}
// Caller misses first, then passes one newly retained non-null value. Failure
// leaves ownership with the caller and the previous cache unchanged.
static inline bool g3PsoResidentPut(G3PsoResident *r,const void *key,void *value,void (*release)(void *),
                                    G3PsoKeyGone gone,void *context) {
    if (!r->limit || !value || nvn_hm_get(&r->map,key)) return false;
    G3PsoSlot *s=malloc(sizeof(*s)+r->map.klen);
    if (!s) return false;
    if (r->map.n==r->capacity && r->capacity<r->limit) {
        uint32_t next=r->capacity ? r->capacity*2 : 16;
        if (next>r->limit) next=r->limit;
        G3PsoSlot **expanded=realloc(r->slots,(size_t)next*sizeof(*expanded));
        if (!expanded) { free(s); return false; }
        memset(expanded+r->capacity,0,(size_t)(next-r->capacity)*sizeof(*expanded));
        r->hand=r->capacity;
        r->slots=expanded;
        r->capacity=next;
    }
    uint32_t at=r->hand;
    // Newly freed slots are preferred without clearing any hit marks.
    if (r->map.n<r->capacity) {
        while (r->slots[at]) at=(at+1)%r->capacity;
    } else {
        while (r->slots[at]->recent) {
            r->slots[at]->recent=false;
            at=(at+1)%r->capacity;
        }
        g3PsoResidentForget(r,r->slots[at],release,gone,context);
    }
    s->index=at;
    s->recent=false; // admissions enter probation; a reuse marks recent
    s->value=value;
    memcpy(s->key,key,r->map.klen);
    r->hand=(at+1)%r->capacity;
    r->slots[at]=s;
    nvn_hm_put(&r->map,key,s);
    return true;
}
static inline void g3PsoResidentDestroy(G3PsoResident *r,void (*release)(void *)) {
    for (uint32_t i=0;i<r->capacity;i++) {
        G3PsoSlot *s=r->slots[i];
        if (s) { release(s->value); free(s); }
    }
    free(r->slots);
    free(r->map.keys);
    free(r->map.vals);
    *r=(G3PsoResident){0};
}
