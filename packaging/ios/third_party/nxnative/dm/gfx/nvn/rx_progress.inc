static void rx_mark_locked(void) {   // after a commit on g_q4, under g_res_commit_mu
    id<MTLSharedEvent> ev = g_rx_ev;
    uint64_t s = atomic_load_explicit(&g_rx_seq, memory_order_relaxed) + 1;
    atomic_store_explicit(&g_rx_seq, s, memory_order_release);
    [g_q4 signalEvent:ev value:s];
}
static uint64_t rx_inflight(void) {   // commits on g_q4 not yet completed by the GPU (plus any test hold)
    uint64_t seq = atomic_load_explicit(&g_rx_seq, memory_order_acquire);
    if (!seq) return hold;   // rx_mark_locked publishes the event with the first sequence number
    uint64_t done = g_rx_ev.signaledValue;
    return hold + (seq > done ? seq - done : 0);
}
static inline uint64_t rx_hold_limit(void) { int lim = cut_busy_limit(); return lim > 0 ? (uint64_t)lim : 1; }
