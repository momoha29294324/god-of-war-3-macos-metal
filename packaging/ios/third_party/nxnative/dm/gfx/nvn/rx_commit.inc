static void rx_commit(int cur, DmCommitFB *own, uint64_t ubc) {
    int n = g_rx_npend, nb = n + (cur != 0), cnt = nb; if (!nb) return;
    id<MTL4CommandBuffer> buffers[RX_PEND_MAX + 1];
