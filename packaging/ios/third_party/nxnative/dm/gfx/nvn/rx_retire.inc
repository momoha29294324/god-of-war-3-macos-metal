    atomic_fetch_sub_explicit(&g_rx_queued, (uint64_t)nb, memory_order_release);   // after rx_mark_locked() so rx_work_pending() sees no 0 gap between queued and in-flight
    if (cur) g_rx_cb = nil;
    g_rx_cbs++; g_rx_merged += (uint64_t)n; g_rx_last_nb = nb;
}
static void rx_flush(void) { if (g_rx_npend) rx_commit(0, nil, 0); }   // the held command buffers go to the queue now
