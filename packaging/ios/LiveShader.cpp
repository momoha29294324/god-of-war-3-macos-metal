// SPDX-License-Identifier: GPL-2.0-or-later
// Adapted from PS4Recomp / ps4-native-mac 40062a1, ps4_gnm_draw.mm
// (GetShader, BindResources) and ps4_gnm_shader_cache.h. Keep the original
// recompiler, SRT walker and specialization test. A serial GNM worker owns
// this cache. Only the two draw stages use this adapter.
#include "LiveShader.h"
#include "LiveRecord.h"
#include "PrebakeIndex.h"
#include "GcnAux.h"
#include <spirv_msl.hpp>
#include <algorithm>
#include <array>
#include <cstdio>
#include <cstring>
#include <list>
#include <memory>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

namespace {
void check(bool success, const char *message) {
    if (!success) throw std::runtime_error(message);
}
using G3ShaderPtr = std::unique_ptr<gcn_shader, decltype(&gcn_shader_destroy)>;
using Record = std::shared_ptr<const std::vector<uint8_t>>;
struct Translation {
    Record record;
    bool restoredFromDisk = false;
    bool singleSampleLibrary = false;
    uint64_t id;
    bool vertex;
    std::vector<uint32_t> code;
    G3ShaderPtr shader{nullptr, gcn_shader_destroy};
    gcn_shader_info info{};
    std::string source;
    std::vector<uint8_t> library;
    uint32_t token;
    unsigned slot;
    G3LiveResult result(bool translated) {
        return {token, source.empty() ? nullptr : source.c_str(), translated,
                library.empty() ? nullptr : library.data(), library.size(), this, id, slot,
                record ? record->data() : nullptr, record ? record->size() : 0, restoredFromDisk,
                singleSampleLibrary};
    }
};

void replace(std::string &s, const std::string &from, const std::string &to) {
    size_t at = 0;
    while ((at = s.find(from, at)) != std::string::npos) {
        s.replace(at, from.size(), to);
        at += to.size();
    }
}

void checkSupported(const gcn_shader_info &info) {
    check(!info.translation_failed && !info.null_image_reads && info.num_buffers <= 12 &&
          info.num_images <= G3StageTextureLimit && info.num_samplers <= G3StageTextureLimit &&
          info.num_vertex_attribs <= 12 &&
          !info.num_fmasks && !info.num_image_tables && !info.uses_guest_memory &&
          !info.fetch_shader_inlined && info.flatbuf_size_dw >= 16 && info.flatbuf_size_dw <= 1024,
          "unsupported GCN translation or resource class");
}

std::string metal(const Translation &entry) {
    using namespace spirv_cross;
    auto *sh = entry.shader.get();
    const auto &info = entry.info;
    size_t count = 0;
    auto *words = gcn_shader_spirv(sh, &count);
    check(words && count, "empty SPIR-V");
    CompilerMSL cross(words, count);
    g3CheckGcnPush(cross);
    auto options = cross.get_msl_options();
    options.platform = CompilerMSL::Options::iOS;
    options.set_msl_version(4, 0);
    cross.set_msl_options(options);
    const auto stage = entry.vertex ? spv::ExecutionModelVertex : spv::ExecutionModelFragment;
    auto points = cross.get_entry_points_and_stages();
    check(points.size() == 1 && points[0].execution_model == stage, "wrong SPIR-V stage");
    cross.rename_entry_point(points[0].name, "g3_live", stage);
    // Bind explicitly. An optimized-out descriptor must not renumber the
    // following ones. Push constants and the size table use slots 0 and 25.
    auto bind = [&](uint32_t set, uint32_t binding, uint32_t index) {
        MSLResourceBinding b{};
        b.stage = stage;
        b.desc_set = set;
        b.binding = binding;
        b.msl_buffer = b.msl_texture = b.msl_sampler = index;
        cross.add_msl_resource_binding(b);
    };
    bind(kPushConstDescSet, kPushConstBinding, 0);
    for (unsigned i = 0; i < info.num_buffers; ++i) {
        gcn_buffer_binding b{};
        check(gcn_shader_get_buffer(sh, i, &b), "missing live buffer");
        if ((b.type != GCN_BUFFER_GUEST && b.type != GCN_BUFFER_FLATBUF &&
             b.type != GCN_BUFFER_CLIP_PLANES) || b.is_written || b.buffer_slot != i) {
            throw std::runtime_error("unsupported live buffer " + std::to_string(i) +
                " type=" + std::to_string(b.type) + " slot=" + std::to_string(b.buffer_slot) +
                " written=" + std::to_string(b.is_written));
        }
        bind(0, b.spirv_binding, i + 1);
    }
    for (unsigned i = 0; i < info.num_images; ++i) {
        gcn_image_binding b{};
        check(gcn_shader_get_image(sh, i, &b) && !b.is_storage && !b.is_atomic &&
              b.num_bindings == 1, "unsupported live image access");
        bind(0, b.spirv_binding, i);
    }
    for (unsigned i = 0; i < info.num_samplers; ++i) {
        gcn_sampler_binding b{};
        check(gcn_shader_get_sampler(sh, i, &b), "unknown sampler");
        bind(0, b.spirv_binding, i);
    }
    std::string source = cross.compile();
    replace(source, "[[clang::optnone]] ", "");
    if (entry.vertex) {
        // Same GNM viewport transform as supplement.compile_one.
        const std::string begin = "g3_live(";
        auto at = source.find(begin);
        check(at != std::string::npos && source.find(begin, at + 1) == std::string::npos &&
              source.find("out.gl_Position") != std::string::npos &&
              source.find("return out;") != std::string::npos, "unsupported vertex entry");
        at += begin.size();
        auto first = source.find_first_not_of(" \n\t", at);
        check(first != std::string::npos, "incomplete vertex entry");
        source.insert(at, std::string("constant float4& g3_view [[buffer(28)]]") +
                          (source[first] == ')' ? "" : ", "));
        replace(source, "return out;", "out.gl_Position.xy *= g3_view.xy; "
                "out.gl_Position.z = dot(out.gl_Position.zw, g3_view.zw); return out;");
    }
    return source;
}

using Scratch = std::array<uint32_t, 1024>;
void resolveResources(const Translation &entry, const gcn_compile_desc &d, G3Stage &stage, Scratch &flat) {
    auto *sh = entry.shader.get();
    const auto &info = entry.info;
    stage = {};
    stage.mapped = true;
    stage.vertexSGPR = stage.instanceSGPR = -1;
    stage.flat = flat.data();
    stage.flatWords = info.flatbuf_size_dw;
    unsigned at = 0;
    for (unsigned i = 0; i < info.num_buffers; ++i) {
        stage.bufferAt[stage.buffers++] = at;
        gcn_buffer_binding b{};
        check(gcn_shader_get_buffer(sh, i, &b), "unknown live buffer");
        if (b.type == GCN_BUFFER_CLIP_PLANES) {
            stage.planeSlots |= 1u << i;
            at += 4;
            continue;
        }
        if (b.type == GCN_BUFFER_FLATBUF) {
            stage.flatSlots |= 1u << i;
            at += 4;
            continue;
        }
        // The upstream API writes the null descriptor on an unbound buffer.
        if (!gcn_shader_fetch_buffer_sharp(sh, i, flat.data(), d.code_addr, stage.descriptors + at))
            std::fill_n(stage.descriptors + at, 4, 0);
        at += 4;
    }
    for (unsigned i = 0; i < info.num_images; ++i) {
        stage.imageAt[stage.images++] = at;
        check(gcn_shader_fetch_image_sharp(sh, i, flat.data(), stage.descriptors + at), "invalid live texture");
        at += 8;
    }
    for (unsigned i = 0; i < info.num_samplers; ++i) {
        stage.samplerAt[stage.samplers++] = at;
        gcn_sampler_binding b{};
        check(gcn_shader_get_sampler(sh, i, &b), "missing sampler state");
        auto *sampler = stage.descriptors + at;
        // PS4Recomp BindResources supplies a zero S# when the instruction
        // selects the sampler at runtime. Never reuse a previous descriptor.
        if (!gcn_shader_fetch_sampler_sharp(sh, i, flat.data(), sampler))
            std::fill_n(sampler, 4, 0);
        if (!b.is_depth) sampler[0] &= ~0x7000u; // separate compare and regular cache keys
        at += 4;
    }
    if (info.has_fetch_shader) {
        check(info.vertex_offset_sgpr >= -1 && info.vertex_offset_sgpr < 16 &&
              info.instance_offset_sgpr >= -1 && info.instance_offset_sgpr < 16, "unknown fetch offset");
        stage.vertexSGPR = info.vertex_offset_sgpr;
        stage.instanceSGPR = info.instance_offset_sgpr;
    }
    for (unsigned i = 0; i < info.num_vertex_attribs; ++i) {
        gcn_vertex_attrib a{};
        check(gcn_shader_get_vertex_attrib(sh, i, &a) && a.location == i && !a.step_rate &&
              !a.inst_offset && !a.divisor, "unsupported stepped or offset vertex attribute");
        uint32_t *v = stage.attributes[i];
        check(gcn_shader_fetch_vertex_attrib_sharp(sh, i, d.user_data, d.read_guest, d.read_ctx, v),
              "unmapped live vertex attribute");
        check(!a.data_format || (a.data_format == ((v[3] >> 15) & 15) &&
              a.num_format == ((v[3] >> 12) & 7)), "typed vertex fetch override");
        ++stage.attributeCount;
    }
}
} // namespace

struct G3LiveCache {
    std::vector<uint32_t> regs = std::vector<uint32_t>(0x10000);
    using Entries = std::list<Translation>;
    Entries entries;
    std::unordered_multimap<uint64_t, Entries::iterator> byProgram;
    std::vector<uint32_t> program;
    Scratch scratch[2]{};
    std::unique_ptr<G3PrebakeIndex> offline;
    bool recordCaching = false;
    bool singleSample = false;
    struct Saved { Record bytes; G3LiveRecordView view; };
    std::unordered_map<uint64_t,std::vector<Saved>> saved;
    size_t savedCount=0;
    size_t savedBytes = 0;
    size_t encodedBytes=0;
    uint32_t serial = 0;
    gcn_profile profile{};
    G3LiveCache() {
        gcn_profile_default_metal(&profile);
        // Geometry.inc already applies the GNM -w..w to Metal 0..w
        // transform in the viewport variant. Do it exactly once.
        profile.supports_depth_clip_control = true;
    }
};

G3LiveCache *g3LiveCreate() try { return new G3LiveCache; } catch (...) { return nullptr; }
void g3LiveDestroy(G3LiveCache *cache) { delete cache; }

void g3LiveSingleSample(G3LiveCache *cache,bool enabled) {
    if (cache) cache->singleSample=enabled;
}

void g3LiveRecordCaching(G3LiveCache *cache,bool enabled) {
    if (cache) cache->recordCaching=enabled;
}

bool g3LiveAddRecord(G3LiveCache *cache,const void *data,size_t size) try {
    G3LiveRecordView view;
    if (!cache || !g3ParseLiveRecord(data,size,&view)) return false;
    auto prior=cache->saved.find(view.program);
    if (prior!=cache->saved.end()) for (const auto &r : prior->second) {
        if (r.bytes->size()==size && !memcmp(r.bytes->data(),data,size)) return true;
    }
    if (cache->savedCount>=G3LiveCacheLimit || size>G3LiveRecordMemoryLimit-cache->savedBytes) return false;
    const auto *p=static_cast<const uint8_t *>(data);
    auto bytes=std::make_shared<std::vector<uint8_t>>(p,p+size);
    if (!g3ParseLiveRecord(bytes->data(),size,&view)) return false;
    cache->saved[view.program].push_back({bytes,view});
    ++cache->savedCount;
    cache->savedBytes+=size;
    return true;
} catch (...) { return false; }

static Record encodeRecord(const Translation &entry) try {
    if (entry.source.empty() || entry.source.size()>G3LiveRecordPartLimit) return {};
    void *raw=nullptr; size_t n=0;
    auto status=gcn_shader_serialize(entry.shader.get(),&raw,&n);
    std::unique_ptr<void,decltype(&gcn_free)> blob(raw,gcn_free);
    if (status!=GCN_OK || !raw || n<4 || n>G3LiveRecordPartLimit || memcmp(raw,"GCNS",4)) return {};
    const size_t s=entry.source.size();
    const size_t bytes=G3LiveRecordHeader+n+s+G3LiveRecordDigest;
    if (bytes>G3LiveRecordFileLimit) return {};
    auto out=std::make_shared<std::vector<uint8_t>>(bytes);
    uint8_t *p=out->data();
    auto le32=[&](size_t off,uint32_t v) {
        for (unsigned i=0;i<4;i++) p[off+i]=uint8_t(v>>(8*i));
    };
    memcpy(p,"G3LREC01",8); le32(8,uint32_t(entry.id)); le32(12,uint32_t(entry.id>>32));
    const uint32_t codeBytes=uint32_t(entry.code.size()*sizeof(uint32_t));
    le32(16,entry.vertex); le32(20,codeBytes); le32(24,uint32_t(n)); le32(28,uint32_t(s));
    CC_SHA256(entry.code.data(),codeBytes,p+32);
    memcpy(p+G3LiveRecordHeader,raw,n); memcpy(p+G3LiveRecordHeader+n,entry.source.data(),s);
    CC_SHA256(p,(CC_LONG)(out->size()-G3LiveRecordDigest),p+out->size()-G3LiveRecordDigest);
    return out;
} catch (...) { return {}; }

static void prepareRecord(const G3LiveCache *cache,Translation &entry) {
    if (!cache->recordCaching || cache->encodedBytes>=G3LiveRecordMemoryLimit) return;
    Record r=encodeRecord(entry);
    if (r && r->size()<=G3LiveRecordMemoryLimit-cache->encodedBytes) entry.record=std::move(r);
}

bool g3LivePrebake(G3LiveCache *cache, int fd, uint64_t fileOffset, uint64_t size, const uint8_t *expectedIndex) try {
    if (!cache || cache->offline || !cache->entries.empty()) return false;
    auto table = std::make_unique<G3PrebakeIndex>();
    if (!table->load(fd, fileOffset, size, expectedIndex)) return false;
    cache->offline = std::move(table);
    return true;
} catch (...) { return false; }

// If this OS refuses the paired Metal library, use the same restored GCN
// specialization to build the normal MSL 4 source. No placeholder draw.
const char *g3LiveFallbackSource(G3LiveResult result) try {
    if (result.source || !result.entry) return result.source;
    auto &entry = *static_cast<Translation *>(result.entry);
    entry.source = metal(entry);
    entry.library.clear();
    return entry.source.c_str();
} catch (...) { return nullptr; }

// The paired library has fixed multisample arguments. Give its re-emitted
// fragment the same source-based identity as other validated live programs.
// Only the just-resolved specialization may be replaced on this serial worker.
bool g3LiveReemitForSingleSample(G3LiveCache *cache,G3LiveResult *live) {
    if (!cache || !live || cache->entries.empty()) return false;
    auto &entry=cache->entries.front();
    if (live->entry!=&entry || live->token!=entry.token || entry.library.empty() ||
        !g3LiveFallbackSource(*live)) return false;
    if (!entry.vertex) {
        prepareRecord(cache,entry);
        if (entry.record) cache->encodedBytes+=entry.record->size();
    }
    *live=entry.result(false);
    return true;
}

// PS4Recomp ps4_gnm_shader_cache.mm Lookup. A route narrows the search,
// it never proves compatibility. ID aliases share a verified code family.
// Both stages use the same resource resolver as a current-session compile.
static bool restore(const G3PrebakeIndex &table, const gcn_compile_desc &d, Translation &entry,
                    bool singleSample) {
    auto it = std::lower_bound(table.routes.begin(), table.routes.end(), entry.id,
        [](const auto &route, uint64_t id) { return route.id < id; });
    if (it == table.routes.end() || it->id != entry.id) return false;
    auto hash = G3PrebakeIndex::digest(d.code, d.code_size);
    std::vector<uint8_t> blob;
    for (; it != table.routes.end() && it->id == entry.id; ++it) {
        const auto &o = table.objects[it->index];
        if (!o.acceptsDraw(entry.vertex,singleSample) || o.codeBytes != d.code_size || o.codeHash != hash ||
            !table.payload(o.blobOffset, o.blobBytes, o.blobHash, blob) ||
            !G3PrebakeIndex::unpack(blob)) continue;
        gcn_shader *raw = nullptr;
        if (gcn_shader_deserialize(blob.data(), blob.size(), d.code_addr, &raw, nullptr, 0) != GCN_OK || !raw)
            continue;
        G3ShaderPtr candidate(raw, gcn_shader_destroy);
        gcn_shader_info info{};
        gcn_shader_get_info(raw, &info);
        if (info.pgm_hash != o.owner || info.hw_stage != d.hw_stage || info.sw_stage != d.sw_stage ||
            info.code_size != d.code_size ||
            !gcn_shader_is_compatible(raw, d.user_data, d.runtime, d.read_guest, d.read_ctx)) continue;
        checkSupported(info);
        std::vector<uint8_t> library;
        if (!table.payload(o.libraryOffset, o.libraryBytes, o.libraryHash, library)) continue;
        entry.shader = std::move(candidate);
        entry.info = info;
        entry.library = std::move(library);
        entry.singleSampleLibrary = o.vertex == G3PrebakeIndex::SingleFragment;
        return true;
    }
    return false;
}

bool g3LiveResolve(G3LiveCache *cache, G3LiveMode mode, bool vertex, uint64_t id, const uint32_t *context,
                   const uint32_t *shader, G3LiveRead read, void *opaque, G3Stage *stage,
                   G3LiveResult *result, char *error, size_t capacity) try {
    check(cache && context && shader && stage && result && id && read, "missing shader inputs");
    *result = {};
    auto &regs = cache->regs;
    std::copy_n(context, 1024, regs.data() + 0xa000);
    std::copy_n(shader, 1024, regs.data() + 0x2c00);
    gcn_compile_desc d{};
    gcn_runtime_info rt{};
    const auto hw = vertex ? GCN_HW_VS : GCN_HW_PS;
    const auto sw = vertex ? GCN_SW_VERTEX : GCN_SW_FRAGMENT;
    check(gcn_stage_from_regs(regs.data(), regs.size(), hw, &d.code_addr, d.user_data) &&
          gcn_runtime_info_from_regs(regs.data(), regs.size(), hw, sw, &cache->profile, &rt),
          "invalid live shader registers");
    // GCN decodes CB1 from CB_TARGET_MASK alone. A previous pass can leave
    // it bound even when this shader has no second output. Match the empty
    // offline CB1 before any cache lookup or first-use translation.
    if (!vertex && !(g3ColorWriteMask(context) & 0xf0u) &&
        !rt.fs.color_buffers[1].export_format && !rt.fs.dual_source_blending)
        rt.fs.color_buffers[1] = {};
    // Keep the guest export swizzle. This renderer already swaps the
    // sampled view and VideoOut (g3BGR), unlike PS4Recomp's format mapping.
    d.hw_stage = hw;
    d.sw_stage = sw;
    d.read_guest = read;
    d.read_ctx = opaque;
    d.profile = &cache->profile;
    d.runtime = &rt;
    uint32_t head[2]{}, footer[7]{};
    check(read(opaque, d.code_addr, head, sizeof(head)) && head[0] == 0xbeeb03ff && head[1] < 8192,
          "invalid live code header");
    auto span = (head[1]+1)*8u;
    check(read(opaque, d.code_addr + span, footer, sizeof(footer)) &&
          std::memcmp(footer, "OrbShdr\7", 8) == 0 && ((footer[2] >> 2) & 15) == (vertex ? 1u : 0u) &&
          (uint64_t(footer[5]) << 32 | footer[4]) == id, "stage or program does not match draw");
    d.code_size = footer[2] >> 8;
    check(d.code_size >= 8 && d.code_size <= span && !(d.code_size % 4), "bad live program length");
    auto &code = cache->program;
    code.resize(d.code_size / 4);
    check(read(opaque, d.code_addr, code.data(), d.code_size) &&
          !std::memcmp(code.data(), head, sizeof(head)), "program changed during replay");
    d.code = code.data();
    d.hash = id;
    d.flags = GCN_COMPILE_ALLOW_NO_FOOTER;
    // Like GOW3rehooked's Prepared state, share descriptor work only inside
    // this resolution. Vertex and fragment retain independent scratch.
    auto &flat = cache->scratch[vertex];
    auto buildFlat = [&](const gcn_shader *sh) {
        return gcn_shader_build_flatbuf(sh, d.user_data, read, opaque, flat.data(), flat.size());
    };
    auto bind = [&](const Translation &entry, bool prepared = false) {
        if (!prepared) check(buildFlat(entry.shader.get()), "unmapped descriptor table");
        resolveResources(entry, d, *stage, flat);
        stage->clipPlanes = context + 0x16f;
        stage->clipDisabled = vertex && rt.vs.clip_disable;
        // MakePushData in ps4_gnm_draw.mm. Bit patterns are IEEE floats.
        const uint32_t vte = context[0x206];
        stage->viewport[0] = (vte & 2) ? context[0x110] : 0;
        stage->viewport[1] = (vte & 8) ? context[0x112] : 0;
        stage->viewport[2] = (vte & 1) ? context[0x10f] : 0x3f800000;
        stage->viewport[3] = (vte & 4) ? context[0x111] : 0x3f800000;
    };
    auto &entries = cache->entries;
    // The guest ID narrows the search only. Revalidate the exact code,
    // runtime info, fetch shader and resource specialization on every hit.
    const gcn_shader *prepared = nullptr;
    auto [first, end] = cache->byProgram.equal_range(id);
    for (; first != end; ++first) {
        auto it = first->second;
        if (it->vertex != vertex || it->code != code) continue;
        const gcn_shader *sh = it->shader.get();
        if (!prepared || !gcn_shader_same_srt(prepared, sh)) {
            // A failed walk may overwrite part of flat. Discard it even
            // when the next candidate matches the previous SRT.
            prepared = nullptr;
            if (!buildFlat(sh)) continue;
            prepared = sh;
        }
        if (gcn_shader_find_compatible_flat(&sh, 1, d.user_data, flat.data(), it->info.flatbuf_size_dw,
                                            &rt, read, opaque) != 0) continue;
        bind(*it, true);
        entries.splice(entries.begin(), entries, it);
        *result = it->result(false);
        return true;
    }
    if (mode == G3LiveLookupOnly) return false;
    Translation entry{};
    entry.vertex = vertex;
    entry.id = id;
    const bool baked = cache->offline && restore(*cache->offline, d, entry, cache->singleSample);
    auto saved=cache->saved.find(id);
    if (!baked && cache->recordCaching && saved!=cache->saved.end()) {
        const auto hash=G3PrebakeIndex::digest(d.code,uint32_t(d.code_size));
        for (const auto &r : saved->second) {
            const auto &v=r.view;
            if (v.program!=id || v.vertex!=vertex || v.codeBytes!=d.code_size ||
                memcmp(v.codeSHA,hash.data(),hash.size())) continue;
            // A disk record is only a candidate: on any incompatibility try
            // the next, then the original recompiler. No stale bindings.
            try {
                gcn_shader *raw=nullptr;
                auto status=gcn_shader_deserialize(v.blob,v.blobBytes,d.code_addr,&raw,nullptr,0);
                G3ShaderPtr candidate(raw,gcn_shader_destroy);
                if (status!=GCN_OK || !raw) continue;
                gcn_shader_info info{}; gcn_shader_get_info(raw,&info);
                if (info.pgm_hash!=id || info.code_size!=d.code_size ||
                    info.hw_stage!=d.hw_stage || info.sw_stage!=d.sw_stage ||
                    !gcn_shader_is_compatible(raw,d.user_data,&rt,read,opaque)) continue;
                checkSupported(info);
                Translation trial{}; trial.vertex=vertex; trial.id=id; trial.info=info;
                trial.shader=std::move(candidate); trial.source.assign(v.source,v.sourceBytes);
                bind(trial);
                trial.record=r.bytes; trial.restoredFromDisk=true;
                entry=std::move(trial);
                break;
            } catch (const std::exception &) { continue; }
        }
    }
    if (!baked && !entry.restoredFromDisk) {
        char log[1024]{};
        gcn_shader *raw = nullptr;
        auto status = gcn_compile(&d, &raw, log, sizeof(log));
        entry.shader.reset(raw);
        check(status == GCN_OK && raw, log[0] ? log : "GCN translation failed");
        auto &info = entry.info;
        gcn_shader_get_info(raw, &info);
        checkSupported(info);
        entry.source = metal(entry);
    }
    if (!entry.restoredFromDisk) bind(entry);
    // Never recycle a token while a pipeline from this screen can still exist.
    check(cache->serial < 0x7fffffff, "live shader token exhausted");
    entry.token = ++cache->serial;
    // Keep Metal ownership and the translated resource plan on one LRU.
    // Slot reuse never implies token reuse or a compatible pipeline.
    entry.slot = entries.size() < G3LiveCacheLimit ? unsigned(entries.size()) : entries.back().slot;
    entry.code = std::move(code);
    if (!baked && !entry.restoredFromDisk) prepareRecord(cache,entry);
    entries.push_front(std::move(entry));
    try {
        cache->byProgram.emplace(id, entries.begin());
    } catch (...) {
        entries.pop_front();
        throw;
    }
    if (entries.front().record && !entries.front().restoredFromDisk)
        cache->encodedBytes+=entries.front().record->size();
    if (entries.size() > G3LiveCacheLimit) {
        auto last = std::prev(entries.end());
        auto [pos, stop] = cache->byProgram.equal_range(last->id);
        while (pos != stop && pos->second != last) ++pos;
        check(pos != stop, "inconsistent shader LRU");
        cache->byProgram.erase(pos);
        if (last->record && !last->restoredFromDisk) cache->encodedBytes-=last->record->size();
        entries.erase(last);
    }
    *result = entries.front().result(!baked && !entries.front().restoredFromDisk);
    return true;
} catch (const std::exception &e) {
    if (error && capacity) std::snprintf(error, capacity, "%s", e.what());
    return false;
} catch (...) {
    if (error && capacity) std::snprintf(error, capacity, "unknown live shader error");
    return false;
}
