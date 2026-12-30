// Readback buffers are kept once they have landed, by power-of-two size: a new one each time went into the residency set and out again after its submission, a commit each way
// (Tears of the Kingdom reads back about 5 render passes a frame on the iPhone: residency commits 250-600 ms every 300 frames against about 25 before, GitHub #931). At most 16 MB is kept
static pthread_mutex_t g_mrbuf_mu = PTHREAD_MUTEX_INITIALIZER; static __strong id<MTLBuffer> g_mrbuf[16]; static int g_mrbuf_n; static size_t g_mrbuf_bytes;
static id<MTLBuffer> mrbuf_get(size_t n) {
    size_t c = 4096; while (c < n) c <<= 1;
    id<MTLBuffer> b = nil;
    pthread_mutex_lock(&g_mrbuf_mu);
    for (int i = 0; i < g_mrbuf_n; i++) if (g_mrbuf[i].length == c) { b = g_mrbuf[i]; g_mrbuf[i] = g_mrbuf[--g_mrbuf_n]; g_mrbuf[g_mrbuf_n] = nil; g_mrbuf_bytes -= c; break; }
    pthread_mutex_unlock(&g_mrbuf_mu);
    if (!b && (b = [g_dev newBufferWithLength:c options:MTLResourceStorageModeShared])) res_add(b);
    return b;
}
static void mrbuf_put(id<MTLBuffer> b) {   // the readback has landed: the GPU is done with the buffer
    pthread_mutex_lock(&g_mrbuf_mu);
    int kept = g_mrbuf_n < 16 && g_mrbuf_bytes + b.length <= (16u << 20);
    if (kept) { g_mrbuf[g_mrbuf_n++] = b; g_mrbuf_bytes += b.length; }
    pthread_mutex_unlock(&g_mrbuf_mu);
    if (!kept) res_remove(b);
}
