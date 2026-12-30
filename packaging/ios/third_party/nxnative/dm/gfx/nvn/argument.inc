static uint64_t g_vt_addr[31]; static uint32_t g_vt_stride[31], g_vt_valid, g_vt_stride_valid;
static uint64_t g_ft_addr[31]; static uint32_t g_ft_valid;   // the fragment table's addresses as last set (enc_r_args): a waiting run of mesh draws is drawn before one changes
static uint64_t g_vbuf_resolve, g_vbuf_reuse, g_vbuf_set, g_vbuf_skip, g_vbuf_copies, g_vbuf_copy_bytes;   // copies: vertex streams at addresses not 4-byte aligned (vbuf_unaligned)
static inline void enc_r_vbuf_vb(id<MTL4RenderCommandEncoder> e, NSUInteger i, uint64_t gpu) {
    (void)e; uint32_t bit = 1u << i; za_check(gpu, "vertex table slot", (long)i);
    if ((g_vt_valid & bit) && g_vt_addr[i] == gpu) { g_vbuf_skip++; return; }
    if (rec_on()) rec_table_op(RO_T_ADDR, g_vt, gpu, i); else [g_vt setAddress:gpu atIndex:i];
    g_vt_addr[i] = gpu; g_vt_valid |= bit; g_vt_stride_valid &= ~bit; g_vbuf_set++;
}
static inline void enc_r_vbuf(id<MTL4RenderCommandEncoder> e, NSUInteger i, uint64_t gpu) {
    if (i >= 14 && i <= 29) g_vbuf_dirty |= 1u << (i < 16 ? i : i - 16);
    enc_r_vbuf_vb(e, i, gpu);
}
static inline void enc_r_args(id<MTL4RenderCommandEncoder> e, MTLRenderStages s, uint64_t gpu, NSUInteger i) {
    if (s == MTLRenderStageVertex) { enc_r_vbuf(e, i, gpu); return; }
    // A run of mesh draws is drawn with the fragment table as it is when the run is drawn: the run is drawn before the table changes, with the addresses its draws had
    za_check(gpu, "fragment table slot", (long)i);
    uint32_t bit = 1u << i;
    if ((g_ft_valid & bit) && g_ft_addr[i] == gpu) return;
    geo_mesh_ft_change(); g_ft_addr[i] = gpu; g_ft_valid |= bit;
    if (rec_on()) rec_table_op(RO_T_ADDR, g_ft, gpu, i); else [g_ft setAddress:gpu atIndex:i];
}
