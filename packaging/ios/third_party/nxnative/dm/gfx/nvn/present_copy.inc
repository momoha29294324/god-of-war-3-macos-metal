// The present's picture copied into ring slot k on g_q4 (DM_PRESENT_QUEUE, non-snapshot presents), behind the frame's work and ahead of the game's next, then g_pring_ev signalled
// to ticket there. Returns what the present samples, or nil, and that present stays on g_q4, when the slot cannot be made or the source is not a single-sample 2D texture.
// The copy is all of level 0, the only level the present samples (its sampler has no mip filter); the crop applies to it as to the source. Sampling decodes nothing the source
// would not: a view of the slot takes the source's swizzle and, for sRGB, the non-sRGB format present_raw_src gives. The caller has waited for the slot's last present, which ran
// after the slot's last copy (its last reader and writer), and reset the slot's allocator, which encodes this copy and then the present: a remade slot's old texture can go at once.
static id<MTLTexture> present_copy(id<MTLTexture> src, int k, uint64_t ticket) {
    if (src.textureType != MTLTextureType2D || src.sampleCount != 1) {
        static int once; if (!once++) MLOG("present: a source of texture type %lu with %lu samples is presented on the game's queue", (unsigned long)src.textureType, (unsigned long)src.sampleCount);
        return nil;
    }
    MTLTextureSwizzleChannels sw = src.swizzle;
    MTLPixelFormat vf = present_raw_pf(src.pixelFormat);
    int plain = sw.red == MTLTextureSwizzleRed && sw.green == MTLTextureSwizzleGreen && sw.blue == MTLTextureSwizzleBlue && sw.alpha == MTLTextureSwizzleAlpha;
    int need_view = vf != MTLPixelFormatInvalid || !plain;
    if (vf == MTLPixelFormatInvalid) vf = src.pixelFormat;
    id<MTLTexture> t = g_pring[k].tex;
    if (!t || t.width != src.width || t.height != src.height || t.pixelFormat != src.pixelFormat || need_view != !!(t.usage & MTLTextureUsagePixelFormatView)) {
        if (t) res_remove(t);
        g_pring[k].tex = g_pring[k].view = nil;
        MTLTextureDescriptor *d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:src.pixelFormat width:src.width height:src.height mipmapped:NO];
        d.storageMode = MTLStorageModePrivate; d.usage = MTLTextureUsageShaderRead | (need_view ? MTLTextureUsagePixelFormatView : 0);
        if (!(t = [g_dev newTextureWithDescriptor:d])) { RED_ONCE(180, "present: no texture for the copy's ring slot %d (%lux%lu format %lu); presented on the game's queue", k, (unsigned long)src.width, (unsigned long)src.height, (unsigned long)src.pixelFormat); return nil; }
        t.label = @"present copy"; res_add(t); res_commit(); g_pring[k].tex = t;
        MLOG("present: copy ring slot %d %lux%lu format %lu", k, (unsigned long)t.width, (unsigned long)t.height, (unsigned long)t.pixelFormat);
    }
    id<MTLTexture> v = g_pring[k].view;
    MTLTextureSwizzleChannels vs = v.swizzle;
    if (!need_view) v = t;
    else if (!v || v == t || v.pixelFormat != vf || memcmp(&vs, &sw, sizeof sw)) {
        v = [t newTextureViewWithPixelFormat:vf textureType:MTLTextureType2D levels:NSMakeRange(0, 1) slices:NSMakeRange(0, 1) swizzle:sw];
        if (!v) { RED_ONCE(181, "present: no view of the copy's ring slot %d (format %lu); presented on the game's queue", k, (unsigned long)vf); return nil; }
    }
    g_pring[k].view = v;
    id<MTL4CommandBuffer> cb = g_pring[k].cb;
    [cb beginCommandBufferWithAllocator:g_present_alloc4[k]];
    id<MTL4ComputeCommandEncoder> ce = [cb computeCommandEncoder];
    [ce barrierAfterQueueStages:MTLStageAll beforeStages:MTLStageBlit visibilityOptions:resource_vis()];   // after the frame's work
    [ce copyFromTexture:src sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(src.width, src.height, 1) toTexture:t destinationSlice:0 destinationLevel:0 destinationOrigin:MTLOriginMake(0, 0, 0)];
    [ce barrierAfterStages:MTLStageBlit beforeQueueStages:MTLStageAll visibilityOptions:resource_vis()];   // the game's next writes to its texture come after the copy
    [ce endEncoding]; cb_end(cb, nil);
    MTL4CommitOptions *o = [MTL4CommitOptions new];
    [o addFeedbackHandler:^(id<MTL4CommitFeedback> f) {
        if (!f.error) return;
        MLOG("[RED] present copy command buffer error: %s", f.error.description.UTF8String); gpu_lost_check(f.error, "present copy");
        // The GPU may skip the signal after a failed command buffer (fence_ev_raise): the present waiting for it goes on. Only then: a raise from here ahead of the queue's own
        // signal of an earlier ticket would let that signal lower the value
        static os_unfair_lock lk = OS_UNFAIR_LOCK_INIT;
        os_unfair_lock_lock(&lk); if (g_pring_ev.signaledValue < ticket) g_pring_ev.signaledValue = ticket; os_unfair_lock_unlock(&lk);
    }];
    os_unfair_lock_lock(&g_res_commit_mu);   // apart from the residency set's commit, as the snapshot copy's (snap_take)
    uint64_t elapsed = q4_commit_elapsed(&cb, 1, o);
    [g_q4 signalEvent:g_pring_ev value:ticket];
    os_unfair_lock_unlock(&g_res_commit_mu);
    q4_commit_slow(elapsed, "present_copy (present copy)");
    return v;
}
