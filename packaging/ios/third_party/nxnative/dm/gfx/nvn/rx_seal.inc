    if (g_rx_ubc > ubc) ubc = g_rx_ubc;
    g_rx_ubc = 0; g_rx_npend = 0; g_rx_want_stamp = 0; atomic_store(&g_rx_held, 0);
