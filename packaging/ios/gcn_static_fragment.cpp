// SPDX-License-Identifier: GPL-2.0-or-later
// Offline GCN fragment adapter. The legacy mode translates a resource-free,
// depth-only subset; --prebake serializes a runtime-checked candidate.
#include <gcn_recompiler.h>
#include "LiveShader.h"
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <string>
#include <vector>

static void require(bool ok, const char *message) {
    if (!ok) throw std::runtime_error(message);
}

static std::vector<uint8_t> read(const char *path, size_t maximum) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    require(in.good(), "cannot open input");
    const auto n = in.tellg();
    require(n > 0 && static_cast<size_t>(n) <= maximum, "invalid input length");
    std::vector<uint8_t> bytes(static_cast<size_t>(n));
    in.seekg(0);
    in.read(reinterpret_cast<char *>(bytes.data()), n);
    require(in.good(), "cannot read input");
    return bytes;
}

static uint32_t word(const uint8_t *p) {
    return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
}

// This second mode builds one *candidate*, using the linked stage metadata.
// Its serialized GCN specialization is not safe to bind without comparing
// the actual program and gcn_shader_is_compatible against the current draw.
struct SyntheticMemory {
    static constexpr size_t words = 1024;
    uint32_t eud[words]{}, images[words]{}, samplers[64*4]{};
    bool failed = false;
};

static bool readSynthetic(void *ctx, uint64_t address, void *out, uint64_t size) {
    auto &memory = *static_cast<SyntheticMemory *>(ctx);
    const uint32_t *region = nullptr;
    uint64_t offset = 0;
    size_t limit = sizeof(memory.eud);
    if (address >= 0x100000 && address - 0x100000 < sizeof(memory.eud)) {
        region = memory.eud;
        offset = address - 0x100000;
    } else if (address >= 0x200000 && address - 0x200000 < sizeof(memory.images)) {
        region = memory.images;
        offset = address - 0x200000;
    } else if (address >= 0x300000 && address - 0x300000 < sizeof(memory.samplers)) {
        region = memory.samplers;
        offset = address - 0x300000;
        limit = sizeof(memory.samplers);
    }
    if (!region || size > limit - offset) {
        // Each synthetic region is 256-byte aligned and sized, so even the
        // recompiler's aligned chunk probes fit whenever a real read fits.
        // Record every failure, including an exact 256-byte failed read.
        memory.failed = true;
        return false;
    }
    std::memcpy(out, reinterpret_cast<const uint8_t *>(region) + offset, size);
    return true;
}

static int prebake(char **argv) {
    const auto h = read(argv[2], 4096);
    const auto code = read(argv[3], 65536);
    const auto job = read(argv[5], 16384);
    const size_t header_len = (60 + size_t(h.size() >= 60 ? h[3] : 0) * 4 +
                               size_t(h.size() >= 60 ? h[56] : 0) * 2 + 3) & ~size_t(3);
    require(h.size() >= 60 && h.size() == header_len && word(&h[8]) == h.size() &&
            word(&h[12]) == 0xffffffffu, "invalid linked PS header");
    require(code.size() >= 12 && code.size() % 4 == 0 && word(code.data()) == 0xbeeb03ffu &&
            (uint64_t(word(&code[4])) + 1) * 8 >= code.size() &&
            (uint64_t(word(&code[4])) + 1) * 8 <= 65536, "invalid shader code");
    static constexpr size_t prefix = 16 + 16*4 + 32*4;
    static constexpr size_t samplerOffset = prefix + 2*sizeof(SyntheticMemory::eud);
    require(job.size() == samplerOffset + sizeof(SyntheticMemory::samplers) &&
            !std::memcmp(job.data(), "G3SF", 4) && word(job.data()+4) == 3 &&
            word(job.data()+8) <= 4 && word(job.data()+12) <= 3,
            "invalid synthetic candidate");
    uint32_t regs[10]{};
    for (unsigned i = 0; i < 10; ++i) regs[i] = word(&h[16+i*4]);
    const uint32_t r1 = regs[0], r2 = regs[1], depth = regs[8], inputs = regs[6] & 63;
    require(inputs <= 32 && inputs == h[56], "invalid linked interpolation count");

    SyntheticMemory memory{};
    for (unsigned i = 0; i < SyntheticMemory::words; ++i) {
        memory.eud[i] = word(job.data() + prefix + i*4);
        memory.images[i] = word(job.data() + prefix + sizeof(memory.eud) + i*4);
    }
    for (unsigned i = 0; i < sizeof(memory.samplers)/sizeof(uint32_t); ++i)
        memory.samplers[i] = word(job.data() + samplerOffset + i*4);
    gcn_profile profile{};
    gcn_profile_default_metal(&profile);
    profile.supports_depth_clip_control = true; // exactly LiveShader.cpp
    // Feed the same register decoder used by LiveShader rather than manually
    // reimplementing its interpretation of the PS settings and color state.
    // The VS export count and attachments below are candidates: a real draw
    // still has to match them through gcn_shader_is_compatible.
    std::vector<uint32_t> hw(0xd000);
    hw[0x2c0a] = r1;
    hw[0x2c0b] = r2;
    hw[0xa1b1] = 31 << 1; // permit each declared VS output index
    hw[0xa1b3] = regs[4];
    hw[0xa1b4] = regs[5];
    hw[0xa1b6] = inputs;
    hw[0xa1b8] = regs[7];
    hw[0xa1c4] = regs[2];
    hw[0xa1c5] = regs[3];
    hw[0xa202] = 0x10; // normal color operation
    hw[0xa203] = depth;
    hw[0xa2f8] = word(job.data()+12); // log2(sample count)
    for (unsigned i = 0; i < inputs; ++i)
        hw[0xa191+i] = word(job.data() + 16 + 16*4 + i*4);
    const unsigned color = word(job.data()+8);
    bool first = false;
    for (unsigned i = 0; i < 8; ++i) {
        if (color == 2 || !((regs[3] >> (4*i)) & 15) ||
            (color >= 3 && first)) continue;
        first = true;
        hw[0xa08e] |= 15u << (4*i);
        hw[0xa318+15*i] = 0x1000;
        // RGBA8, alternate swap (BGRA); CB number type 6 denotes sRGB.
        hw[0xa31c+15*i] = 0x28828 | ((color == 1 || color == 4) ? 6u << 8 : 0);
    }
    gcn_runtime_info runtime{};
    require(gcn_runtime_info_from_regs(hw.data(), hw.size(), GCN_HW_PS, GCN_SW_FRAGMENT,
                                       &profile, &runtime), "cannot decode candidate registers");
    std::vector<uint32_t> aligned(code.size()/4);
    std::memcpy(aligned.data(), code.data(), code.size());
    gcn_compile_desc desc{};
    desc.hw_stage = GCN_HW_PS;
    desc.sw_stage = GCN_SW_FRAGMENT;
    desc.code = aligned.data();
    desc.code_size = static_cast<uint32_t>(code.size());
    desc.hash = std::stoull(argv[4], nullptr, 16);
    require(desc.hash, "invalid program ID");
    desc.flags = GCN_COMPILE_ALLOW_NO_FOOTER;
    desc.runtime = &runtime;
    desc.profile = &profile;
    desc.read_guest = readSynthetic;
    desc.read_ctx = &memory;
    for (unsigned i = 0; i < 16; ++i) desc.user_data[i] = word(job.data()+16+i*4);
    gcn_shader *shader = nullptr;
    char error[1024]{};
    require(gcn_compile(&desc, &shader, error, sizeof(error)) == GCN_OK && shader, error);
    try {
        gcn_shader_info info{};
        gcn_shader_get_info(shader, &info);
        require(!memory.failed && !info.translation_failed && !info.null_image_reads &&
                info.num_buffers <= 12 && info.num_images <= G3StageTextureLimit &&
                info.num_samplers <= G3StageTextureLimit &&
                !info.num_vertex_attribs && !info.num_fmasks && !info.num_image_tables &&
                !info.uses_guest_memory && !info.fetch_shader_inlined &&
                info.flatbuf_size_dw >= 16 && info.flatbuf_size_dw <= 1024,
                "unsupported GCN translation, resource class or synthetic table read");
        for (unsigned i = 0; i < info.num_buffers; ++i) {
            gcn_buffer_binding b{};
            require(gcn_shader_get_buffer(shader, i, &b) &&
                    (b.type == GCN_BUFFER_GUEST || b.type == GCN_BUFFER_FLATBUF ||
                     b.type == GCN_BUFFER_CLIP_PLANES) && !b.is_written && b.buffer_slot == i,
                    "unsupported buffer binding");
        }
        for (unsigned i = 0; i < info.num_images; ++i) {
            gcn_image_binding b{};
            require(gcn_shader_get_image(shader, i, &b) && !b.is_storage && !b.is_atomic &&
                    b.num_bindings == 1, "unsupported image binding");
        }
        for (unsigned i = 0; i < info.num_samplers; ++i) {
            gcn_sampler_binding b{};
            require(gcn_shader_get_sampler(shader, i, &b), "unsupported sampler binding");
        }
        require(gcn_shader_is_compatible(shader, desc.user_data, &runtime, readSynthetic, &memory) &&
                !memory.failed, "GCN fragment specialization does not match its inputs");
        void *blob = nullptr;
        size_t size = 0;
        require(gcn_shader_serialize(shader, &blob, &size) == GCN_OK && blob && size,
                "cannot serialize GCN shader");
        std::ofstream out(argv[6], std::ios::binary);
        out.write(static_cast<const char *>(blob), size);
        out.close();
        gcn_free(blob);
        require(out.good(), "cannot write serialized shader");
    } catch (...) {
        gcn_shader_destroy(shader);
        throw;
    }
    gcn_shader_destroy(shader);
    return 0;
}

int main(int argc, char **argv) try {
    if (argc == 7 && std::strcmp(argv[1], "--prebake") == 0) return prebake(argv);
    require(argc == 5, "usage: g3-static-fragment ps-header code hash output");
    const auto h = read(argv[1], 4096);
    const auto code = read(argv[2], 65536);
    require(h.size() >= 60 && h[3] == 0 && h[56] == 0, "unsupported PS header resources or interpolants");
    require(word(&h[8]) == h.size() && word(&h[12]) == 0xffffffffu && h.size() == 60,
            "invalid PS header");
    require(code.size() >= 12 && code.size() % 4 == 0 && word(code.data()) == 0xbeeb03ffu &&
            word(&code[code.size() - 4]) == 0xbf810000u &&
            (uint64_t(word(&code[4])) + 1) * 8 >= code.size() &&
            (uint64_t(word(&code[4])) + 1) * 8 <= 65536, "invalid shader code");
    uint32_t regs[10];
    for (unsigned i = 0; i < 10; ++i) regs[i] = word(&h[16 + i * 4]);
    const uint32_t r1 = regs[0], r2 = regs[1], ena = regs[4], addr = regs[5], depth = regs[8];
    require(regs[2] == 1 && regs[3] == 0 && (regs[6] & 63) == 0 && (depth & 1) &&
            !(depth & ((1u << 1) | (1u << 2) | (1u << 7) | (1u << 8))) &&
            !(ena & addr & (1u << 14)), "unsupported attachment or sample state");

    gcn_profile profile{};
    gcn_profile_default_metal(&profile);
    gcn_runtime_info runtime{};
    runtime.hw_stage = GCN_HW_PS;
    runtime.sw_stage = GCN_SW_FRAGMENT;
    runtime.fp_round_mode32 = (r1 >> 12) & 3;
    runtime.fp_round_mode16_64 = (r1 >> 14) & 3;
    runtime.fp_denorm_mode32 = (r1 >> 16) & 3;
    runtime.fp_denorm_mode16_64 = (r1 >> 18) & 3;
    runtime.num_allocated_vgprs = ((r1 & 63) + 1) * 4;
    runtime.num_user_data = (r2 >> 1) & 31;
    runtime.num_input_vgprs = (r1 >> 24) & 3;
    runtime.dx10_clamp = (r1 >> 21) & 1;
    runtime.fs.en_flags = ena;
    runtime.fs.addr_flags = addr;
    runtime.fs.z_export_format = regs[2];
    runtime.fs.num_samples = 1; // The shader declares no sample-coverage input.
    runtime.fs.mrtz_mask = 1; // The validated header enables depth export only.
    runtime.fs.front_face_all_bits = (regs[7] >> 24) & 1;
    runtime.fs.depth_before_shader = (depth >> 12) & 1;

    std::vector<uint32_t> aligned(code.size() / 4);
    std::memcpy(aligned.data(), code.data(), code.size());
    gcn_compile_desc desc{};
    desc.hw_stage = GCN_HW_PS;
    desc.sw_stage = GCN_SW_FRAGMENT;
    desc.code = aligned.data();
    desc.code_size = static_cast<uint32_t>(code.size());
    desc.hash = std::stoull(argv[3], nullptr, 16);
    require(desc.hash, "invalid program ID");
    desc.flags = GCN_COMPILE_ALLOW_NO_FOOTER;
    desc.runtime = &runtime;
    desc.profile = &profile;
    // No guest-memory callback: any program needing one is outside this subset.
    gcn_shader *shader = nullptr;
    char error[1024]{};
    require(gcn_compile(&desc, &shader, error, sizeof(error)) == GCN_OK, error);
    gcn_shader_info info{};
    gcn_shader_get_info(shader, &info);
    const bool safe = !info.num_buffers && !info.num_images && !info.num_samplers &&
        !info.num_fmasks && !info.num_image_tables && !info.null_image_reads &&
        !info.uses_guest_memory && !info.translation_failed && !info.mrt_mask &&
        !info.has_discard && !info.zeroed_write_lanes && !info.unpredicated_wave_regions &&
        !info.per_subgroup_lane_ops && !info.per_lane_ends && info.flatbuf_size_dw == 16;
    if (!safe) {
        gcn_shader_destroy(shader);
        throw std::runtime_error("unsupported shader resources, exports or translation");
    }
    size_t count = 0;
    const uint32_t *spirv = gcn_shader_spirv(shader, &count);
    if (!spirv || !count) {
        gcn_shader_destroy(shader);
        throw std::runtime_error("empty shader");
    }
    std::ofstream out(argv[4], std::ios::binary);
    out.write(reinterpret_cast<const char *>(spirv), count * sizeof(uint32_t));
    out.close();
    const bool written = out.good();
    gcn_shader_destroy(shader);
    require(written, "cannot write shader");
    return 0;
} catch (const std::exception &error) {
    std::fprintf(stderr, "g3-static-fragment: %s\n", error.what());
    return 1;
}
