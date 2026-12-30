// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * PS4Recomp - native Metal rendering backend for the GNM command processor (see ps4_gnm_draw.h).
 *
 * The draw / dispatch logic follows shadPS4's Vulkan renderer:
 *   src/video_core/renderer_vulkan/vk_rasterizer.cpp      (Draw, DispatchDirect, BindResources,
 *                                                          BindBuffers, BindTextures,
 *                                                          BeginRendering, FilterDraw,
 *                                                          UpdateViewportScissorState)
 *   src/video_core/renderer_vulkan/vk_pipeline_cache.cpp  (shader permutations, runtime info)
 *   src/video_core/renderer_vulkan/vk_graphics_pipeline.cpp (vertex inputs, pipeline state)
 *   src/video_core/renderer_vulkan/liverpool_to_vk.cpp    (ColorBufferClearValue, quad lists)
 *   src/video_core/amdgpu/regs.cpp                        (Regs::SetDefaults)
 * SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Environment:
 *   PS4_GNM_METAL_DRAW=0     disable GPU work (fences/interrupts still produced)
 *   PS4_GNM_TRACE=<n>        log every draw/dispatch of the first n submits that contain work
 *   PS4_GNM_MSL_DUMP=<dir>   write the generated MSL of every compiled shader
 *   PS4_GNM_GPU_TIMEOUT=<ms> command buffer watchdog (default 4000)
 */
// ---- occlusion queries (ZpassDone, ps4_gnm_draw.h)
// The guest layout, per shadPS4 src/video_core/amdgpu/liverpool.cpp (EventWrite, PixelPipeStatDump
// with EventIndex::ZpassDone: one u64 per counter pair, `results += 2`, num_counter_pairs 8, 16 in
// Neo mode, valid bit 0x8000000000000000) and the SDK's Gnm::OcclusionQueryResults (per render
// backend a begin and an end u64, the end written by the event at the begin field + 8).
// Counting: between two ZPASS_DONE events every game draw of a pass, while a query is open, counts
// into one 8-byte slot of that pass's visibility buffer (an interval); each event closes the
// interval, and after the GPU its slots are added to the running count it writes. Once the process
// has seen a ZPASS_DONE, every game pass gets a visibility buffer (its draws in Disabled mode while
// no query is open), so a query beginning inside a pass does not end it. Clear-only passes get none.
// Nothing here allocates per event or per pass once the pools are warm: buffers and event records
// are pooled for the process lifetime, the fence actions capture one pointer (std::function's small
// buffer), and the open queries are a fixed array.
namespace {
constexpr uint32_t kOcclSlots = 4096; // 8-byte slots per visibility buffer (32 KiB)
struct OcclBuf {
    id<MTLBuffer> buf = nil;
    uint32_t used = 0;              // slots handed out in its pass (encoder side, while the pass is open)
    std::atomic<uint32_t> refs{0}; // its pass while open, and every interval slot in it not yet read
};
struct OcclSlotRef {
    OcclBuf* buf;
    uint32_t slot;
};
// One ZPASS_DONE event: the slots of the interval it closes (chained when there are more) and the
// guest counters it writes after the GPU.
struct OcclEvent {
    static constexpr uint32_t kSlots = 30;
    GuestContext* ctx = nullptr;
    uint64_t addr = 0;
    uint32_t backends = 0;
    uint32_t n = 0;
    OcclSlotRef slots[kSlots];
    OcclEvent* next = nullptr;
};
struct OcclPool {
    std::mutex mu;
    std::vector<OcclBuf*> bufs;
    OcclEvent* events = nullptr; // free list through next
};
OcclPool& Pool() {
    static OcclPool* p = [] {
        OcclPool* q = new OcclPool;
        q->bufs.reserve(256);
        return q;
    }();
    return *p;
}
// A buffer for a new pass (refs 1: the pass), resident once.
OcclBuf* OcclTake() {
    OcclBuf* b = nullptr;
    {
        std::lock_guard<std::mutex> lk(Pool().mu);
        if (!Pool().bufs.empty()) {
            b = Pool().bufs.back();
            Pool().bufs.pop_back();
        }
    }
    if (!b) {
        id<MTLBuffer> m = [S.dev newBufferWithLength:kOcclSlots * 8 options:MTLResourceStorageModeShared];
        if (!m) return nullptr;
        memset(m.contents, 0, kOcclSlots * 8);
        S.be->MakeResident(m, GnmResidencyClass::Builtin);
        b = new OcclBuf;
        b->buf = m;
    }
    b->used = 0;
    b->refs.store(1, std::memory_order_relaxed);
    return b;
}
// Back to the pool, its used slots zeroed, once its pass and every slot read let it go. Only ever
// after the GPU (fence actions), so a later pass cannot reuse it while one still writes it.
void OcclRelease(OcclBuf* b) {
    if (b->refs.fetch_sub(1, std::memory_order_acq_rel) != 1) return;
    memset(b->buf.contents, 0, (size_t)b->used * 8);
    std::lock_guard<std::mutex> lk(Pool().mu);
    Pool().bufs.push_back(b);
}
OcclEvent* OcclEventTake() {
    OcclEvent* e = nullptr;
    {
        std::lock_guard<std::mutex> lk(Pool().mu);
        if ((e = Pool().events)) Pool().events = e->next;
    }
    if (!e) e = new OcclEvent;
    e->n = 0;
    e->next = nullptr;
    return e;
}
void OcclEventFree(OcclEvent* e) {
    std::lock_guard<std::mutex> lk(Pool().mu);
    OcclEvent* last = e;
    while (last->next) last = last->next;
    last->next = Pool().events;
    Pool().events = e;
}

constexpr uint32_t kOcclOpen = 256;        // queries open at once (more: logged, not counted)
constexpr uint64_t kOcclOpenPresents = 2; // a query not ended within this many presents is dropped
struct OcclOpenQuery {
    uint64_t addr;    // its begin address
    uint64_t present; // S.present_idx at its begin
};
struct OcclState {
    bool seen = false;     // a ZPASS_DONE has been seen: every game pass gets a visibility buffer
    bool counting = false; // a query is open
    OcclOpenQuery open[kOcclOpen];
    uint32_t n_open = 0;
    OcclBuf* pass = nullptr; // the visibility buffer of the last game pass (null: none)
    uint64_t pass_serial = 0; // the encoder serial of that pass
    int64_t slot = -1;        // the current interval's slot in `pass` (-1: none yet)
    OcclEvent* interval = nullptr; // the slots counted since the last event (head, tail)
    OcclEvent* tail = nullptr;
    uint64_t mode_serial = 0; // the encoder and offset the mode was last set for
    int64_t mode_offset = -1; // (-1: disabled, the mode a render pass begins with)
    uint32_t cc_logged[4] = {};
    uint32_t n_cc_logged = 0;
};
OcclState g_occl; // encoder side

// The last game pass has ended (or is ending): its buffer goes back after the GPU.
void OcclPassEnded() {
    OcclState& o = g_occl;
    if (!o.pass) return;
    OcclBuf* b = o.pass;
    o.pass = nullptr;
    o.slot = -1;
    AfterGpuImpl([b] { OcclRelease(b); }, kQueueGfx);
}

id<MTLBuffer> OcclPassBuffer(bool game_draw) {
    OcclState& o = g_occl;
    OcclPassEnded(); // BeginPass has ended the previous pass
    if (!game_draw || !o.seen) return nil;
    o.pass = OcclTake();
    return o.pass ? o.pass->buf : nil;
}

void OcclPassBegun() {
    if (g_occl.pass) g_occl.pass_serial = S.be->EncoderSerial();
}

// DB_COUNT_CONTROL (GFX7: ZPASS_INCREMENT_DISABLE bit 0, PERFECT_ZPASS_COUNTS bit 1, SAMPLE_RATE
// bits 4-6 = log2 of the samples counted per pixel, as radeonsi programs it from the framebuffer's
// sample count). Metal counts every sample that passes, which is what the DB counts when
// SAMPLE_RATE matches the target's sample count; the first distinct values are logged so a
// mismatch shows.
void OcclNoteCountControl(uint32_t cc) {
    OcclState& o = g_occl;
    for (uint32_t i = 0; i < o.n_cc_logged; ++i)
        if (o.cc_logged[i] == cc) return;
    if (o.n_cc_logged == 4) return;
    o.cc_logged[o.n_cc_logged++] = cc;
    unsigned long samples = 1;
    for (int i = 0; i < 9; ++i) {
        id<MTLTexture> t = i < 8 ? S.pass.color[i] : S.pass.depth;
        if (t) {
            samples = (unsigned long)t.sampleCount;
            break;
        }
    }
    fprintf(stderr,
            "[gnm-draw] occlusion queries: DB_COUNT_CONTROL 0x%x (increment disable %u, perfect counts %u, "
            "sample rate %u = %ux) on a %lux pass (first 4 values logged)\n",
            cc, cc & 1, (cc >> 1) & 1, (cc >> 4) & 7, 1u << ((cc >> 4) & 7),
            samples);
}

void OcclBeforeDraw(uint32_t count_control) {
    OcclState& o = g_occl;
    if (o.pass && o.pass_serial != S.be->EncoderSerial()) OcclPassEnded(); // that pass ended
    if (!o.pass) { // a pass without a visibility buffer: the draw cannot count
        S.n_occl_missed += o.counting && !(count_control & 1);
        return;
    }
    const uint64_t serial = o.pass_serial;
    if (o.mode_serial != serial) { // a new pass begins with visibility results disabled
        o.mode_serial = serial;
        o.mode_offset = -1;
    }
    int64_t off = -1;
    if (o.counting) {
        OcclNoteCountControl(count_control);
        if (!(count_control & 1)) { // ZPASS_INCREMENT_DISABLE: the draw does not count
            if (o.slot < 0) {
                // ZpassDoneImpl ends a pass whose slots are used up, so one is free here
                o.slot = o.pass->used++;
                if (!o.tail || o.tail->n == OcclEvent::kSlots) {
                    OcclEvent* e = OcclEventTake();
                    (o.tail ? o.tail->next : o.interval) = e;
                    o.tail = e;
                }
                o.tail->slots[o.tail->n++] = {o.pass, (uint32_t)o.slot};
                o.pass->refs.fetch_add(1, std::memory_order_relaxed);
            }
            off = o.slot * 8;
            S.n_occl_draws++;
        }
    }
    if (o.mode_offset == off) return;
    S.be->SetVisibilityResultMode(off < 0 ? MTLVisibilityResultModeDisabled : MTLVisibilityResultModeCounting,
                                  off < 0 ? 0 : (uint64_t)off);
    o.mode_offset = off;
}

// After the GPU: the interval's slots added to the running count, the guest counters written.
void OcclEventDone(OcclEvent* ev) {
    static uint64_t total = 0; // the DB's running ZPASS count (backend 0); fence actions run in order
    for (OcclEvent* e = ev; e; e = e->next) {
        for (uint32_t i = 0; i < e->n; ++i) {
            total += ((const uint64_t*)e->slots[i].buf->buf.contents)[e->slots[i].slot];
            OcclRelease(e->slots[i].buf);
        }
    }
    GuestContext* ctx = ev->ctx;
    const uint64_t addr = ev->addr, bytes = (uint64_t)ev->backends * 16;
    if (ctx && ctx->mem_base && addr != 0 && addr < ctx->mem_size && bytes <= ctx->mem_size - addr) {
        uint64_t* r = (uint64_t*)(ctx->mem_base + addr);
        constexpr uint64_t kValid = 0x8000000000000000ull;
        r[0] = (total & ~kValid) | kValid;
        for (uint32_t i = 1; i < ev->backends; ++i) r[i * 2] = kValid;
    }
    OcclEventFree(ev);
}

void ZpassDoneImpl(uint64_t addr, uint32_t backends) {
    FlushPendingTess();
    OcclState& o = g_occl;
    o.seen = true;
    S.n_occl_events++;
    // queries never ended stop counting after kOcclOpenPresents presents
    const uint64_t now = S.present_idx;
    uint32_t kept = 0;
    for (uint32_t i = 0; i < o.n_open; ++i)
        if (now <= o.open[i].present + kOcclOpenPresents) o.open[kept++] = o.open[i];
    if (kept != o.n_open) {
        static bool logged = false;
        if (!logged) {
            logged = true;
            fprintf(stderr, "[gnm-draw] occlusion queries: %u never ended within %llu presents, dropped (logged once)\n",
                    o.n_open - kept, (unsigned long long)kOcclOpenPresents);
        }
        o.n_open = kept;
    }
    // an end (the begin address + 8 of an open query), or a begin
    bool ended = false;
    for (uint32_t i = o.n_open; i-- > 0;) {
        if (o.open[i].addr == addr - 8) {
            o.open[i] = o.open[--o.n_open];
            ended = true;
            break;
        }
    }
    if (!ended) {
        if (o.n_open < kOcclOpen) {
            o.open[o.n_open++] = {addr, now};
        } else {
            static bool logged = false;
            if (!logged) {
                logged = true;
                fprintf(stderr, "[gnm-draw] occlusion queries: more than %u open at once; the query at 0x%llx does "
                                "not count (logged once)\n", kOcclOpen, (unsigned long long)addr);
            }
        }
    }
    OcclEvent* ev = o.interval ? o.interval : OcclEventTake();
    o.interval = o.tail = nullptr;
    o.slot = -1;
    ev->ctx = S.ctx;
    ev->addr = addr;
    ev->backends = backends;
    const bool counting = o.n_open != 0;
    if (o.pass && o.pass_serial != S.be->EncoderSerial()) OcclPassEnded();
    // a render pass open without a buffer when counting starts (one begun before the first
    // ZPASS_DONE), or one whose slots are used up, ends here: the next draw begins a pass with one
    if (counting && S.be->OpenEncoder() == GnmEncoder::Render && (!o.pass || o.pass->used >= kOcclSlots)) {
        EndEncoders();
        OcclPassEnded();
        S.n_occl_splits++;
        S.occl_splits_total++;
    }
    o.counting = counting;
    AfterGpuImpl([ev] { OcclEventDone(ev); }, kQueueGfx);
}

} // namespace

void ZpassDone(uint64_t addr, uint32_t backends) {
    static std::atomic<bool> logged{false};
    if (!logged.exchange(true))
        fprintf(stderr, "[gnm-draw] occlusion queries: first ZPASS_DONE at 0x%llx, %u backends (logged once)\n",
                (unsigned long long)addr, backends);
    if (!S.enabled.load(std::memory_order_acquire)) {
        // no renderer: the event's counts are 0 (valid), as for a query over nothing
        AfterGpu([addr, backends] {
            GuestContext* ctx = S.ctx;
            if (!ctx || !ctx->mem_base || addr == 0 || addr >= ctx->mem_size || (uint64_t)backends * 16 > ctx->mem_size - addr)
                return;
            uint64_t* r = (uint64_t*)(ctx->mem_base + addr);
            for (uint32_t i = 0; i < backends; ++i) r[i * 2] = 0x8000000000000000ull;
        });
        return;
    }
    encq::Defer([=] { ZpassDoneImpl(addr, backends); });
}
