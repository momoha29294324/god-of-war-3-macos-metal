static void rec_commit(id cb, DmCommitFB *fb, int end) {   // end: REC_CMT_NOW / REC_CMT_END / REC_CMT_SEG
    if ([cb isKindOfClass:[DmRecCB class]]) {
        atomic_fetch_add_explicit(&g_rx_queued, 1, memory_order_release);
        rec_t *r = rec_put(RO_COMMIT, 1); r->a[0] = rec_obj(fb); r->a[2] = ubc_head(); r->a[5] = (uint64_t)end;
        return;
    }
