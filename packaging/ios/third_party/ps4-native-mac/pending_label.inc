// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * PS4 GNM command processor for PS4Recomp.
 *
 * Walks the PM4 streams submitted through libSceGnmDriver (graphics DCB/CCB and the compute
 * rings), maintains the Liverpool register file, executes CP DMA, writes fences/labels and raises
 * interrupts. Draws and dispatches are executed natively on Metal by ps4_gnm_draw.mm.
 *
 * Packet handling follows shadPS4 src/video_core/amdgpu/liverpool.cpp (ProcessGraphics,
 * ProcessCeUpdate, ProcessCompute) and pm4_cmds.h.
 * SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
enum : uint32_t {
    kDataSelNone = 0,
    kDataSel32 = 1,
    kDataSel64 = 2,
    kDataSelGpuClock64 = 3,
    kDataSelPerfCounter = 4,
    kDataSelGdsMemStore = 5,
};
// Fence values that encoded but not yet completed GPU work will write (EOP / RELEASE_MEM /
// EOS), per GNM queue: the key is the dword address with the queue in bit 0 (PendingKey). Work
// encoded after a wait that such a value meets runs after the writing work when both are on one
// Metal queue (every GNM queue, or the waiting queue's own work).
static std::mutex g_pending_mu;
struct PendingValue {
    uint32_t v;
    int ring; // the compute ring that will write it (-1: graphics)
};
static std::unordered_map<uint64_t, PendingValue> g_pending_labels; // PendingKey -> value
static inline uint64_t PendingKey(uint64_t dword_addr, int queue) { return dword_addr | (queue ? 1u : 0u); }
// queue: the issuing GNM queue (the CP's when the label is added; the fence action passes it on);
// ring: the compute ring (CP slot) it belongs to, -1 for graphics.
static void PendingLabel(uint64_t addr, uint32_t data_sel, uint32_t lo, uint32_t hi, bool add, int queue,
                         int ring = -1) {
    if (data_sel != kDataSel32 && data_sel != kDataSel64) return;
    std::lock_guard<std::mutex> lk(g_pending_mu);
    auto set = [&](uint64_t a, uint32_t v) {
        const uint64_t key = PendingKey(a, queue);
        if (add) {
            g_pending_labels[key] = {v, ring};
        } else {
            auto it = g_pending_labels.find(key);
            if (it != g_pending_labels.end() && it->second.v == v) g_pending_labels.erase(it);
        }
    };
    if (data_sel == kDataSel32) {
        set(addr & ~3ULL, lo);
    } else {
        set(addr & ~7ULL, lo);
        set((addr & ~7ULL) + 4, hi);
    }
}

// The pending value of GNM queue `queue` at the dword `addr` (ring: its compute ring, optional).
static bool PendingLabelValue(uint64_t addr, int queue, uint32_t *out, int *ring = nullptr) {
    std::lock_guard<std::mutex> lk(g_pending_mu);
    auto it = g_pending_labels.find(PendingKey(addr & ~3ULL, queue));
    if (it == g_pending_labels.end()) return false;
    *out = it->second.v;
    if (ring) *ring = it->second.ring;
    return true;
}
static bool WaitSatisfied(uint32_t function, uint32_t v, uint32_t ref) {
    switch (function) {
    case 1: return v < ref;
    case 2: return v <= ref;
    case 3: return v == ref;
    case 4: return v != ref;
    case 5: return v >= ref;
    case 6: return v > ref;
    default: return true;
    }
}

// What meets a memory WAIT_REG_MEM of the CP's current queue right now: its value in memory, a
// value pending from GPU work of the same GNM queue or of the other one, or nothing yet. A register
// wait (or one outside guest memory) counts as met by memory.
enum class WaitMet { Memory, PendingOwn, PendingOther, Unmet };
static WaitMet WaitMetBy(GuestContext *ctx, const uint32_t *p, uint32_t payload_dw, int *other_ring = nullptr) {
    if (payload_dw < 5 || !((p[0] >> 4) & 1u)) return WaitMet::Memory;
    const uint32_t function = p[0] & 0x7u;
    const uint64_t addr = ((uint64_t)p[1] & ~3ULL) | ((uint64_t)(p[2] & 0xFFFFu) << 32);
    const uint32_t *src = (const uint32_t *)GuestMemPtr(ctx, addr, 4);
    if (!src) return WaitMet::Memory;
    if (WaitSatisfied(function, __atomic_load_n(src, __ATOMIC_SEQ_CST) & p[4], p[3])) return WaitMet::Memory;
    const int own = CpQueue();
    uint32_t pv;
    if (PendingLabelValue(addr, own, &pv) && WaitSatisfied(function, pv & p[4], p[3])) return WaitMet::PendingOwn;
    if (PendingLabelValue(addr, !own, &pv, other_ring) && WaitSatisfied(function, pv & p[4], p[3])) return WaitMet::PendingOther;
    return WaitMet::Unmet;
}
static bool WaitRegMemReady(GuestContext *ctx, const uint32_t *p, uint32_t payload_dw) {
    return WaitMetBy(ctx, p, payload_dw) != WaitMet::Unmet;
}
