enum { VRANGE_SHIFT = 22, VRANGE_LARGE_CELLS = 64 };   // 4 MiB cells; spans > 256 MiB stay in large
typedef struct { uint64_t key; uintptr_t lo, hi; } vrange_item;
typedef struct { vrange_item *e; uint32_t n, cap; } vrange_cell;
typedef struct { uint64_t key; const void *pool; uintptr_t lo, hi; } vrange_ent;
typedef struct {
    vrange_ent *ent; size_t n, cap;
    nvn_hmap map;     // key (uint64_t) -> index + 1 in ent
    nvn_hmap cells;   // cell (uint64_t = addr >> VRANGE_SHIFT) -> vrange_cell *
    vrange_item *large; size_t large_n, large_cap;
} vrange_tab;
static void vrange_index_add(vrange_tab *t, uint64_t key, uintptr_t lo, uintptr_t hi) {
    uint64_t c0 = (uint64_t)lo >> VRANGE_SHIFT, c1 = (uint64_t)(hi - 1) >> VRANGE_SHIFT;
    if (c1 - c0 + 1 > VRANGE_LARGE_CELLS) {
        if (t->large_n >= t->large_cap) {
            size_t cap = t->large_cap ? t->large_cap * 2 : 16;
            t->large = realloc_or_die(t->large, cap * sizeof *t->large, "the virtual pool large range list");
            t->large_cap = cap;
        }
        t->large[t->large_n++] = (vrange_item){key, lo, hi};
        return;
    }
    for (uint64_t c = c0; c <= c1; c++) {
        vrange_cell *cell = nvn_hm_get(&t->cells, &c);
        if (!cell) {
            cell = calloc(1, sizeof *cell);
            if (!cell) MDIE("the virtual pool range cell");
            nvn_hm_put(&t->cells, &c, cell);
        }
        if (cell->n >= cell->cap) {
            uint32_t cap = cell->cap ? cell->cap * 2 : 4;
            cell->e = realloc_or_die(cell->e, (size_t)cap * sizeof *cell->e, "the virtual pool range cell entries");
            cell->cap = cap;
        }
        cell->e[cell->n++] = (vrange_item){key, lo, hi};
    }
}
static void vrange_index_del(vrange_tab *t, uint64_t key, uintptr_t lo, uintptr_t hi) {
    uint64_t c0 = (uint64_t)lo >> VRANGE_SHIFT, c1 = (uint64_t)(hi - 1) >> VRANGE_SHIFT;
    if (c1 - c0 + 1 > VRANGE_LARGE_CELLS) {
        for (size_t i = 0; i < t->large_n; i++) {
            if (t->large[i].key == key) { t->large[i] = t->large[--t->large_n]; return; }
        }
        return;
    }
    for (uint64_t c = c0; c <= c1; c++) {
        vrange_cell *cell = nvn_hm_get(&t->cells, &c);
        if (!cell) continue;
        for (uint32_t i = 0; i < cell->n; i++) {
            if (cell->e[i].key == key) { cell->e[i] = cell->e[--cell->n]; break; }
        }
        if (!cell->n) { nvn_hm_del(&t->cells, &c); free(cell->e); free(cell); }
    }
}
static int vrange_put(vrange_tab *t, uint64_t key, const void *pool, uintptr_t lo, uintptr_t hi) {
    if (hi <= lo) return 0;
    void *cur = nvn_hm_get(&t->map, &key);
    if (cur && t->ent) {
        size_t i = (size_t)(uintptr_t)cur - 1;
        if (i < t->n) {
            if (t->ent[i].pool == pool && t->ent[i].lo == lo && t->ent[i].hi == hi) return 0;
            vrange_index_del(t, key, t->ent[i].lo, t->ent[i].hi);
            t->ent[i] = (vrange_ent){key, pool, lo, hi};
            vrange_index_add(t, key, lo, hi);
            return 1;
        }
    }
    if (!t->ent || t->n >= t->cap) {
        size_t cap = t->cap ? t->cap * 2 : 64;
        while (cap <= t->n) cap *= 2;
        t->ent = realloc_or_die(t->ent, cap * sizeof *t->ent, "the virtual pool range table");
        t->cap = cap;
    }
    size_t i = t->n++;
    t->ent[i] = (vrange_ent){key, pool, lo, hi};
    nvn_hm_put(&t->map, &key, (void *)(uintptr_t)(i + 1));
    vrange_index_add(t, key, lo, hi);
    return 1;
}
static int vrange_del_at(vrange_tab *t, size_t i, uintptr_t *out_lo, uintptr_t *out_hi) {
    uintptr_t lo = t->ent[i].lo, hi = t->ent[i].hi;
    if (out_lo) *out_lo = lo;
    if (out_hi) *out_hi = hi;
    uint64_t k = t->ent[i].key;
    vrange_index_del(t, k, lo, hi);
    nvn_hm_del(&t->map, &k);
    size_t last = --t->n;
    if (i < last) {
        t->ent[i] = t->ent[last];
        nvn_hm_put(&t->map, &t->ent[i].key, (void *)(uintptr_t)(i + 1));
    }
    return 1;
}
static int vrange_del(vrange_tab *t, uint64_t key, uintptr_t *out_lo, uintptr_t *out_hi) {
    void *cur = nvn_hm_get(&t->map, &key);
    if (!cur) return 0;
    return vrange_del_at(t, (size_t)(uintptr_t)cur - 1, out_lo, out_hi);
}
