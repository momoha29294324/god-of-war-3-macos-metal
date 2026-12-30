        g_rb_cur = g_rb_free; if (g_rb_cur) g_rb_free = g_rb_cur->next;
        pthread_mutex_unlock(&g_rb_mu);
        if (!g_rb_cur) { g_rb_cur = malloc(sizeof *g_rb_cur); if (!g_rb_cur) MDIE("deferred encoding: out of memory"); }
        g_rb_cur->n = 0;
    }
    rec_t *r = &g_rb_cur->r[g_rb_cur->n++]; r->op = op; r->nobj = nobj; return r;
}
static inline rec_t *rec_put(uint32_t op, uint32_t nobj) {
    rec_blk *b = g_rb_cur;
    if (__builtin_expect(b && b->n < REC_BLK, 1)) {
        rec_t *r = &b->r[b->n++]; r->op = op; r->nobj = nobj; return r;
    }
    return rec_put_slow(op, nobj);
}
// Hand over what is recorded and wait until the encode thread has made every call
static void rec_drain(void) {
    if (!g_rb_started) return;
    rec_publish();
    uint64_t w0 = ws_t0(); int blocked = 0;
    pthread_mutex_lock(&g_rb_mu);
    atomic_fetch_add(&g_rx_drain, 1); if (g_rb_sleeping) pthread_cond_signal(&g_rb_work);   // held commits go now (DM_NVN_SUB_MERGE)
    while (g_rb_head || g_rb_busy || atomic_load(&g_rx_held)) { blocked = 1; struct timespec ts = {0, 2000000}; pthread_cond_timedwait_relative_np(&g_rb_idle, &g_rb_mu, &ts); if (g_rb_sleeping) pthread_cond_signal(&g_rb_work); }
    atomic_fetch_sub(&g_rx_drain, 1);
    pthread_mutex_unlock(&g_rb_mu);
    if (ws_on()) ws_put(WS_DRAIN, w0, blocked);
}
