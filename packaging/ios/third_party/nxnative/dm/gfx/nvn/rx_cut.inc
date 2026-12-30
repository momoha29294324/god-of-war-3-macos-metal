static inline int rx_need_flush(void) {
    return atomic_load_explicit(&g_rx_drain, memory_order_acquire)
        || atomic_load_explicit(&g_rx_need_fence, memory_order_seq_cst) > atomic_load_explicit(&g_sub_cmt, memory_order_seq_cst);
}
