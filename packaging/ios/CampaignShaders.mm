// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only. SpartanFragment for draws that keep the guest's own sample count,
// and an exact comparison of two serialized specializations: the same equality
// the runtime requires before it takes a program from the offline bank.
#include "SpartanFragment.mm"

namespace {
G3ShaderPtr restored(const void *blob, size_t size) {
    gcn_shader *raw = nullptr;
    check(gcn_shader_deserialize(blob,size,0,&raw,nullptr,0) == GCN_OK && raw, "invalid GCN specialization");
    return G3ShaderPtr(raw,gcn_shader_destroy);
}
}

// Target formats the WAD template cannot know. number: GNM number type of CB0.
extern "C" int g3CampaignFragment(const void *blob, size_t size, uint64_t owner, uint64_t program,
                                  const void *code, uint32_t length, const void *data, uint32_t bytes,
                                  const uint32_t *targets, uint32_t count, Output *out) try {
    @autoreleasepool {
        check(bytes >= 64 && bytes <= 4096 && !(bytes%4) && length >= 8 && length <= 65536 &&
              !(length%4) && count <= 2, "invalid fragment request");
        auto raw = restored(blob,size);
        gcn_shader_info info{};
        gcn_shader_get_info(raw.get(),&info);
        check(info.pgm_hash == owner && info.hw_stage == GCN_HW_PS && info.sw_stage == GCN_SW_FRAGMENT &&
              info.code_size == length, "fragment identity differs");
        check(info.flatbuf_size_dw == bytes/4, "different flattened table size");
        // One word per target: data format, number format, 0 when nothing is bound.
        auto &cb = raw->runtime.hw.fs.color_buffers;
        for (unsigned i = 0; i < 2; ++i) {
            if (i >= count || !targets[i]) { cb[i] = {}; continue; }
            cb[i].data_format = AmdGpu::DataFormat(targets[i] & 63);
            cb[i].num_format = AmdGpu::NumberFormat((targets[i] >> 8) & 15);
        }
        std::vector<u32> flat(bytes/4);
        std::memcpy(flat.data(),data,bytes);
        auto shape = raw->info;
        auto expected = specialization(*raw,flat,shape);
        Translation t{};
        t.shader.reset(new gcn_shader{});
        translate(t,*raw,flat,code,length,program);
        check(t.shader->spec == expected && gcn_shader_same_srt(raw.get(), t.shader.get()),
              "compiled specialization differs from the recorded bindings");
        static thread_local std::string text;
        text = metal(t);
        void *serialized = nullptr;
        check(gcn_shader_serialize(t.shader.get(),&serialized,&out->size) == GCN_OK && serialized,
              "cannot serialize fragment");
        std::unique_ptr<void,decltype(&gcn_free)> release(serialized,gcn_free);
        static thread_local std::vector<uint8_t> saved;
        auto *p = static_cast<const uint8_t *>(serialized);
        saved.assign(p,p+out->size);
        out->source = text.c_str();
        out->blob = saved.data();
        out->single = out->changedView = false;
        return 2;
    }
} catch (const std::exception &e) {
    std::snprintf(out->error,sizeof(out->error),"%s",e.what());
    return -1;
}

// 0 when the runtime would accept candidate b for the draw that compiled a. The
// upstream equality is not symmetric: the stored shader is its left side, and it
// skips resources the draw leaves unbound. Otherwise one bit per differing field.
extern "C" int g3CompareSpecialization(const void *a, size_t na, const void *b, size_t nb,
                                       char *why, size_t capacity) try {
    auto x = restored(a,na), y = restored(b,nb);
    const auto &p = x->spec, &q = y->spec;
    if (q == p && gcn_shader_same_srt(x.get(),y.get())) return 0;
    int bits = 0;
    std::string text;
    auto differ = [&](bool no, int bit, const char *name) { if (no) { bits |= bit; text += name; text += ' '; } };
    differ(!gcn_shader_same_srt(x.get(),y.get()),1,"srt");
    differ(p.runtime_info != q.runtime_info,2,"runtime");
    differ(p.vs_attribs != q.vs_attribs,4,"attributes");
    differ(p.fetch_shader_data != q.fetch_shader_data,8,"fetch");
    differ(p.buffers != q.buffers,16,"buffers");
    differ(p.images != q.images,32,"images");
    differ(p.samplers != q.samplers,64,"samplers");
    differ(p.bitset != q.bitset,128,"bound");
    if (bits & 2) {
        const auto &r = p.runtime_info, &s = q.runtime_info;
        differ(r.props != s.props,0,"props");
        if (x->info.sw_stage == Shader::SwStage::Fragment) {
            const auto &f = r.hw.fs, &g = s.hw.fs;
            differ(f.num_inputs != g.num_inputs || f.inputs != g.inputs,0,"ps-inputs");
            differ(f.color_buffers != g.color_buffers,0,"color-buffers");
            differ(f.num_samples != g.num_samples,0,"samples");
            differ(f.dual_source_blending != g.dual_source_blending,0,"dual-source");
            char line[160];
            for (unsigned i = 0; i < 2; ++i) {
                const auto &c = f.color_buffers[i], &d = g.color_buffers[i];
                if (c == d) continue;
                std::snprintf(line,sizeof(line),"cb%u(%u/%u/%u/%u vs %u/%u/%u/%u) ",i,
                    unsigned(c.data_format),unsigned(c.num_format),unsigned(c.num_conversion),unsigned(c.export_format),
                    unsigned(d.data_format),unsigned(d.num_format),unsigned(d.num_conversion),unsigned(d.export_format));
                text += line;
            }
        } else {
            differ(r.hw.vs.clip_disable != s.hw.vs.clip_disable,0,"clip");
            differ(r.hw.vs.user_clip_plane_mask != s.hw.vs.user_clip_plane_mask,0,"planes");
            differ(r.hw.vs.outputs != s.hw.vs.outputs || r.hw.vs.num_outputs != s.hw.vs.num_outputs,0,"outputs");
        }
    }
    std::snprintf(why,capacity,"%s",text.c_str());
    return bits ? bits : 256;
} catch (const std::exception &e) {
    std::snprintf(why,capacity,"%s",e.what());
    return -1;
}

// Report only: resources of one specialization.
extern "C" int g3DescribeSpecialization(const void *a, size_t na, char *out, size_t capacity) try {
    auto x = restored(a,na);
    std::string text;
    char line[200];
    for (size_t i = 0; i < x->spec.buffers.size(); ++i) {
        const auto &b = x->spec.buffers[i];
        const auto &d = x->info.buffers[i];
        std::snprintf(line,sizeof(line),"[b%zu type=%u bound=%d stride=%u formatted=%u fmt=%u/%u misalign=%u] ",i,unsigned(d.buffer_type),
            int(x->spec.bitset[i]),unsigned(b.stride),unsigned(b.is_formatted),unsigned(b.data_format),unsigned(b.num_format),unsigned(b.misalign));
        text += line;
    }
    std::snprintf(out,capacity,"%s",text.c_str());
    return 0;
} catch (const std::exception &e) { std::snprintf(out,capacity,"%s",e.what()); return -1; }
