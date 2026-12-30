// Main command buffers queued for the encode thread or still running on g_q4 (used by submit-thread pass splitting so it does not split again before the encode thread commits the first split)
static int rx_work_pending(void) { return atomic_load_explicit(&g_rx_queued, memory_order_acquire) > 0 || rx_inflight() > 0; }
