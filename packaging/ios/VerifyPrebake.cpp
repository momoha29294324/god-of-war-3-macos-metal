// SPDX-License-Identifier: GPL-2.0-or-later
// Host-only verification of the serialized PS4Recomp GCN specializations.
// Resource limits match LiveShader.cpp and ComputeShader.cpp; no guest code
// or Metal function is executed by this program.
#include "PrebakeIndex.h"
#include "LiveShader.h"
#include <gcn_recompiler.h>
#include <spirv_cross.hpp>
#include <fcntl.h>
#include <sys/stat.h>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

static std::string hex(const G3PrebakeIndex::Hash &h) {
    static const char *d="0123456789abcdef";
    std::string r; r.reserve(64);
    for (uint8_t c:h) { r+=d[c>>4]; r+=d[c&15]; }
    return r;
}

// An MSAA texel read can leave an unused sampler in the guest layout.
// Use the same set/binding -> Metal slot map as LiveShader.cpp. Textures
// and samplers have independent slot numbers, including for mixed accesses.
static uint32_t inactiveSamplers(const uint32_t *words, size_t count,
                                 std::map<uint32_t, unsigned> slots) {
    spirv_cross::Compiler cross(words, count);
    auto points = cross.get_entry_points_and_stages();
    if (points.size() != 1 || points.front().execution_model != spv::ExecutionModelFragment)
        throw std::runtime_error("expected one fragment entry");
    auto active = cross.get_active_interface_variables();
    auto resources = cross.get_shader_resources();
    if (!resources.sampled_images.empty())
        throw std::runtime_error("unexpected combined sampler");
    uint32_t inactive = 0;
    for (const auto &s : resources.separate_samplers) {
        if (!cross.has_decoration(s.id, spv::DecorationDescriptorSet) ||
            cross.get_decoration(s.id, spv::DecorationDescriptorSet) != 0 ||
            !cross.has_decoration(s.id, spv::DecorationBinding) ||
            !cross.get_type(s.type_id).array.empty())
            throw std::runtime_error("unsupported sampler declaration");
        auto it = slots.find(cross.get_decoration(s.id, spv::DecorationBinding));
        if (it == slots.end()) throw std::runtime_error("unknown or duplicate sampler binding");
        if (!active.count(s.id)) inactive |= 1u << it->second;
        slots.erase(it);
    }
    if (!slots.empty()) throw std::runtime_error("missing SPIR-V sampler declaration");
    return inactive;
}

int main(int argc,char **argv) {
    if (argc!=4) return 2;
    char *end=nullptr;
    uint64_t offset=std::strtoull(argv[2],&end,10);
    if (!end || *end || argv[2][0]=='-') return 2;
    uint64_t length=std::strtoull(argv[3],&end,10);
    if (!end || *end || argv[3][0]=='-' || !length) return 2;
    int fd=open(argv[1],O_RDONLY);
    struct stat st{};
    if (fd<0 || fstat(fd,&st) || st.st_size<=0 || offset>uint64_t(st.st_size) ||
        length>uint64_t(st.st_size)-offset) return 3;
    G3PrebakeIndex index;
    if (!index.load(fd,offset,length)) return 4;
    close(fd);
    std::fprintf(stderr,"GCN cache id %s; objects %zu routes %zu\n",gcn_shader_cache_id(),index.objects.size(),index.routes.size());
    std::map<uint64_t,std::pair<uint32_t,G3PrebakeIndex::Hash>> libraries;
    size_t failures=0, restored=0;
    for (size_t j=0;j<index.objects.size();j++) {
        const auto &o=index.objects[j];
        std::string problem;
        auto fail=[&](const char *s) { if (!problem.empty()) problem+=','; problem+=s; };
        std::vector<uint8_t> blob, lib;
        std::string blobhex="-";
        if (!index.payload(o.blobOffset,o.blobBytes,o.blobHash,blob) || !G3PrebakeIndex::unpack(blob)) {
            fail("gcn-payload");
        } else blobhex=hex(G3PrebakeIndex::digest(blob.data(),blob.size()));
        auto at=libraries.find(o.libraryOffset);
        if (at==libraries.end()) {
            if (!index.payload(o.libraryOffset,o.libraryBytes,o.libraryHash,lib)) fail("library-payload");
            libraries.emplace(o.libraryOffset,std::make_pair(o.libraryBytes,o.libraryHash));
        } else if (at->second.first!=o.libraryBytes || at->second.second!=o.libraryHash) fail("library-alias");
        gcn_shader *raw=nullptr;
        char error[512]{};
        if (problem.empty() && (gcn_shader_deserialize(blob.data(),blob.size(),0,&raw,error,sizeof(error))!=GCN_OK || !raw))
            fail("deserialize");
        std::unique_ptr<gcn_shader,decltype(&gcn_shader_destroy)> shader(raw,gcn_shader_destroy);
        gcn_shader_info info{};
        uint32_t inactive = 0;
        std::string views="-",bufs="-";
        if (shader) {
            ++restored;
            gcn_shader_get_info(shader.get(),&info);
            bool vertex=o.vertex==G3PrebakeIndex::Vertex, compute=o.vertex==G3PrebakeIndex::Compute;
            if (info.pgm_hash!=o.owner || info.code_size!=o.codeBytes ||
                info.hw_stage!=(compute?GCN_HW_CS:vertex?GCN_HW_VS:GCN_HW_PS) ||
                info.sw_stage!=(compute?GCN_SW_COMPUTE:vertex?GCN_SW_VERTEX:GCN_SW_FRAGMENT)) fail("identity");
            if (info.translation_failed || info.null_image_reads || info.num_buffers>12 ||
                info.num_images>G3StageTextureLimit || info.num_samplers>G3StageTextureLimit ||
                info.num_vertex_attribs>12 || info.num_fmasks || info.num_image_tables ||
                info.uses_guest_memory || info.fetch_shader_inlined ||
                info.flatbuf_size_dw<16 || info.flatbuf_size_dw>1024) fail("unsupported-info");
            if (compute && (info.has_fetch_shader || info.num_vertex_attribs || info.num_samplers ||
                info.shared_memory_size || info.unpredicated_wave_regions || info.per_subgroup_lane_ops ||
                info.per_lane_ends || !info.workgroup_size[0] || !info.workgroup_size[1] ||
                !info.workgroup_size[2])) fail("unsupported-compute");
            size_t spirvWords=0;
            const auto *spirv=gcn_shader_spirv(shader.get(),&spirvWords);
            if (!spirv || spirvWords<5 || spirv[0]!=0x07230203) fail("spirv");
            bufs.clear();
            for (unsigned i=0;i<info.num_buffers;i++) {
                gcn_buffer_binding b{};
                if (!gcn_shader_get_buffer(shader.get(),i,&b)) { fail("buffer-get"); break; }
                if (b.buffer_slot!=i || (compute ?
                    (b.type!=GCN_BUFFER_GUEST && !(b.type==GCN_BUFFER_FLATBUF && !b.is_written)) :
                    ((b.type!=GCN_BUFFER_GUEST && b.type!=GCN_BUFFER_FLATBUF && b.type!=GCN_BUFFER_CLIP_PLANES) || b.is_written))) fail("buffer");
                if (i) bufs+=',';
                bufs+=std::to_string(b.type)+":"+std::to_string(b.used_types)+":"+std::to_string(b.is_written);
            }
            if (bufs.empty()) bufs="-";
            views.clear();
            for (unsigned i=0;i<info.num_images;i++) {
                gcn_image_binding b{};
                if (!gcn_shader_get_image(shader.get(),i,&b)) { fail("image-get"); break; }
                if ((!compute && b.is_storage) || b.is_atomic || b.num_bindings!=1) fail("image");
                if (i) views+=',';
                views+=std::to_string(b.view_type)+":"+std::to_string(b.is_depth)+":"+std::to_string(b.is_array)+":"+std::to_string(b.is_storage);
            }
            if (views.empty()) views="-";
            std::map<uint32_t, unsigned> slots;
            for (unsigned i=0;i<info.num_samplers;i++) {
                gcn_sampler_binding b{};
                if (!gcn_shader_get_sampler(shader.get(),i,&b) || !slots.emplace(b.spirv_binding,i).second)
                    fail("sampler");
            }
            if (problem.empty() && o.vertex == G3PrebakeIndex::SingleFragment && !slots.empty()) {
                try {
                    inactive = inactiveSamplers(spirv, spirvWords, std::move(slots));
                } catch (const std::exception &e) {
                    fail("sampler-reflection");
                    std::snprintf(error, sizeof(error), "%s", e.what());
                }
            }
            for (unsigned i=0;i<info.num_vertex_attribs;i++) {
                gcn_vertex_attrib a{};
                if (!gcn_shader_get_vertex_attrib(shader.get(),i,&a) || a.location!=i || a.step_rate || a.inst_offset || a.divisor)
                    fail("attribute");
            }
        }
        if (!problem.empty()) { ++failures; std::fprintf(stderr,"object %zu problem %s %s\n",j,problem.c_str(),error); }
        std::printf("%zu\t%016llx\t%u\t%u\t%u\t%016llx\t%u\t%u\t%u\t%u\t%u\t%u\t%s\t%s\t%s\t%s\t%s\t%u\t%u\t%u\t%llu\t%u\t%s\t%u\n",
                    j,(unsigned long long)o.owner,o.vertex,info.hw_stage,info.sw_stage,
                    (unsigned long long)info.pgm_hash,info.code_size,info.num_buffers,info.num_images,
                    info.num_samplers,info.num_vertex_attribs,info.flatbuf_size_dw,bufs.c_str(),views.c_str(),
                    blobhex.c_str(),hex(o.libraryHash).c_str(),hex(o.codeHash).c_str(),
                    info.workgroup_size[0],info.workgroup_size[1],info.workgroup_size[2],
                    (unsigned long long)o.libraryOffset,o.libraryBytes,problem.empty()?"-":problem.c_str(),inactive);
        if ((j+1)%5000==0) std::fprintf(stderr,"checked %zu restored %zu failures %zu\n",j+1,restored,failures);
    }
    std::fprintf(stderr,"completed objects=%zu restored=%zu libraries=%zu failures=%zu\n",index.objects.size(),restored,libraries.size(),failures);
    return failures?1:0;
}
