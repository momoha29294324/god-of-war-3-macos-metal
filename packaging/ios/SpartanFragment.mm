// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only. Use the paired register ABI and check its resource specialization
// against the recorded SPSM bindings before reusing or recompiling the program.
#include "PrebakeTool.cpp"
#include <api/gcn_shader_internal.h>
#include <compat/host_fp_env.h>
#include <shader_recompiler/recompiler.h>
#include <shader_recompiler/backend/spirv/emit_spirv.h>
#import "SingleSampleMSL.h"

namespace {
// Reverse only the direct table loads emitted for these fragment programs.
// Guest addresses are dictionary keys. Never dereference them or persist them.
struct Tables {
    std::unordered_map<u64,u32> words;
    bool failed = false;

    static bool read(void *ctx, u64 address, void *dst, u64 size) {
        auto &t = *static_cast<Tables *>(ctx);
        auto it = t.words.find(address);
        if (size != 4 || it == t.words.end()) {
            t.failed = true;
            return false;
        }
        std::memcpy(dst, &it->second, 4);
        return true;
    }

    void build(const gcn_shader &base, const std::vector<u32> &flat) {
        const auto &ops = base.info.srt_info.program;
        size_t pc = 0;
        auto next = [&]() {
            check(pc < ops.size(), "short SRT instruction");
            return ops[pc++];
        };
        u64 ptr = 0;
        while (pc < ops.size()) {
            auto op = Shader::SrtOp(next());
            if (op == Shader::SrtOp::End) break;
            if (op == Shader::SrtOp::PushPtrUd) {
                u32 slot = next();
                check(!ptr && slot < 15, "unsupported SRT pointer");
                ptr = flat[slot] | (u64(flat[slot+1] & 0xffffu) << 32);
            } else if (op == Shader::SrtOp::CopyImm) {
                u32 src = next(), dst = next();
                check(ptr && dst >= 16 && dst < flat.size(), "invalid SRT load");
                auto [i, added] = words.emplace(ptr + u64(src)*4, flat[dst]);
                check(added || i->second == flat[dst], "conflicting SRT values");
            } else {
                check(op == Shader::SrtOp::PopPtr, "unsupported SRT addressing");
                ptr = 0;
            }
        }
        std::vector<u32> verify(flat.size());
        check(gcn_shader_build_flatbuf(&base, flat.data(), read, this, verify.data(), verify.size())
              && !failed && verify == flat, "SRT did not reproduce captured bindings");
    }
};

// Same front end and SPIR-V emitter as gcn_compile. Keep the paired native
// RuntimeInfo intact rather than interpreting another backend's ABI.
Shader::StageSpecialization specialization(const gcn_shader &base, const std::vector<u32> &flat,
                                            Shader::Info &info) {
    info.user_data = std::span<const u32>(flat.data(), 16);
    info.flattened_ud_buf = flat;
    return {info, base.runtime, base.profile, Shader::Backend::Bindings{}};
}

void translate(Translation &t, const gcn_shader &base, const std::vector<u32> &flat,
               const void *code, u32 length, u64 program) {
    Tables tables;
    tables.build(base, flat);
    GcnShim::GuestMemoryScope scope{Tables::read, &tables};
    const GcnShim::HostFpEnvScope fp;
    auto &sh = *t.shader;
    sh.runtime = base.runtime;
    sh.profile = base.profile;
    sh.code_size = length;
    std::copy_n(flat.data(), 16, sh.user_data.data());
    std::vector<u32> words(length/4);
    std::memcpy(words.data(), code, length);
    Shader::ShaderParams params{.user_data = std::span<const u32,16>(sh.user_data),
                                .code = words, .hash = program};
    sh.info = Shader::Info(base.info.hw_stage, base.info.sw_stage, params);
    Shader::Pools pools;
    auto rt = sh.runtime;
    auto ir = Shader::TranslateProgram(words, pools, sh.info, rt, sh.profile);
    Shader::Backend::Bindings bindings{};
    sh.spirv = Shader::Backend::SPIRV::EmitSPIRV(sh.profile, rt, ir, bindings);
    sh.info.RefreshFlatBuf();
    check(!tables.failed && sh.info.flattened_ud_buf == flat, "translation read outside SPSM bindings");
    sh.spec = Shader::StageSpecialization(sh.info, sh.runtime, sh.profile, {});
    gcn_shader_get_info(&sh, &t.info);
    checkSupported(t.info);
}

struct Output {
    const char *source;
    const void *blob;
    size_t size;
    bool single;
    bool changedView;
    char error[512];
};
}

// 0: another target format, 1: paired shader fits, 2: new offline candidate.
extern "C" int g3SpartanFragment(const void *blob, size_t size, uint64_t owner, uint64_t program,
                                 const void *code, uint32_t length, const void *data, uint32_t bytes,
                                 uint32_t format, uint32_t secondFormat, Output *out) try {
    @autoreleasepool {
        check(bytes >= 64 && bytes <= 4096 && !(bytes%4) && length >= 8 && length <= 65536 &&
              !(length%4), "invalid fragment request");
        gcn_shader *raw = nullptr;
        check(gcn_shader_deserialize(blob,size,0,&raw,nullptr,0) == GCN_OK && raw, "invalid paired GCN");
        G3ShaderPtr holder(raw,gcn_shader_destroy);
        gcn_shader_info info{};
        gcn_shader_get_info(raw,&info);
        check(info.pgm_hash == owner && info.hw_stage == GCN_HW_PS && info.sw_stage == GCN_SW_FRAGMENT &&
              info.code_size == length, "paired fragment identity differs");
        auto &targets = raw->runtime.hw.fs.color_buffers;
        auto &cb = targets[0];
        if ((format == 80 || format == 81) && (cb.num_format == AmdGpu::NumberFormat::Srgb) != (format == 81))
            return 0;
        // The WAD template includes every declared export. The draw-time
        // register decoder leaves disabled color buffers entirely zeroed.
        const bool disableSecond = !secondFormat && targets[1] != Shader::PsColorBuffer{};
        if (disableSecond) targets[1] = {};
        if (info.flatbuf_size_dw != bytes/4) return 0;
        std::vector<u32> flat(bytes/4);
        std::memcpy(flat.data(),data,bytes);
        auto shape = raw->info;
        auto expected = specialization(*raw,flat,shape);
        out->changedView = !std::equal(expected.images.begin(), expected.images.end(),
            raw->spec.images.begin(), raw->spec.images.end(),
            [](const auto &a, const auto &b){ return a.type == b.type; });
        bool ms = std::any_of(expected.images.begin(),expected.images.end(),
                              [](const auto &i){ return i.type == AmdGpu::ImageType::Color2DMsaa; });
        if (!disableSecond && !ms && raw->spec == expected) return 1;
        Translation t{};
        t.shader.reset(new gcn_shader{});
        translate(t,*raw,flat,code,length,program);
        check(t.shader->spec == expected && gcn_shader_same_srt(raw, t.shader.get()),
              "compiled specialization differs from SPSM");
        static thread_local std::string text;
        text = metal(t);
        if (ms) {
            NSString *adapted = g3SingleSampleMSL([NSString stringWithUTF8String:text.c_str()]);
            check(adapted != nil, "unsupported single-sample read");
            text = adapted.UTF8String;
        }
        void *serialized = nullptr;
        check(gcn_shader_serialize(t.shader.get(),&serialized,&out->size) == GCN_OK && serialized,
              "cannot serialize new fragment");
        std::unique_ptr<void,decltype(&gcn_free)> release(serialized,gcn_free);
        static thread_local std::vector<uint8_t> saved;
        auto *p = static_cast<const uint8_t *>(serialized);
        saved.assign(p,p+out->size);
        out->source = text.c_str();
        out->blob = saved.data();
        out->single = ms;
        return 2;
    }
} catch (const std::exception &e) {
    std::snprintf(out->error,sizeof(out->error),"%s",e.what());
    return -1;
}
