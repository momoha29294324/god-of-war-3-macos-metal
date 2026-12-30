// The present command buffer's GPU time (its commit feedback: from its first to its last command, the MetalFX scaler and the present pass), every 600 presents as p50 / p95, apart
// for presents through MetalFX and through the bilinear pass. Under g_pq_mu (the feedback handler)
static void present_gpu_note(double s, int fx) {
    static double v[2][600]; static int n[2];
    if (!(s > 0 && s < 1)) return;
    v[fx][n[fx]++] = s * 1e3;
    if (n[fx] < 600) return;
    double *a = v[fx]; for (int i = 1; i < 600; i++) { double x = a[i]; int j = i - 1; while (j >= 0 && a[j] > x) { a[j + 1] = a[j]; j--; } a[j + 1] = x; }
    MLOG("present command buffer GPU time over 600 presents %s: p50 %.3f ms, p95 %.3f ms, max %.3f ms", fx ? "through MetalFX" : "through the bilinear pass", a[299], a[569], a[599]);
    n[fx] = 0;
}
