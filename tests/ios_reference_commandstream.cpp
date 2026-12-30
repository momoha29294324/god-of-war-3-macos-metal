// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the actual iOS DCB adapter with controlled guest memory.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <map>
#include <string>
#include <vector>
#include "../packaging/ios/GnmLabels.h"

#include "GnmStop.h"

#define CHECK(expr) do { \
    if (!(expr)) { \
        std::fprintf(stderr, "FAIL %s:%d: %s\n", __func__, __LINE__, #expr); \
        return false; \
    } \
} while (0)

static std::map<uintptr_t, std::vector<uint32_t>> memory;
static std::function<void()> onFlush;
static unsigned flushes, mapped, reads, failFlush;
static std::string trace;
static bool recordTrace = true;

static void event(char c) { if (recordTrace) trace.push_back(c); }
static void reset() {
    memory.clear();
    onFlush = {};
    flushes = mapped = reads = failFlush = 0;
    trace.clear();
    recordTrace = true;
}

static const uint8_t *resolve(uintptr_t address, uint64_t bytes) {
    for (const auto &entry : memory) {
        uint64_t size = entry.second.size() * sizeof(uint32_t);
        if (address >= entry.first && address - entry.first <= size &&
            bytes <= size - (address - entry.first))
            return reinterpret_cast<const uint8_t *>(entry.second.data()) + (address - entry.first);
    }
    return nullptr;
}

extern "C" int gow3_ios_flush(int wait) {
    event('F');
    ++flushes;
    if (wait != 1 || (failFlush && flushes == failFlush)) return 0;
    if (onFlush) onFlush();
    return 1;
}

extern "C" int runtime_memory_is_mapped(uintptr_t address, uint64_t bytes) {
    event('M');
    ++mapped;
    return resolve(address, bytes) != nullptr;
}

extern "C" void runtime_memory_read_backing(uintptr_t address, void *dst, uint64_t bytes) {
    event('R');
    ++reads;
    const uint8_t *src = resolve(address, bytes);
    if (!src) std::abort();
    std::memcpy(dst, src, bytes);
}

static uint32_t type3(uint32_t op, uint32_t payloadWords) {
    return (3u << 30) | ((payloadWords - 1) << 16) | (op << 8);
}

static void marker(std::vector<uint32_t> &out, uint32_t value) {
    out.push_back(type3(0x10, 1));
    out.push_back(value);
}

static void indirect(std::vector<uint32_t> &out, uintptr_t address, uint32_t count, bool chain) {
    out.push_back(type3(0x3f, 3));
    out.push_back(static_cast<uint32_t>(address));
    out.push_back(static_cast<uint32_t>(address >> 32));
    out.push_back(count | (chain ? 1u << 20 : 0));
}

struct Context {
    std::vector<uint32_t> seen;
    std::vector<uint32_t> runSizes;
    bool fail = false;
};

static const char *execute(void *raw, const uint32_t *words, uint32_t count) {
    event('X');
    Context &ctx = *static_cast<Context *>(raw);
    ctx.runSizes.push_back(count);
    if (ctx.fail) return "decoder deliberately failed";
    for (uint32_t pc = 0; pc < count;) {
        uint32_t header = words[pc], type = header >> 30;
        uint32_t n = type == 2 ? 1 : 2 + ((header >> 16) & 0x3fff);
        if (type < 2 || n > count - pc) return "invalid run delivered to decoder";
        if (type == 3 && ((header >> 8) & 255) == 0x10) {
            if (n != 2) return "invalid marker";
            ctx.seen.push_back(words[pc + 1]);
        }
        pc += n;
    }
    return nullptr;
}

static const char *walk(Context &ctx, const std::vector<uint32_t> &root) {
    return g3_walk(&ctx, root.data(), static_cast<uint32_t>(root.size()), execute, nullptr);
}

static bool hasError(const char *error, const char *message) {
    return error && std::strcmp(error, message) == 0;
}

static bool nestedAndChained() {
    reset();
    constexpr uintptr_t a = 0x10000, b = 0x20000, c = 0x30000;
    auto &tail = memory[c];
    marker(tail, 6);
    auto &second = memory[b];
    marker(second, 3);
    indirect(second, c, static_cast<uint32_t>(tail.size()), false);
    marker(second, 4);
    auto &first = memory[a];
    marker(first, 2);
    indirect(first, b, static_cast<uint32_t>(second.size()), true);
    marker(first, 99); // unreachable: a chain replaces this chunk
    std::vector<uint32_t> root;
    marker(root, 1);
    root.push_back(2u << 30); // a type-2 packet is part of the same run
    indirect(root, a, static_cast<uint32_t>(first.size()), false);
    marker(root, 5);
    Context ctx;
    CHECK(!walk(ctx, root));
    CHECK(ctx.seen == std::vector<uint32_t>({1, 2, 3, 6, 4, 5}));
    CHECK(!ctx.runSizes.empty() && ctx.runSizes[0] == 3);
    CHECK(flushes == 3 && mapped == 3 && reads == 3);
    CHECK(trace == "XFMRXFMRXFMRXXX");
    return true;
}

static bool longChain() {
    reset();
    constexpr uintptr_t base = 0x40000;
    constexpr unsigned chunks = 12;
    for (unsigned i = 0; i < chunks; ++i) {
        auto &chunk = memory[base + i * 0x100];
        marker(chunk, 100 + i);
        if (i + 1 < chunks) {
            // Each nonfinal chunk has marker, IB, and an unreachable marker.
            indirect(chunk, base + (i + 1) * 0x100, i + 2 < chunks ? 8 : 2, true);
            marker(chunk, 999);
        }
    }
    std::vector<uint32_t> root;
    indirect(root, base, 8, true);
    marker(root, 888); // unreachable after a top-level chain
    Context ctx;
    CHECK(!walk(ctx, root));
    CHECK(ctx.seen.size() == chunks);
    for (unsigned i = 0; i < chunks; ++i) CHECK(ctx.seen[i] == 100 + i);
    CHECK(flushes == chunks && mapped == chunks && reads == chunks);
    return true;
}

static bool flushBeforeFetch() {
    reset();
    // Exercise the high address bits as well as the pending GPU-write model.
    constexpr uintptr_t target = 0x123400001000ull;
    marker(memory[target], 99);
    onFlush = [target] { memory[target][1] = 2; };
    std::vector<uint32_t> root;
    marker(root, 1);
    indirect(root, target, 2, false);
    marker(root, 3);
    Context ctx;
    CHECK(!walk(ctx, root));
    CHECK(ctx.seen == std::vector<uint32_t>({1, 2, 3}));
    CHECK(trace == "XFMRXX" && flushes == 1 && mapped == 1 && reads == 1);
    return true;
}

static bool errors() {
    reset();
    Context ctx;
    CHECK(hasError(walk(ctx, {0}), "GNM truncated DCB"));
    CHECK(ctx.seen.empty() && !flushes);
    CHECK(hasError(walk(ctx, {type3(0x10, 2), 7}), "GNM truncated DCB"));
    CHECK(hasError(walk(ctx, {type3(0x3f, 2), 0x1000, 0}), "GNM indirect packet or cyclic chain"));
    CHECK(hasError(walk(ctx, {type3(0x3f, 3) | 1, 0x1000, 0, 2}), "GNM indirect packet or cyclic chain"));
    CHECK(hasError(walk(ctx, {type3(0x3f, 3), 0x1000, 0, 0}), "GNM invalid indirect range or depth"));
    CHECK(!flushes && !mapped && !reads);

    reset();
    failFlush = 1;
    CHECK(hasError(walk(ctx, {type3(0x3f, 3), 0x1000, 0, 2}), "GNM invalid indirect range or depth"));
    CHECK(flushes == 1 && !mapped && !reads && trace == "F");

    reset();
    marker(memory[0x1000], 4);
    CHECK(hasError(walk(ctx, {type3(0x3f, 3), 0x1000, 0, 3}), "GNM invalid indirect range or depth"));
    CHECK(flushes == 1 && mapped == 1 && !reads && trace == "FM");

    reset();
    ctx.fail = true;
    std::vector<uint32_t> root;
    marker(root, 1);
    indirect(root, 0x1000, 2, false);
    CHECK(hasError(walk(ctx, root), "decoder deliberately failed"));
    CHECK(!flushes && !mapped && !reads);
    return true;
}

static bool depthAndCycleGuards() {
    reset();
    constexpr uintptr_t self = 0x1000;
    auto &recursive = memory[self];
    marker(recursive, 7);
    indirect(recursive, self, 6, false);
    Context ctx;
    CHECK(hasError(walk(ctx, {type3(0x3f, 3), static_cast<uint32_t>(self), 0, 6}),
                   "GNM invalid indirect range or depth"));
    CHECK(ctx.seen == std::vector<uint32_t>({7, 7, 7, 7}));
    CHECK(flushes == 4 && mapped == 4 && reads == 4);

    reset();
    recordTrace = false;
    indirect(memory[self], self, 4, true);
    ctx = {};
    CHECK(hasError(walk(ctx, {type3(0x3f, 3), static_cast<uint32_t>(self), 0, (1u << 20) | 4}),
                   "GNM indirect packet or cyclic chain"));
    CHECK(flushes == 65536 && mapped == 65536 && reads == 65536);
    return true;
}

static bool orderedLabels() {
    reset();
    constexpr uintptr_t addr=0x123400001000ull;
    memory[addr]={0xdead,0xbeef};
    uint32_t p[]={0x13,(uint32_t)addr,(uint32_t)(addr>>32),0xdead,~0u,10};
    CHECK(g3_queue_wait_ready(p,6));
    CHECK(!g3_queue_wait_ready(p,5));
    p[3]=0x55;
    CHECK(!g3_queue_wait_ready(p,6));
    // Encoding an EOP only makes the queue advance. It cannot publish
    // the result to guest-visible memory before the completion signal.
    g3_pending_label(addr,0x55,1,1);
    CHECK(g3_queue_wait_ready(p,6) && memory[addr][0]==0xdead);
    g3_pending_label(addr,0x1234567800000056ull,2,1);
    g3_pending_label(addr,0x55,1,0); // a late completion must not erase the replacement
    CHECK(!g3_queue_wait_ready(p,6));
    p[3]=0x56;
    CHECK(g3_queue_wait_ready(p,6));
    p[1]+=4;
    p[3]=0x7800;
    p[4]=0xff00;
    CHECK(!g3_queue_wait_ready(p,6));
    p[3]=0x5600;
    CHECK(g3_queue_wait_ready(p,6));
    g3_pending_label(addr,0x1234567800000056ull,2,0);
    CHECK(!g3_queue_wait_ready(p,6));
    g3_pending_label(addr,0x1234567800000056ull,3,1); // timestamp is unknown until completion
    CHECK(!g3_queue_wait_ready(p,6));
    p[0]=0x14;
    CHECK(g3_queue_wait_ready(p,6));
    p[1]+=4;
    CHECK(!g3_queue_wait_ready(p,6)); // unmapped memory never counts as satisfied
    p[0]=0x10;
    CHECK(!g3_queue_wait_ready(p,6));
    return true;
}

int main() {
    if (!orderedLabels()) return 1;
    if (!nestedAndChained() || !longChain() || !flushBeforeFetch() || !errors() || !depthAndCycleGuards())
        return 1;
    std::puts("PASS: iOS command stream");
    return 0;
}
