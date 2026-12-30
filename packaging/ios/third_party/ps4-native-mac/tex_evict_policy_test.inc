static int g_fail;

static void check(bool ok, const char* what) {
    printf("%s: %s\n", ok ? "ok" : "FAIL", what);
    if (!ok) g_fail = 1;
}

static const uint64_t MiB = 1ull << 20, GiB = 1ull << 30, MS = 1000000ull;
// ---- policy ----

static void test_policy_init() {
    ps4_gpumem_policy gp;
    ps4_gpumem_policy_init(&gp, 16 * GiB, NULL, NULL, NULL);
    ps4_texcache_policy p;
    ps4_texcache_policy_init(&p, &gp, NULL, NULL);
    check(p.budget == gp.budget / 12, "default cache budget: a twelfth of the GPU budget");
    check(p.low_water == p.budget / 10 * 9, "evicts down to 90% of the cache budget");
    check(p.keep_ns == 2000 * MS, "textures used within 2 s are kept");
    check(p.press_ns == gp.press_ns, "GPU budget pressure keeps the windows' 250 ms");
    ps4_texcache_policy_init(&p, &gp, "512", "500");
    check(p.budget == 512 * MiB && p.keep_ns == 500 * MS, "PS4_GNM_TEX_CACHE_MB=512, PS4_GNM_TEX_KEEP_MS=500");
    ps4_texcache_policy_init(&p, &gp, "0", "5");
    check(p.budget == UINT64_MAX, "PS4_GNM_TEX_CACHE_MB=0: no cache budget");
    check(p.keep_ns == 100 * MS, "keep time clamped to 100 ms");
    ps4_texcache_policy_init(&p, &gp, "x1", "junk");
    check(p.budget == gp.budget / 12 && p.keep_ns == 2000 * MS, "junk values keep the defaults");
    ps4_gpumem_policy_init(&gp, 0, NULL, NULL, NULL);
    ps4_texcache_policy_init(&p, &gp, NULL, NULL);
    check(p.budget == UINT64_MAX, "no GPU budget (unknown RAM): no cache budget");
    check(!ps4_texcache_evict_due(&p, 100 * GiB, 0) && ps4_texcache_evict_due(&p, 0, 1),
          "unlimited cache: only GPU budget pressure makes eviction due");
}

static ps4_texcache_policy small_policy(uint64_t budget) {
    ps4_texcache_policy p;
    memset(&p, 0, sizeof(p));
    p.budget = budget;
    p.low_water = budget / 10 * 9;
    p.keep_ns = 2000 * MS;
    p.press_ns = 250 * MS;
    return p;
}

static void test_select() {
    const ps4_texcache_policy p = small_policy(100);
    // last_ns, last_seq, bytes, id
    ps4_texcache_item it[6] = {
        {10000 * MS, 50, 30, 0}, // used at 10 s by command buffer 50 (in flight)
        {1000 * MS, 5, 30, 1},   // oldest
        {3000 * MS, 7, 30, 2},
        {2000 * MS, 6, 30, 3},
        {9500 * MS, 9, 30, 4},   // used 500 ms ago: recent
        {4000 * MS, 8, 30, 5},
    };
    const uint64_t total = 180, now = 10000 * MS, completed = 9;
    uint64_t freed = 0;
    ps4_texcache_item a[6];
    memcpy(a, it, sizeof(a));
    uint64_t n = ps4_texcache_select(a, 6, 50, &p, 0, now, completed, &freed);
    check(n == 0 && freed == 0, "under the cache budget nothing is evicted");
    memcpy(a, it, sizeof(a));
    n = ps4_texcache_select(a, 6, total, &p, 0, now, completed, &freed);
    // 180 -> at most 90: needs 90 bytes = three textures, least recently used first
    check(n == 3 && freed == 90, "over the cache budget: evicts down to the low water mark");
    check(n == 3 && a[0].id == 1 && a[1].id == 3 && a[2].id == 2, "least recently used go first");
    bool bad = false;
    for (uint64_t i = 0; i < n; ++i) bad |= a[i].id == 0 || a[i].id == 4;
    check(!bad, "neither the in-flight nor the recently used texture is chosen");
    // all candidates are needed and still not enough
    memcpy(a, it, sizeof(a));
    n = ps4_texcache_select(a, 6, 1000, &p, 0, now, completed, &freed);
    check(n == 4 && freed == 120, "working set over the budget: only the four candidates go");
    // GPU budget pressure: every candidate not used in the last 250 ms, also the 500 ms one
    memcpy(a, it, sizeof(a));
    n = ps4_texcache_select(a, 6, 50, &p, 1, now, completed, &freed);
    bad = false;
    for (uint64_t i = 0; i < n; ++i) bad |= a[i].id == 0;
    check(n == 5 && freed == 150 && !bad, "GPU budget pressure: all completed textures idle for 250 ms go");
    // the in-flight one becomes a candidate once its command buffer has completed
    memcpy(a, it, sizeof(a));
    n = ps4_texcache_select(a, 6, 50, &p, 1, now + 300 * MS, 50, &freed);
    check(n == 6, "after its command buffer completed (and 250 ms idle), the in-flight texture goes too");
    // a clock that went backwards never evicts
    ps4_texcache_item b[1] = {{now, 1, 1000, 7}};
    n = ps4_texcache_select(b, 1, 1000, &p, 1, now - 1, 5, &freed);
    check(n == 0, "a texture stamped later than now is kept");
}
