// SPDX-License-Identifier: GPL-2.0-or-later
// Offline-only adapter for ps4-native-mac's GCN recompiler.  All addresses in
// the reader are synthetic: no guest memory or runtime capture is consulted.
#include <gcn_recompiler.h>
#include "LiveShader.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <memory>
#include <stdexcept>
#include <vector>

static void need(bool ok, const char *why) {
    if (!ok) throw std::runtime_error(why);
}

static std::vector<uint8_t> read(const char *path, size_t limit) {
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    auto n = f.tellg();
    need(n >= 0 && static_cast<uint64_t>(n) <= limit, "bad input length");
    std::vector<uint8_t> result(static_cast<size_t>(n));
    f.seekg(0);
    f.read(reinterpret_cast<char *>(result.data()), n);
    need(f.good(), "cannot read input");
    return result;
}

static uint32_t word(const std::vector<uint8_t> &b, size_t at) {
    need(at + 4 <= b.size(), "short job");
    uint32_t v;
    std::memcpy(&v, b.data() + at, 4);
    return v;
}

struct Memory {
    static constexpr uint64_t fetch = 0x1000000, vertices = 0x2000000,
                              extended = 0x3000000, buffer = 0x4000000;
    std::array<uint8_t, 4096> code{};
    std::array<uint32_t, 128> table{};
    std::array<uint32_t, 256> ext{};
    bool strict = false, missed = false;
};

static bool readGuest(void *context, uint64_t address, void *out, uint64_t size) {
    auto &m = *static_cast<Memory *>(context);
    auto copy = [&](uint64_t base, const void *src, size_t bytes) {
        if (address < base || address - base > bytes || size > bytes - (address - base)) return false;
        std::memcpy(out, static_cast<const uint8_t *>(src) + (address - base), size);
        return true;
    };
    bool ok = copy(Memory::fetch, m.code.data(), m.code.size()) ||
              copy(Memory::vertices, m.table.data(), sizeof(m.table)) ||
              (m.strict && copy(Memory::extended, m.ext.data(), sizeof(m.ext)));
    if (!ok && m.strict) m.missed = true;
    return ok;
}

// This mode creates a single candidate, not a claim about a live draw. Its
// serialized upstream specialization retains all resource and runtime-state
// assumptions for gcn_shader_is_compatible. The caller must separately bind
// the blob to exact original code and validate both before selecting it.
static int prebake(const char *jobPath, const char *codePath, const char *outputPath) {
    const auto job = read(jobPath, 4096), input = read(codePath, 65536);
    need(job.size() >= 112 && !std::memcmp(job.data(), "G3SB", 4) && word(job, 4) == 3,
         "bad prebake job header");
    uint64_t id;
    std::memcpy(&id, job.data() + 8, sizeof(id));
    const uint32_t rsrc1 = word(job, 16), rsrc2 = word(job, 20);
    const uint32_t fetchReg = word(job, 24), tableReg = word(job, 28);
    const uint32_t count = word(job, 32), fetchWords = word(job, 36);
    const uint32_t extReg = word(job, 40), resources = word(job, 44);
    need(id && input.size() >= 8 && input.size() % 4 == 0 && count <= 12 &&
         fetchWords <= 256 && resources <= 64 &&
         job.size() == 112 + (resources + fetchWords) * 4, "bad prebake job sizes");
    need((count && fetchReg <= 14 && tableReg == 2 && fetchWords) ||
         (!count && fetchReg == 255 && tableReg == 255 && !fetchWords), "bad fetch pointers");
    need(extReg == 255 || extReg <= 14, "bad extended user-data pointer");

    Memory memory{};
    memory.strict = true;
    for (unsigned i = 0; i < 16; ++i) {
        memory.table[4*i] = 0x20000;
        memory.table[4*i+1] = 16u << 16;
        memory.table[4*i+2] = 65536;
        memory.table[4*i+3] = word(job, 48 + 4*i);
    }
    std::memcpy(memory.code.data(), job.data() + 112 + 4*resources, fetchWords*4);
    std::vector<uint32_t> code(input.size()/4), regs(0xd000);
    std::memcpy(code.data(), input.data(), input.size());
    regs[0x2c4a] = rsrc1;
    regs[0x2c4b] = rsrc2;
    gcn_profile profile{};
    gcn_profile_default_metal(&profile);
    profile.supports_depth_clip_control = true; // exactly the live renderer profile
    gcn_runtime_info rt{};
    need(gcn_runtime_info_from_regs(regs.data(), regs.size(), GCN_HW_VS, GCN_SW_VERTEX,
                                    &profile, &rt), "invalid VS registers");
    gcn_compile_desc desc{};
    desc.hw_stage = GCN_HW_VS;
    desc.sw_stage = GCN_SW_VERTEX;
    desc.code = code.data();
    desc.code_size = static_cast<uint32_t>(input.size());
    desc.hash = id;
    desc.flags = GCN_COMPILE_ALLOW_NO_FOOTER;
    desc.runtime = &rt;
    desc.profile = &profile;
    desc.read_guest = readGuest;
    desc.read_ctx = &memory;
    std::array<bool, 16> used{};
    auto pointer = [&](uint32_t reg, uint64_t address) {
        need(reg <= 14 && !used[reg] && !used[reg+1], "overlapping pointer");
        used[reg] = used[reg+1] = true;
        desc.user_data[reg] = static_cast<uint32_t>(address);
        desc.user_data[reg+1] = static_cast<uint32_t>(address >> 32);
    };
    if (count) {
        pointer(fetchReg, Memory::fetch);
        pointer(tableReg, Memory::vertices);
    }
    if (extReg != 255) pointer(extReg, Memory::extended);
    std::array<bool, 256> extUsed{};
    for (unsigned i = 0; i < resources; ++i) {
        const uint32_t item = word(job, 112 + 4*i);
        const uint32_t reg = item & 255, kind = (item >> 8) & 255, stride = item >> 24;
        need((stride == 16 || stride == 48 || stride == 64) && (kind == 0 || kind == 2),
             "unsupported resource seed");
        uint32_t *seed;
        if (reg < 16) {
            need(reg <= 12, "inline resource exceeds user data");
            for (unsigned j = 0; j < 4; ++j) {
                need(!used[reg+j], "overlapping inline resource");
                used[reg+j] = true;
            }
            seed = desc.user_data + reg;
        } else {
            const uint32_t at = reg - 16;
            need(extReg != 255 && at <= 252, "bad extended resource");
            for (unsigned j = 0; j < 4; ++j) {
                need(!extUsed[at+j], "overlapping extended resource");
                extUsed[at+j] = true;
            }
            seed = memory.ext.data() + at;
        }
        // Both static and captured candidates require a live V# comparison.
        const bool record = stride != 16;
        seed[0] = static_cast<uint32_t>(Memory::buffer);
        seed[1] = stride << 16;
        seed[2] = 4096 / stride;
        seed[3] = record ? 0x27204 : 0x77fac; // 32 float 4001 / 4x32 float 4567
    }
    char error[1024]{};
    gcn_shader *raw = nullptr;
    const auto result = gcn_compile(&desc, &raw, error, sizeof(error));
    std::unique_ptr<gcn_shader, decltype(&gcn_shader_destroy)> shader(raw, gcn_shader_destroy);
    need(result == GCN_OK && shader, error[0] ? error : "GCN compilation failed");
    need(!memory.missed, "prebake read unknown synthetic memory");
    gcn_shader_info info{};
    gcn_shader_get_info(shader.get(), &info);
    std::fprintf(stderr, "buffers=%u images=%u samplers=%u attributes=%u flat=%u "
                 "fetch=%u inline=%u failed=%u guest=%u image_tables=%u null_reads=%u\n",
                 info.num_buffers, info.num_images, info.num_samplers, info.num_vertex_attribs,
                 info.flatbuf_size_dw, info.has_fetch_shader, info.fetch_shader_inlined,
                 info.translation_failed, info.uses_guest_memory, info.num_image_tables,
                 info.null_image_reads);
    // Match LiveShader's supported resource and fetch path. Never emit a
    // candidate whose instructions or resources the live renderer drops.
    need(!info.translation_failed && !info.null_image_reads && info.num_buffers <= 12 &&
         info.num_images <= G3StageTextureLimit && info.num_samplers <= G3StageTextureLimit && !info.num_fmasks &&
         !info.num_image_tables && !info.uses_guest_memory && !info.fetch_shader_inlined &&
         info.flatbuf_size_dw >= 16 && info.flatbuf_size_dw <= 1024 &&
         info.num_vertex_attribs == count && info.has_fetch_shader == bool(count) &&
         (!count || info.fetch_shader_sgpr_base == fetchReg),
         "unsupported GCN translation or resource class");
    need(info.vertex_offset_sgpr == -1 && info.instance_offset_sgpr == -1,
         "unsupported vertex fetch offsets");
    for (unsigned i = 0; i < info.num_buffers; ++i) {
        gcn_buffer_binding b{};
        need(gcn_shader_get_buffer(shader.get(), i, &b) && !b.is_written && b.buffer_slot == i &&
             (b.type == GCN_BUFFER_GUEST || b.type == GCN_BUFFER_FLATBUF ||
              b.type == GCN_BUFFER_CLIP_PLANES), "unsupported buffer binding");
    }
    for (unsigned i = 0; i < info.num_images; ++i) {
        gcn_image_binding b{};
        need(gcn_shader_get_image(shader.get(), i, &b) && !b.is_storage && !b.is_atomic &&
             b.num_bindings == 1, "unsupported image binding");
    }
    for (unsigned i = 0; i < info.num_samplers; ++i) {
        gcn_sampler_binding b{};
        need(gcn_shader_get_sampler(shader.get(), i, &b), "unsupported sampler binding");
    }
    for (unsigned i = 0; i < count; ++i) {
        gcn_vertex_attrib a{};
        need(gcn_shader_get_vertex_attrib(shader.get(), i, &a) && a.location == i &&
             a.sgpr_base == tableReg && a.dword_offset % 4 == 0 && a.dword_offset / 4 < 16 &&
             !a.divisor && !a.step_rate && !a.inst_offset && !a.data_format && !a.num_format,
             "unsupported vertex attribute");
    }
    need(gcn_shader_is_compatible(shader.get(), desc.user_data, &rt, readGuest, &memory) &&
         !memory.missed, "seed specialization did not match itself");
    size_t n = 0;
    void *blob = nullptr;
    need(gcn_shader_serialize(shader.get(), &blob, &n) == GCN_OK && blob && n,
         "cannot serialize shader");
    std::unique_ptr<void, decltype(&gcn_free)> serialized(blob, gcn_free);
    gcn_shader *reloaded = nullptr;
    need(gcn_shader_deserialize(blob, n, 0, &reloaded, error, sizeof(error)) == GCN_OK && reloaded,
         error[0] ? error : "cannot restore shader");
    std::unique_ptr<gcn_shader, decltype(&gcn_shader_destroy)> restored(reloaded, gcn_shader_destroy);
    need(gcn_shader_is_compatible(restored.get(), desc.user_data, &rt, readGuest, &memory) &&
         !memory.missed, "restored specialization did not match its seed");
    std::ofstream out(outputPath, std::ios::binary);
    out.write(static_cast<const char *>(blob), n);
    out.close();
    need(out.good(), "cannot write serialized shader");
    return 0;
}

int main(int argc, char **argv) try {
    if (argc == 5 && !std::strcmp(argv[1], "--prebake")) return prebake(argv[2], argv[3], argv[4]);
    need(argc == 5, "usage: gcn-static-vertex job shader output.spv attributes.txt");
    auto job = read(argv[1], 4096);
    auto input = read(argv[2], 65536);
    need(job.size() >= 100 && !std::memcmp(job.data(), "G3SV", 4) && word(job, 4) == 1,
         "bad job header");
    uint64_t id;
    std::memcpy(&id, job.data() + 8, 8);
    const uint32_t rsrc1 = word(job, 16), rsrc2 = word(job, 20);
    const uint32_t fetchReg = word(job, 24), tableReg = word(job, 28);
    const uint32_t count = word(job, 32), fetchWords = word(job, 36);
    need(input.size() >= 8 && input.size() % 4 == 0 && id && count <= 12 &&
         fetchWords <= 256 && job.size() == 104 + fetchWords * 4, "bad job sizes");
    need((count && fetchReg <= 14 && tableReg == 2 && fetchWords) ||
         (!count && fetchReg == 255 && tableReg == 255 && !fetchWords), "bad fetch pointers");

    Memory memory{};
    for (unsigned i = 0; i < 16; ++i) {
        // The only compile-time information taken from these neutral V#s is
        // their static number class/swizzle; the address and stride merely
        // select Metal stage-in fetch, never enter the emitted recipe.
        memory.table[4*i] = 0x20000;
        memory.table[4*i+1] = 16u << 16;
        memory.table[4*i+2] = 65536;
        memory.table[4*i+3] = word(job, 40 + 4*i);
    }
    std::memcpy(memory.code.data(), job.data()+104, fetchWords*4);
    std::vector<uint32_t> code(input.size()/4);
    std::memcpy(code.data(), input.data(), input.size());
    std::vector<uint32_t> regs(0xd000);
    regs[0x2c4a] = rsrc1;
    regs[0x2c4b] = rsrc2;
    gcn_profile profile{};
    gcn_profile_default_metal(&profile);
    gcn_runtime_info rt{};
    need(gcn_runtime_info_from_regs(regs.data(), regs.size(), GCN_HW_VS, GCN_SW_VERTEX,
                                    &profile, &rt), "invalid VS registers");
    // The WAD does not contain the draw's clip mode. Emit raw GCN position;
    // the existing dynamic clip wrapper must apply the actual draw state.
    rt.vs.emulate_depth_negative_one_to_one = false;
    rt.vs.clip_disable = false;
    gcn_compile_desc desc{};
    desc.hw_stage = GCN_HW_VS;
    desc.sw_stage = GCN_SW_VERTEX;
    desc.code = code.data();
    desc.code_size = static_cast<uint32_t>(input.size());
    desc.hash = id;
    desc.flags = GCN_COMPILE_ALLOW_NO_FOOTER;
    desc.runtime = &rt;
    desc.profile = &profile;
    desc.read_guest = readGuest;
    desc.read_ctx = &memory;
    if (count) {
        desc.user_data[fetchReg] = static_cast<uint32_t>(Memory::fetch);
        desc.user_data[tableReg] = static_cast<uint32_t>(Memory::vertices);
    }
    char error[1024]{};
    gcn_shader *shader = nullptr;
    need(gcn_compile(&desc, &shader, error, sizeof(error)) == GCN_OK, error);
    gcn_shader_info info{};
    gcn_shader_get_info(shader, &info);
    std::fprintf(stderr, "buffers=%u images=%u samplers=%u attributes=%u flat=%u "
                 "fetch=%u inline=%u failed=%u guest=%u image_tables=%u null_reads=%u\n",
                 info.num_buffers, info.num_images, info.num_samplers, info.num_vertex_attribs,
                 info.flatbuf_size_dw, info.has_fetch_shader, info.fetch_shader_inlined,
                 info.translation_failed, info.uses_guest_memory, info.num_image_tables,
                 info.null_image_reads);
    // The upstream pass unconditionally declares a clip-plane buffer even
    // with mask zero. No instructions read it in this specialization.
    gcn_buffer_binding clip{};
    const bool unusedClip = info.num_buffers == 1 &&
        gcn_shader_get_buffer(shader, 0, &clip) && clip.type == GCN_BUFFER_CLIP_PLANES &&
        !clip.is_written && rt.vs.user_clip_plane_mask == 0;
    // G3L2/G3V1 do not encode buffer or texture specializations. Reject even
    // read-only buffers until a runtime can prove those specializations.
    need(!info.translation_failed && !info.uses_guest_memory && !info.null_image_reads &&
         !info.num_image_tables && unusedClip && !info.num_images && !info.num_samplers &&
         !info.num_fmasks && !info.fetch_shader_inlined && info.flatbuf_size_dw == 16 &&
         info.num_vertex_attribs == count && info.has_fetch_shader == bool(count) &&
         (!count || info.fetch_shader_sgpr_base == fetchReg),
         "unsupported vertex resource or fetch specialization");
    need(info.vertex_offset_sgpr == -1 && info.instance_offset_sgpr == -1,
         "fetch offset SGPR requires an unsupported layout");
    std::ofstream attrs(argv[4]);
    for (unsigned i = 0; i < count; ++i) {
        gcn_vertex_attrib a{};
        need(gcn_shader_get_vertex_attrib(shader, i, &a) && a.location == i &&
             a.sgpr_base == tableReg && a.dword_offset % 4 == 0 && a.dword_offset / 4 < 16 &&
             !a.divisor && !a.step_rate && !a.inst_offset && !a.data_format && !a.num_format,
             "unsupported vertex attribute");
        attrs << a.location << ' ' << unsigned(a.dest_vgpr) << ' ' << unsigned(a.num_elements)
              << ' ' << unsigned(a.sgpr_base) << ' ' << unsigned(a.dword_offset) << '\n';
    }
    attrs.close();
    need(attrs.good(), "cannot write attribute description");
    size_t n = 0;
    const uint32_t *spirv = gcn_shader_spirv(shader, &n);
    need(spirv && n, "empty SPIR-V");
    std::ofstream out(argv[3], std::ios::binary);
    out.write(reinterpret_cast<const char *>(spirv), n*4);
    out.close();
    gcn_shader_destroy(shader);
    need(out.good(), "cannot write shader");
    return 0;
} catch (const std::exception &e) {
    std::fprintf(stderr, "gcn-static-vertex: %s\n", e.what());
    return 1;
}
