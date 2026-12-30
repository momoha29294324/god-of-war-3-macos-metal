// SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
// SPDX-License-Identifier: GPL-2.0-or-later
// Only the CPU-side PM4 packet writer is shared with the desktop GNM
// driver. No window, Vulkan or command submission code is linked here.
#include "gpu/shadps4/core/libraries/gnmdriver/gnmdriver_init.h"
#include <cstdint>
#include <cstring>

namespace {
// A graphics type-3 SET_* packet contains one register offset, followed
// by the payload. Header count is the number of following dwords minus one.
template <typename... Values>
uint32_t *set(uint32_t *dst, uint32_t op, uint32_t offset, Values... values) {
    *dst++ = 0xc0000000u | (sizeof...(values) << 16) | (op << 8);
    *dst++ = offset;
    ((*dst++ = values), ...);
    return dst;
}
void finish(uint32_t *dst, const uint32_t *end) {
    *dst = 0xc0001000u | (uint32_t(end - dst - 2) << 16);
    dst[1] = 0;
}
constexpr uint32_t shader = 0x76, context = 0x69;
}

extern "C" uint32_t g3_init_hardware_200(uint32_t *commands, uint32_t capacity) {
    using namespace Libraries::GnmDriver;
    if (!commands || capacity < HwInitPacketSize) return 0;
    // ClearContextState and the base-console sequence from gnmdriver.cpp.
    static constexpr std::array clear{
        0xc0012800u, 0x80000000u, 0x80000000u, 0xc0001200u, 0u, 0xc0055800u,
        0x2ec47fc0u, 0xffffffffu, 0u, 0u, 0u, 10u,
    };
    constexpr auto words = InitSequence200.size() - 2;
    constexpr auto end = clear.size() + words;
    static_assert(end + 2 <= HwInitPacketSize);
    std::memcpy(commands, clear.data(), clear.size() * sizeof(uint32_t));
    std::memcpy(commands + clear.size(), InitSequence200.data() + 2, words * sizeof(uint32_t));
    finish(commands + end, commands + HwInitPacketSize);
    return HwInitPacketSize;
}

extern "C" int32_t g3_set_ps(uint32_t *dst, uint32_t capacity, const uint32_t *ps) {
    if (!dst || capacity < 40 || (ps && ps[1])) return -1;
    const auto *end = dst + 40;
    dst = set(dst, shader, 8, ps ? ps[0] : 0, 0);
    if (ps) {
        dst = set(dst, shader, 10, ps[2], ps[3]);
        dst = set(dst, context, 0x1c4, ps[4], ps[5]);
        dst = set(dst, context, 0x1b3, ps[6], ps[7]);
        dst = set(dst, context, 0x1b6, ps[8]);
        dst = set(dst, context, 0x1b8, ps[9]);
    }
    dst = set(dst, context, 0x203, ps ? ps[10] : 0);
    if (ps) dst = set(dst, context, 0x8f, ps[11]);
    finish(dst, end);
    return 0;
}

extern "C" int32_t g3_set_vs(uint32_t *dst, uint32_t capacity, const uint32_t *vs, uint32_t modifier) {
    constexpr uint32_t mask = 0xfcfffc3fu;
    if (!dst || capacity < 29 || !vs || vs[1] || (modifier & mask)) return -1;
    const auto *end = dst + 29;
    dst = set(dst, shader, 0x48, vs[0], 0);
    dst = set(dst, shader, 0x4a, modifier ? (vs[2] & mask) | modifier : vs[2], vs[3]);
    dst = set(dst, context, 0x207, vs[6]);
    dst = set(dst, context, 0x1b1, vs[4]);
    dst = set(dst, context, 0x1c3, vs[5]);
    finish(dst, end);
    return 0;
}

// GPU debug scopes are type-3 NOPs with a payload. Keep the packet sizes
// used by the guest so subsequent packets retain their original offsets.
static int32_t begin_scope(uint32_t *dst, uint32_t capacity, const char *text, const uint32_t *color) {
    if (!dst || !text || capacity < 2 || capacity > 0x4001) return -1;
    size_t length = strnlen(text, (capacity - 2) * 4);
    size_t n = length + (color ? 4 : 0);
    size_t words = ((n + 8) >> 2) + 2 * ((n + 12) >> 3);
    if (words + 2 != capacity || length + 1 + (color ? 12 : 0) > words * 4) return -1;
    dst[0] = 0xc0001000u | uint32_t(words << 16);
    dst[1] = color ? 0x6875000e : 0x68750001;
    auto *p = reinterpret_cast<unsigned char *>(dst + 2);
    std::memset(p, 0, words * 4);
    std::memcpy(p, text, length);
    if (color) std::memcpy(p + length + 9, color, 4);
    return 0;
}

extern "C" int32_t g3_push(uint32_t *dst, uint32_t capacity, const char *text) {
    return begin_scope(dst, capacity, text, nullptr);
}

extern "C" int32_t g3_marker(uint32_t *dst, uint32_t capacity, const char *text) {
    if (begin_scope(dst, capacity, text, nullptr)) return -1;
    dst[1] = 0x68750003;
    return 0;
}

extern "C" int32_t g3_push_color(uint32_t *dst, uint32_t capacity, const char *text, uint32_t color) {
    return begin_scope(dst, capacity, text, &color);
}

extern "C" int32_t g3_pop(uint32_t *dst, uint32_t capacity) {
    if (!dst || capacity != 6) return -1;
    dst[0] = 0xc0041000u;
    dst[1] = 0x68750002u;
    std::memset(dst + 2, 0, 16);
    return 0;
}

extern "C" int32_t g3_set_cs(uint32_t *dst, uint32_t capacity, const uint32_t *cs) {
    if (!dst || capacity < 25 || !cs || cs[1]) return -1;
    const auto *end = dst + 25;
    dst = set(dst, shader, 0x20c, cs[0], 0);
    dst = set(dst, shader, 0x212, cs[2], cs[3]);
    dst = set(dst, shader, 0x207, cs[4], cs[5], cs[6]);
    finish(dst, end);
    return 0;
}

extern "C" int32_t g3_dispatch(uint32_t *dst, uint32_t capacity, uint32_t x, uint32_t y,
                                uint32_t z, uint32_t flags) {
    if (!dst || capacity != 9 || ((x|y|z) >> 31)) return -1;
    dst[0] = 0xc0031502u | (flags & 1);
    dst[1] = x;
    dst[2] = y;
    dst[3] = z;
    dst[4] = (flags & 0x18) + 1;
    finish(dst + 5, dst + 9);
    return 0;
}
