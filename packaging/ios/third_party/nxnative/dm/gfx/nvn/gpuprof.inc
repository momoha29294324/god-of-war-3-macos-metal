// DM_NVN_GPUPROF=first frame[-last frame] (diagnostic): GPU time of every encoder of the main command buffers in those frames. A relaxed timestamp is written into a counter heap when an
// encoder begins (before its first draw or dispatch) and when it ends (after its fragment stage); nothing is serialized beyond the barriers the replay already sets, so the frame runs
// as usual. Printed as "[gpuprof]" lines once the frame's last command buffer completes: one per encoder, then a frame line with the render and compute / copy time, the attachment
// traffic and the span from the first start to the last end. dm/tools/gpuprof.py sums them by pass shape.
// DM_NVN_GPUPROF=every:<n> profiles one frame in every n (frames that are multiples of n), each reported on its own: for a device run whose scene cannot be timed to a frame number.
// A render pass line also gives what it loaded and stored of its attachments (KB, the bandwidth ledger's view: DontCare stores are not counted) and the Metal pixel formats of
// colour attachment 0 and of the depth / stencil attachment (0: none)
enum { GP_MAX = 4096, GP_ENC_CHUNK = GP_MAX / 2, GP_HEAPS = 8, GP_ENC_MAX = GP_HEAPS * GP_ENC_CHUNK, GP_SLOTS = 4 };   // each heap holds GP_MAX timestamps (GP_ENC_CHUNK encoders); GP_HEAPS chains up to 16,384 encoders per frame; GP_SLOTS rotates heaps so every:1 profiles consecutive frames from encoder 0
typedef struct { char kind; uint16_t w, h; uint8_t nc, depth, loads; uint32_t draws, seg; uint64_t pass; uint32_t ld_kb, st_kb; uint16_t cfmt, dfmt; } gp_lab;   // seg: the command buffer (segment) of the submission it is in
typedef struct { id<MTL4CounterHeap> heaps[GP_HEAPS]; int heaps_used; _Atomic int busy; } gp_slot;   // busy: a completion report has not finished reading this slot's heaps yet
static gp_slot g_gp_slots[GP_SLOTS]; static int g_gp_slot = -1, g_gp_last_slot = -1;
static gp_lab *g_gp_lab; static int g_gp_lab_cap;
static int g_gp_n, g_gp_dropped, g_gp_state, g_gp_cur = -1; static long g_gp_f0 = -2, g_gp_f1, g_gp_every; static uint64_t g_gp_frame, g_gp_skip_frame;   // g_gp_skip_frame: frame skipped at its start because every slot was busy (never start mid-frame)
static const void *g_gp_e;   // the encoder g_gp_cur belongs to: m4_end also ends the upload / diagnostics / present encoders, which may end while a profiled pass is open (#531)
static double g_gp_min_ms = -1; static uint64_t g_gp_quiet, g_gp_reported;
static pthread_mutex_t g_gp_rep_mu = PTHREAD_MUTEX_INITIALIZER;
static uint64_t g_bw_load, g_bw_store, g_gp_bw_l0, g_gp_bw_s0;   // the bandwidth ledger (defined with the pass statistics below) and its values at the last render pass end
static uint64_t g_stat_pass, g_stat_draw; static _Atomic uint64_t g_cur_frame; static uint32_t g_seg; static uint32_t g_gp_copies, g_gp_disp, g_gp_ubd;   // copies / dispatches encoded (for the compute encoders' labels)
static int gp_active(void) {
    if (__builtin_expect(g_gp_f0 == -1, 1)) return 0;
    if (g_gp_f0 == -2) { const char *e = getenv("DM_NVN_GPUPROF");
        if (e && !strncmp(e, "every:", 6)) { g_gp_every = atol(e + 6); g_gp_f0 = g_gp_every > 0 ? 0 : -1; if (g_gp_every > 0) MLOG("DM_NVN_GPUPROF: one frame in every %ld profiled", g_gp_every); }
        else { g_gp_f0 = e ? atol(e) : -1; g_gp_f1 = e && strchr(e, '-') ? atol(strchr(e, '-') + 1) : g_gp_f0; }
        if (g_gp_f0 < 0) return 0; }
    long f = (long)atomic_load(&g_cur_frame);
    if (g_gp_every > 0) return f > 0 && f % g_gp_every == 0;
    return f >= g_gp_f0 && f <= g_gp_f1;
}
static void gp_report(int slot, int heaps_used, int n, int dropped, gp_lab *lab, uint64_t frame);
static void gp_periodic_finish(void) {   // on the submit thread, before the next frame's first encoder can touch the slot
    if (!g_gp_every || g_gp_state != 1 || g_gp_slot < 0 || g_gp_frame == atomic_load(&g_cur_frame)) return;
    int slot = g_gp_slot, hu = g_gp_slots[slot].heaps_used, n = g_gp_n, dropped = g_gp_dropped;
    gp_lab *lab = malloc(sizeof *lab * (size_t)(n ? n : 1)); if (n && lab) memcpy(lab, g_gp_lab, sizeof *lab * (size_t)n);
    uint64_t frame = g_gp_frame;
    g_gp_state = 0; g_gp_slot = -1; g_gp_n = 0; g_gp_dropped = 0; g_gp_cur = -1; g_gp_e = NULL;
    atomic_store_explicit(&g_gp_slots[slot].busy, 1, memory_order_release);
    static MTLSharedEventListener *listener; if (!listener) listener = [MTLSharedEventListener new];
    // g_fence covers all submissions of the sampled frame. No GPU wait or extra command buffer is needed, including for every:1.
    [g_ev notifyListener:listener atValue:g_fence block:^(id<MTLSharedEvent> event, uint64_t value) { (void)event; (void)value; gp_report(slot, hu, n, dropped, lab, frame); }];
}
static id<MTL4CounterHeap> g_ts_heap; static int g_ts_pend = -1;   // ts_on; pend: the boundary the next encoder writes (ts_stamp)
static void gp_begin(id e, char kind, MTL4RenderPassDescriptor *d) {   // right after an encoder of the main command buffer is made
    g_seg_work = 1;
    if (g_ts_pend >= 0) { NSUInteger slot = (NSUInteger)g_ts_pend; g_ts_pend = -1;
        if (kind == 'R') [(id<MTL4RenderCommandEncoder>)e writeTimestampWithGranularity:MTL4TimestampGranularityRelaxed afterStage:MTLRenderStageVertex intoHeap:g_ts_heap atIndex:slot];
        else [(id<MTL4ComputeCommandEncoder>)e writeTimestampWithGranularity:MTL4TimestampGranularityRelaxed intoHeap:g_ts_heap atIndex:slot]; }
    gp_periodic_finish();
    if (!gp_active() || g_gp_state == 2) return;
    uint64_t f = atomic_load(&g_cur_frame);
    if (!g_gp_state) {
        if (g_gp_every > 0 && g_gp_skip_frame == f) return;   // an earlier encoder of this frame found every slot busy: skip the whole frame instead of starting mid-frame
        int free_s = -1;
        for (int k = 0; k < GP_SLOTS; k++) { int cand = (g_gp_last_slot + 1 + k) % GP_SLOTS;
            if (!atomic_load_explicit(&g_gp_slots[cand].busy, memory_order_acquire)) { free_s = cand; break; } }
        if (free_s < 0) { if (g_gp_every > 0) g_gp_skip_frame = f; return; }
        g_gp_slot = free_s; g_gp_last_slot = free_s; g_gp_slots[free_s].heaps_used = 0;
        g_gp_state = 1; g_gp_n = 0; g_gp_dropped = 0; g_gp_frame = f;
    }
    if (g_gp_slot < 0) return;
    if (g_gp_dropped || g_gp_n >= GP_ENC_MAX) { g_gp_dropped++; return; }
    int hi = g_gp_n / GP_ENC_CHUNK, lo = g_gp_n % GP_ENC_CHUNK;
    gp_slot *sl = &g_gp_slots[g_gp_slot];
    if (hi >= sl->heaps_used) {
        if (!sl->heaps[hi]) {
            MTL4CounterHeapDescriptor *hd = [MTL4CounterHeapDescriptor new]; hd.type = MTL4CounterHeapTypeTimestamp; hd.count = GP_MAX; NSError *er = nil;
            sl->heaps[hi] = [g_dev newCounterHeapWithDescriptor:hd error:&er];
            if (!sl->heaps[hi]) {
                if (hi == 0) { MLOG("[RED] GPUPROF: no counter heap: %s", er.description.UTF8String); g_gp_f0 = -1; g_gp_state = 0; g_gp_slot = -1; return; }
                g_gp_dropped++; return;
            }
        }
        [sl->heaps[hi] invalidateCounterRange:NSMakeRange(0, GP_MAX)];
        sl->heaps_used = hi + 1;
    }
    if (g_gp_n >= g_gp_lab_cap) {
        int ncap = g_gp_lab_cap ? g_gp_lab_cap * 2 : GP_ENC_CHUNK;
        if (ncap > GP_ENC_MAX) ncap = GP_ENC_MAX;
        gp_lab *nl = realloc(g_gp_lab, sizeof *g_gp_lab * (size_t)ncap);
        if (!nl) { g_gp_dropped++; return; }
        g_gp_lab = nl; g_gp_lab_cap = ncap;
    }
    gp_lab l = {kind, 0, 0, 0, 0, 0, kind == 'R' ? (uint32_t)g_stat_draw : g_gp_copies, g_seg, g_stat_pass, 0, 0, 0, 0}; if (kind != 'R') { l.w = (uint16_t)g_gp_disp; l.h = (uint16_t)g_gp_ubd; }
    if (d) { for (int i = 0; i < 8; i++) { MTLRenderPassColorAttachmentDescriptor *c = d.colorAttachments[i]; if (!c.texture) continue;
            if (!l.nc) l.cfmt = (uint16_t)c.texture.pixelFormat; l.nc++; l.w = (uint16_t)MAX(c.texture.width >> c.level, 1); l.h = (uint16_t)MAX(c.texture.height >> c.level, 1); l.loads += c.loadAction == MTLLoadActionLoad; }
        MTLRenderPassDepthAttachmentDescriptor *z = d.depthAttachment;
        if (z.texture || d.stencilAttachment.texture) l.dfmt = (uint16_t)(z.texture ? z.texture : d.stencilAttachment.texture).pixelFormat;
        if (z.texture) { l.depth = 1; l.w = (uint16_t)MAX(z.texture.width >> z.level, 1); l.h = (uint16_t)MAX(z.texture.height >> z.level, 1); l.loads += z.loadAction == MTLLoadActionLoad; } }
    g_gp_lab[g_gp_n] = l; g_gp_cur = g_gp_n; g_gp_e = (__bridge const void *)e;
    if (kind == 'R') [(id<MTL4RenderCommandEncoder>)e writeTimestampWithGranularity:MTL4TimestampGranularityRelaxed afterStage:MTLRenderStageVertex intoHeap:sl->heaps[hi] atIndex:2 * (NSUInteger)lo];
    else [(id<MTL4ComputeCommandEncoder>)e writeTimestampWithGranularity:MTL4TimestampGranularityRelaxed intoHeap:sl->heaps[hi] atIndex:2 * (NSUInteger)lo];
    g_gp_n++;
}
static void gp_end(id e) {   // right before that encoder ends
    if (g_gp_cur < 0 || (__bridge const void *)e != g_gp_e || g_gp_slot < 0) return;   // another queue's encoder: the open pass keeps its label and gets its end stamp from its own end
    int k = g_gp_cur; g_gp_cur = -1; g_gp_e = NULL;
    int hi = k / GP_ENC_CHUNK, lo = k % GP_ENC_CHUNK;
    id<MTL4CounterHeap> heap = g_gp_slots[g_gp_slot].heaps[hi];
    if (g_gp_lab[k].kind == 'R') { g_gp_lab[k].ld_kb = (uint32_t)((g_bw_load - g_gp_bw_l0) >> 10); g_gp_lab[k].st_kb = (uint32_t)((g_bw_store - g_gp_bw_s0) >> 10); }   // since the previous pass end (rp_end); sd_finish has set the stores
    if (g_gp_lab[k].kind == 'R') g_gp_lab[k].draws = (uint32_t)g_stat_draw - g_gp_lab[k].draws; else { g_gp_lab[k].draws = g_gp_copies - g_gp_lab[k].draws; g_gp_lab[k].w = (uint16_t)(g_gp_disp - g_gp_lab[k].w); g_gp_lab[k].h = (uint16_t)(g_gp_ubd - g_gp_lab[k].h); }
    if (g_gp_lab[k].kind == 'R') [(id<MTL4RenderCommandEncoder>)e writeTimestampWithGranularity:MTL4TimestampGranularityRelaxed afterStage:MTLRenderStageFragment intoHeap:heap atIndex:2 * (NSUInteger)lo + 1];
    else [(id<MTL4ComputeCommandEncoder>)e writeTimestampWithGranularity:MTL4TimestampGranularityRelaxed intoHeap:heap atIndex:2 * (NSUInteger)lo + 1];
}
static void gp_report(int slot, int heaps_used, int n, int dropped, gp_lab *lab, uint64_t frame) {   // the frame's last command buffer has completed
    pthread_mutex_lock(&g_gp_rep_mu);
    uint64_t *t = n ? calloc((size_t)n * 2, sizeof *t) : NULL;
    int ok = !n || (t != NULL && lab != NULL);
    for (int hi = 0; hi < heaps_used && ok; hi++) {
        int cnt = n - hi * GP_ENC_CHUNK; if (cnt > GP_ENC_CHUNK) cnt = GP_ENC_CHUNK;
        if (cnt <= 0) break;
        NSData *r = [g_gp_slots[slot].heaps[hi] resolveCounterRange:NSMakeRange(0, 2 * (NSUInteger)cnt)];
        if (!r.bytes || r.length < 2 * (NSUInteger)cnt * sizeof(uint64_t)) { ok = 0; break; }
        memcpy(t + (size_t)hi * GP_MAX, r.bytes, 2 * (size_t)cnt * sizeof(uint64_t));
    }
    atomic_store_explicit(&g_gp_slots[slot].busy, 0, memory_order_release);
    if (!ok) { free(t); free(lab); pthread_mutex_unlock(&g_gp_rep_mu); return; }
    double tick_ns = 1e9 / (double)[g_dev queryTimestampFrequency], tot[2] = {0}, sum_ms = 0; uint64_t t0 = 0, t1 = 0, ld = 0, st = 0; int np = 0, missing = 0;
    for (int i = 0; i < n; i++) { uint64_t a = t[2 * i], b = t[2 * i + 1]; if (!a || !b || b < a) { missing++; continue; }
        sum_ms += (b - a) * tick_ns / 1e6; if (!t0 || a < t0) t0 = a; if (b > t1) t1 = b; }
    double span_ms = t1 > t0 ? (t1 - t0) * tick_ns / 1e6 : 0;
    double gpu_ms = mtl_gpu_ms(frame), trig_ms = sum_ms > span_ms ? sum_ms : span_ms; if (gpu_ms > trig_ms) trig_ms = gpu_ms;
    // DM_NVN_GPUPROF_MIN=<ms> (with every:<n>): report only frames whose encoder sum, span, or GPU time reached min_ms (or that overflowed GP_ENC_MAX), plus one frame in 600 below it for comparison
    if (g_gp_min_ms < 0) { const char *e = getenv("DM_NVN_GPUPROF_MIN"); g_gp_min_ms = e ? atof(e) : 0; if (g_gp_min_ms > 0) MLOG("DM_NVN_GPUPROF_MIN: frames under %.1f ms (sum / span / GPU) are not reported (one in 600 is)", g_gp_min_ms); }
    if (g_gp_min_ms > 0 && trig_ms < g_gp_min_ms && !dropped && g_gp_quiet++ % 600) { free(t); free(lab); pthread_mutex_unlock(&g_gp_rep_mu); return; }
    uint64_t base = n && t[0] ? t[0] : t0;
    for (int i = 0; i < n; i++) { uint64_t a = t[2 * i], b = t[2 * i + 1]; if (!a || !b || b < a) continue;
        double us = (b - a) * tick_ns / 1e3, rel_us = (double)(int64_t)(a - base) * tick_ns / 1e3; const gp_lab *l = &lab[i]; tot[l->kind != 'R'] += us;
        if (l->kind == 'R') { np++; ld += l->ld_kb; st += l->st_kb;
            MLOG("[gpuprof] F%llu %4d %8.1f us render pass %llu %ux%u colors %u depth %u loads %u draws %u start %+.1f seg %u load %u KB store %u KB fmt %u/%u", (unsigned long long)frame, i, us, (unsigned long long)l->pass, l->w, l->h, l->nc, l->depth, l->loads, l->draws, rel_us, l->seg, l->ld_kb, l->st_kb, l->cfmt, l->dfmt); }
        else MLOG("[gpuprof] F%llu %4d %8.1f us compute / copy after pass %llu start %+.1f seg %u copies %u (uniform updates %u) dispatches %u", (unsigned long long)frame, i, us, (unsigned long long)l->pass, rel_us, l->seg, l->draws, l->h, l->w); }
    char extra[96] = ""; size_t eo = 0;
    if (dropped) eo += (size_t)snprintf(extra + eo, sizeof extra - eo, ", %d encoders dropped", dropped);
    if (missing) eo += (size_t)snprintf(extra + eo, sizeof extra - eo, ", %d without timestamps", missing);
    MLOG("[gpuprof] frame %llu: render %.2f ms, compute / copy %.2f ms over %d encoders (%d render passes, attachments load %.1f MB store %.1f MB), first start to last end %.2f ms%s", (unsigned long long)frame, tot[0] / 1e3, tot[1] / 1e3, n, np, ld / 1024.0, st / 1024.0, span_ms, extra);
    g_gp_reported++;
    free(t); free(lab); pthread_mutex_unlock(&g_gp_rep_mu);
}
