static uint64_t g_cut_draw0, g_cuts, g_copy_cuts;
// The count starts with the submission (mtl_sub_begin). It used to start at the submission's first sub_cut, which only a render target change reaches (OP_SET_RT): the draws a
// submission makes into the target it inherited, before its first target change, were never counted, and the first segment came that many draws late
static void sub_cut_begin(void) { g_cut_draw0 = g_stat_draw; }
static void sub_cut_(int force) {
    if (g_enc || (!force && !sub_cut_ready())) return;
    // The cut is there so that the GPU does not sit idle while the host encodes. With earlier work still running, queueing many command buffers triggers kernel stalls on Metal's one
    // submission queue (docs/reference/frame-rate.md). Live GPU progress is read from g_q4's shared event (rx_inflight) rather than addFeedbackHandler, which lags GPU completion by
    // 0.17–1.2 ms. On the encode thread (rec_on() && rx_merge_on()), the segment is still split here and held on the encode thread (REC_CMT_SEG) until rx_inflight() < lim, so submit-thread
    // lookahead cannot collapse the rest of the frame into one command buffer. A copy still commits immediately (REC_CMT_NOW), as its data must land. DM_NVN_CUT_BUSY=0: every cut commits;
    // DM_NVN_CUT_BUSY=N: commit while fewer than N commits are in flight (default 1: only when earlier work on g_q4 has finished)
    int lim = cut_busy_limit();
    int can_hold = !force && lim > 0 && !g_cut_copy && (!seg_ts() || ts_on());
    if (can_hold && (!rec_on() || !rx_merge_on()) && rx_inflight() >= (uint64_t)lim) {
        if (ts_on()) { ts_boundary(); g_seg++; g_seg_work = 0; }
        g_cut_draw0 = g_stat_draw; return; }
    if (g_tf_enc) tf_pass_end();
    if (g_nrtmd) rt_mirror_drain();
    if (g_blit) { enc_b_end(g_blit); g_blit = nil; }
    if (ts_on()) ts_boundary();
    if (g_cut_copy) g_copy_cuts++;
    g_cut_copy = 0;
    cb_seal();   // before the segment's state list is taken
    uint64_t f = atomic_load(&g_cur_frame); gpu_tag_begin(f);
    uint32_t k = g_seg++; g_seg_work = 0; seg_clk *sc = NULL;   // reports encoded so far keep this segment's GPU times (seg_ts)
    if (seg_ts()) { if (!g_sclk) { g_sclk = calloc(1, sizeof *g_sclk); if (!g_sclk) MDIE("segment clock allocation failed"); atomic_store(&g_sclk->refs, 1); } sc = g_sclk; atomic_fetch_add(&sc->refs, 1); if (k < SEG_CLK_N) sc->cm[sc->ncm++] = (uint16_t)k; }   // this command buffer ends with segment k (seg_idle_before, sub_place)
    cbs_list *cbs = cbs_take(); uint64_t cbs_fence = g_fence + 1; cbs_fly_put(cbs_fence, cbs);
    DmCommitFB *o = [DmCommitFB new]; o->gpu_tag = f + 1;
    atomic_fetch_add(&g_seg_inflight, 1);
    [o addFeedbackHandler:^(id<MTL4CommitFeedback> cb) {
        atomic_fetch_sub(&g_seg_inflight, 1);
        gpu_tag_done(f, cb.GPUStartTime, cb.GPUEndTime);
        if (sc) { if (k < SEG_CLK_N) { atomic_store(&sc->t[k][0], gpu_s_guest_ns(cb.GPUStartTime)); atomic_store(&sc->t[k][1], gpu_s_guest_ns(cb.GPUEndTime)); } seg_clk_put(sc); }
        if (cb.error) { atomic_store(&g_last_commit_error, 1); static int k; if (k++ < 8) MLOG("[RED] segment command buffer execution error: %s", cb.error.description.UTF8String); res_top_once(cb.error); }
        char where[64]; snprintf(where, sizeof where, "fence %llu, segment %u", (unsigned long long)cbs_fence, k); cbs_feedback(cbs, cb.error, where);
        gpu_lost_check(cb.error, "segment");
    }];
    cb_commit(o, (can_hold && rec_on() && rx_merge_on()) ? REC_CMT_SEG : REC_CMT_NOW);
    if (rec_on()) rec_publish();   // the segment reaches the encode thread now, not when its block of records fills
    g_cb = rec_cb_new();
    [g_cb beginCommandBufferWithAllocator:g_alloc4[g_alloc_cur]];   // one allocator encodes several command buffers in sequence; it is reset only once its fence (the last segment) has passed, when a later submission starts
    g_cut_draw0 = g_stat_draw;
    if (!g_cuts++) MLOG("segmented submission: first segment submitted at frame %llu pass %llu", (unsigned long long)f, (unsigned long long)g_stat_pass);
}
static void sub_cut(void) { sub_cut_(0); }
// A long render pass is one segment: Breath of the Wild draws 2,700 of its 4,100 draws a frame into the G-buffer, and the GPU, done with the shadow passes before it,
// waited for the whole pass to be translated (about 2.5 ms of the 9 ms frame at 120 fps on the Mac). With no segment left on the GPU and DM_NVN_PASS_SPLIT draws (default 256,
// 0 = off) encoded since the last cut, the pass is ended (its attachments stored), the segment committed, and the next draw opens the pass again, loading them. Each split
// costs a store and a load of the attachments, so it is taken only while the GPU would otherwise wait
// A split is taken only when sub_cut will commit after it (sub_cut_ready): otherwise the pass would be
// stored and loaded for nothing (DM_NVN_CUT=0, or above DM_NVN_PASS_SPLIT)
static uint64_t g_pass_splits, g_split_pass, g_split_skip_pass; static int g_split_n;   // g_split_n: splits of the pass g_split_pass so far
static int pass_split_enough_left(int min_draws) {
    if (!g_exec_next || g_ret_n > 8) return 1;
    op_cursor cur = {.p = g_exec_next};
    for (int k = 0; k < g_ret_n; k++) cur.ret[cur.ret_n++] = g_ret[k];
    int draws = 0;
    for (int guard = 0; guard < 2048; guard++) {
        const uint8_t *q; op_hdr hq; const void *aq;
        if (!op_next(&cur, &q, &hq, &aq)) break;
        switch (hq.op) {
            case OP_DRAW: case OP_DRAW_IDX: case OP_MULTI_DRAW:
                if (++draws >= min_draws) return 1;
                break;
            case OP_SET_RT: {
                const p_set_rt *r = aq;
                int empty = !r->depth; for (int k = 0; k < r->n && k < 8; k++) if (r->color[k]) empty = 0;
                if (empty) break;
                const p_set_rt *cur_rt = g_rt_sub ? &g_rt_super : &R.rt;
                if (!rt_same(cur_rt, r) && !((rtsub_on() || rt_sub_depth_on()) && rt_prefix(cur_rt, r))) return 0;
                break;
            }
            case OP_DISPATCH: case OP_COPY_T2T: case OP_COPY_B2T: case OP_COPY_T2B:
            case OP_CLEAR_TEX: case OP_CLEAR_COLOR: case OP_CLEAR_DS:
            case OP_DRAW_TEX: case OP_DLSS: case OP_RT_DISPATCH: case OP_AS_BUILD: case OP_AS_COPY:
                return 0;
            default: break;
        }
    }
    return draws >= min_draws;
}
static void pass_split_try(void) {
    int n = pass_split_draws();
    if (n <= 0 || !g_enc || g_stat_draw - g_cut_draw0 < (uint64_t)n || rx_work_pending() || !sub_cut_ready()) return;
    if (g_sm_pass || g_split_skip_pass == g_setrt_n) return;
    if (g_split_pass != g_setrt_n) { g_split_pass = g_setrt_n; g_split_n = 0; }
    if (pass_split_max() > 0 && g_split_n >= pass_split_max()) return;
    if (!pass_split_enough_left(MAX(n / 4, 16))) { g_split_skip_pass = g_setrt_n; return; }
    g_split_n++;
    rp_end();
    sub_cut(); g_split_resume = 1;
    if (!g_pass_splits++) MLOG("pass split: a long render pass was ended and its segment committed while the GPU had nothing to do (DM_NVN_PASS_SPLIT=%d, frame %llu pass %llu)", n, (unsigned long long)atomic_load(&g_cur_frame), g_stat_pass);
}
uint64_t mtl_pass_splits(void) { return g_pass_splits; }
