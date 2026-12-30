static void res_q_put(id<MTLAllocation> r, int add) {   // Caller holds g_res_mu
    if (g_res_qn == g_res_qcap) { g_res_qcap = g_res_qcap ? 2 * g_res_qcap : 256; g_res_q = realloc_or_die(g_res_q, g_res_qcap * sizeof *g_res_q, "the residency changes"); }
    g_res_q[g_res_qn++] = (res_op){CFBridgingRetain(r), add};
}
