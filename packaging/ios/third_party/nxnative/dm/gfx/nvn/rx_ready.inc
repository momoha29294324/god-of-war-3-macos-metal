    case RO_COMMIT: {   // a main command buffer (ended): a[0] its feedback, a[2] its uniform shadows, a[5] REC_CMT_NOW / REC_CMT_END / REC_CMT_SEG
        DmCommitFB *fb = rec_id(a[0]);
        int mode = (int)a[5], lim = cut_busy_limit();
        uint64_t cap = lim > 0 ? (uint64_t)lim : 1;
        int can_hold = (mode == REC_CMT_END && rx_inflight() >= cap) || (mode == REC_CMT_SEG && lim > 0 && rx_inflight() >= (uint64_t)lim);
        if (can_hold && fb && g_rx_npend < RX_PEND_MAX && !atomic_load(&g_rx_drain) && rx_merge_on()) {   // held: the GPU has work up to the in-flight limit
            g_rx_held_cb[g_rx_npend] = g_rx_cb; g_rx_fb[g_rx_npend] = fb; g_rx_stamp[g_rx_npend] = -1; g_rx_stamp_heap[g_rx_npend] = nil; g_rx_npend++; if (a[2] > g_rx_ubc) g_rx_ubc = a[2];
            g_rx_cb = nil; g_rx_after = mode == REC_CMT_END; g_rx_want_stamp = 1; atomic_store(&g_rx_held, 1);
            break; }
        rx_commit(1, fb, a[2]);
        break; }
