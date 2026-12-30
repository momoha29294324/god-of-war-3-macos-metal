// SPDX-License-Identifier: GPL-2.0-or-later
// The resource walker, register decoder and specialization comparator are
// provided by PS4Recomp's GCN recompiler. A serial PM4 worker owns this cache.
#include "ComputeShader.h"
#include "PrebakeIndex.h"
#include "GcnAux.h"
#ifdef G3_COMPUTE_OFFLINE
#include <spirv_msl.hpp>
#endif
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
void need(bool ok,const char *why) { if (!ok) throw std::runtime_error(why); }
using Shader=std::unique_ptr<gcn_shader,decltype(&gcn_shader_destroy)>;
struct ComputeEntry {
    uint64_t id=0;
    std::vector<uint32_t> code;
    Shader shader{nullptr,gcn_shader_destroy};
    gcn_shader_info info{};
    std::vector<uint8_t> library;
    uint32_t token=0;
    unsigned slot=0;
    G3LiveResult result(bool translated) {
        // A release dispatch only loads the paired offline Metal library.
        return {token,nullptr,translated,library.empty()?nullptr:library.data(),
                library.size(),nullptr,id,slot};
    }
};

void supported(const gcn_shader_info &i) {
    need(i.hw_stage==GCN_HW_CS && i.sw_stage==GCN_SW_COMPUTE && !i.translation_failed &&
         !i.null_image_reads && !i.num_fmasks && !i.num_image_tables && !i.uses_guest_memory &&
         !i.has_fetch_shader && !i.fetch_shader_inlined && !i.num_vertex_attribs &&
         !i.num_samplers && i.num_buffers<=12 && i.num_images<=G3StageTextureLimit &&
         i.flatbuf_size_dw>=16 && i.flatbuf_size_dw<=1024 && !i.shared_memory_size &&
         !i.unpredicated_wave_regions && !i.per_subgroup_lane_ops && !i.per_lane_ends &&
         i.workgroup_size[0] && i.workgroup_size[1] && i.workgroup_size[2],
         "unsupported compute instruction, wave, LDS or resource class");
}

#ifdef G3_COMPUTE_OFFLINE
std::string sourceFor(const gcn_shader *shader,const gcn_shader_info &info) {
    using namespace spirv_cross;
    size_t count=0; const uint32_t *spv=gcn_shader_spirv(shader,&count);
    need(spv && count,"empty compute SPIR-V");
    CompilerMSL cross(spv,count);
    g3CheckGcnPush(cross);
    auto options=cross.get_msl_options();
    options.platform=CompilerMSL::Options::iOS;
    options.set_msl_version(4,0);
    cross.set_msl_options(options);
    constexpr auto stage=spv::ExecutionModelGLCompute;
    auto entries=cross.get_entry_points_and_stages();
    need(entries.size()==1 && entries[0].execution_model==stage,"wrong compute entry stage");
    cross.rename_entry_point(entries[0].name,"g3_live",stage);
    auto bind=[&](uint32_t set,uint32_t binding,uint32_t index) {
        MSLResourceBinding b{}; b.stage=stage; b.desc_set=set; b.binding=binding;
        b.msl_buffer=b.msl_texture=b.msl_sampler=index;
        cross.add_msl_resource_binding(b);
    };
    bind(kPushConstDescSet,kPushConstBinding,0);
    for (unsigned n=0;n<info.num_buffers;n++) {
        gcn_buffer_binding b{};
        need(gcn_shader_get_buffer(shader,n,&b) && b.buffer_slot==n &&
             (b.type==GCN_BUFFER_GUEST || (b.type==GCN_BUFFER_FLATBUF && !b.is_written)),
             "unsupported compute buffer");
        bind(0,b.spirv_binding,n+1);
    }
    for (unsigned n=0;n<info.num_images;n++) {
        gcn_image_binding b{};
        need(gcn_shader_get_image(shader,n,&b) && !b.is_atomic && b.num_bindings==1,
             "unsupported compute image");
        bind(0,b.spirv_binding,n);
    }
    std::string source=cross.compile();
    const std::string remove="[[clang::optnone]] ";
    for (size_t at;(at=source.find(remove))!=std::string::npos;) source.erase(at,remove.size());
    return source;
}
#endif

void resources(const ComputeEntry &entry,const gcn_compile_desc &d,G3ComputeStage &stage) {
    const auto &i=entry.info;
    stage={};
    need(gcn_shader_build_flatbuf(entry.shader.get(),d.user_data,d.read_guest,d.read_ctx,
                                  stage.flat,1024),"unmapped compute descriptor table");
    stage.flatWords=i.flatbuf_size_dw;
    std::copy_n(i.workgroup_size,3,stage.threads);
    unsigned at=0;
    for (unsigned n=0;n<i.num_buffers;n++) {
        gcn_buffer_binding b{};
        need(gcn_shader_get_buffer(entry.shader.get(),n,&b) && b.buffer_slot==n,
             "missing compute buffer binding");
        stage.bufferAt[stage.buffers++]=at;
        if (b.type==GCN_BUFFER_FLATBUF) stage.flatSlots|=1u<<n;
        else {
            need(b.type==GCN_BUFFER_GUEST,"unsupported compute buffer binding");
            if (!gcn_shader_fetch_buffer_sharp(entry.shader.get(),n,stage.flat,d.code_addr,
                                               stage.descriptors+at)) {
                std::fill_n(stage.descriptors+at,4,0);
            } else {
                gcn_buffer_desc desc{};
                gcn_decode_buffer(stage.descriptors+at,&desc);
                uint64_t bytes=uint64_t(desc.stride ? desc.stride : 1)*desc.num_records;
                need(desc.valid && !desc.swizzle_enable && !desc.add_tid_enable &&
                     bytes<=UINT32_MAX && desc.base_address<(1ull<<40),
                     "unsupported compute buffer descriptor");
                stage.bufferAddress[n]=desc.base_address;
                stage.bufferBytes[n]=uint32_t(bytes);
            }
        }
        if (b.is_written) stage.writtenBuffers|=1u<<n;
        at+=4;
    }
    for (unsigned n=0;n<i.num_images;n++) {
        gcn_image_binding b{};
        need(gcn_shader_get_image(entry.shader.get(),n,&b) && b.num_bindings==1 && !b.is_atomic,
             "missing compute image binding");
        stage.imageAt[stage.images++]=at;
        need(gcn_shader_fetch_image_sharp(entry.shader.get(),n,stage.flat,stage.descriptors+at),
             "unmapped compute image descriptor");
        if (b.is_storage) stage.writtenImages|=1u<<n;
        at+=8;
    }
}

bool restore(const G3PrebakeIndex &table,const gcn_compile_desc &d,ComputeEntry &entry) {
    auto it=std::lower_bound(table.routes.begin(),table.routes.end(),entry.id,
        [](const auto &route,uint64_t id) {return route.id<id;});
    auto hash=G3PrebakeIndex::digest(d.code,d.code_size);
    std::vector<uint8_t> blob;
    for (;it!=table.routes.end() && it->id==entry.id;++it) {
        const auto &o=table.objects[it->index];
        if (o.vertex!=G3PrebakeIndex::Compute || o.owner!=entry.id || o.codeBytes!=d.code_size || o.codeHash!=hash ||
            !table.payload(o.blobOffset,o.blobBytes,o.blobHash,blob) || !G3PrebakeIndex::unpack(blob)) continue;
        gcn_shader *raw=nullptr;
        if (gcn_shader_deserialize(blob.data(),blob.size(),d.code_addr,&raw,nullptr,0)!=GCN_OK || !raw) continue;
        Shader shader(raw,gcn_shader_destroy); gcn_shader_info info{};gcn_shader_get_info(raw,&info);
        if (info.pgm_hash!=entry.id || info.code_size!=d.code_size || info.hw_stage!=GCN_HW_CS ||
            info.sw_stage!=GCN_SW_COMPUTE ||
            !gcn_shader_is_compatible(raw,d.user_data,d.runtime,d.read_guest,d.read_ctx)) continue;
        supported(info);
        std::vector<uint8_t> library;
        if (!table.payload(o.libraryOffset,o.libraryBytes,o.libraryHash,library)) continue;
        entry.shader=std::move(shader); entry.info=info; entry.library=std::move(library);
        return true;
    }
    return false;
}
} // namespace

struct G3ComputeCache {
    std::vector<uint32_t> regs=std::vector<uint32_t>(0xd000), code;
    using Entries=std::list<ComputeEntry>;
    Entries entries;
    std::unordered_multimap<uint64_t,Entries::iterator> byProgram;
    std::unique_ptr<G3PrebakeIndex> offline;
    gcn_profile profile{};
    uint32_t serial=0;
    G3ComputeCache() {gcn_profile_default_metal(&profile);profile.supports_depth_clip_control=true;}
};

void g3VisitPrebakedLibraries(const G3ComputeCache *cache,void *context,
    void (*visit)(void *,const uint8_t *,uint64_t,uint32_t,unsigned,uint64_t)) {
    const auto &table=*cache->offline;
    for (const auto &o:table.objects)
        visit(context,o.libraryHash.data(),table.start+o.libraryOffset,o.libraryBytes,o.stage(),o.owner);
}

G3ComputeCache *g3ComputeCreate(void) try {return new G3ComputeCache;} catch (...) {return nullptr;}
void g3ComputeDestroy(G3ComputeCache *cache) {delete cache;}
bool g3ComputePrebake(G3ComputeCache *cache,int fd,uint64_t offset,uint64_t size, const uint8_t *expectedIndex) try {
    if (!cache || cache->offline || !cache->entries.empty()) return false;
    auto table=std::make_unique<G3PrebakeIndex>();
    if (!table->load(fd,offset,size,expectedIndex)) return false;
    cache->offline=std::move(table);return true;
} catch (...) {return false;}

bool g3ComputeResolve(G3ComputeCache *cache,uint64_t id,const uint32_t *shader,G3LiveRead read,
                      void *opaque,G3ComputeStage *stage,G3LiveResult *result,char *error,size_t cap) try {
    need(cache && id && shader && read && stage && result,"missing compute inputs");
    *result={};
    auto &regs=cache->regs;std::copy_n(shader,1024,regs.data()+0x2c00);
    gcn_compile_desc d{};gcn_runtime_info runtime{};
    need(gcn_stage_from_regs(regs.data(),regs.size(),GCN_HW_CS,&d.code_addr,d.user_data) &&
         gcn_runtime_info_from_regs(regs.data(),regs.size(),GCN_HW_CS,GCN_SW_COMPUTE,&cache->profile,&runtime),
         "invalid compute registers");
    d.hw_stage=GCN_HW_CS;d.sw_stage=GCN_SW_COMPUTE;d.runtime=&runtime;d.profile=&cache->profile;
    d.read_guest=read;d.read_ctx=opaque;d.hash=id;d.flags=GCN_COMPILE_ALLOW_NO_FOOTER;
    uint32_t head[2]{},footer[7]{};
    need(read(opaque,d.code_addr,head,sizeof head) && head[0]==0xbeeb03ff && head[1]<8192,
         "invalid compute program header");
    uint32_t span=(head[1]+1)*8u;
    need(read(opaque,d.code_addr+span,footer,sizeof footer) &&
         !std::memcmp(footer,"OrbShdr\7",8) && ((footer[2]>>2)&15)==4 &&
         ((uint64_t(footer[5])<<32)|footer[4])==id,"compute program identity mismatch");
    d.code_size=footer[2]>>8;
    need(d.code_size>=8 && d.code_size<=span && !(d.code_size%4),"invalid compute program length");
    auto &code=cache->code;code.resize(d.code_size/4);
    need(read(opaque,d.code_addr,code.data(),d.code_size) && !std::memcmp(code.data(),head,sizeof head),
         "compute program changed during replay");
    d.code=code.data();
    auto &entries=cache->entries;
    auto [first,end]=cache->byProgram.equal_range(id);
    for (;first!=end;++first) {
        auto it=first->second;
        if (it->code!=code || !gcn_shader_is_compatible(it->shader.get(),d.user_data,&runtime,read,opaque)) continue;
        resources(*it,d,*stage);entries.splice(entries.begin(),entries,it);*result=it->result(false);return true;
    }
    ComputeEntry entry{};entry.id=id;
    need(cache->offline && restore(*cache->offline,d,entry),
         "no compatible offline compute specialization");
    resources(entry,d,*stage);
    need(cache->serial<0x7fffffff,"compute shader token exhausted");
    entry.token=++cache->serial;
    entry.slot=entries.size()<G3LiveCacheLimit?unsigned(entries.size()):entries.back().slot;
    entry.code=code;entries.push_front(std::move(entry));
    try {cache->byProgram.emplace(id,entries.begin());} catch (...) {entries.pop_front();throw;}
    if (entries.size()>G3LiveCacheLimit) {
        auto last=std::prev(entries.end());auto [it,stop]=cache->byProgram.equal_range(last->id);
        while (it!=stop && it->second!=last) ++it;
        need(it!=stop,"inconsistent compute shader cache");cache->byProgram.erase(it);entries.erase(last);
    }
    *result=entries.front().result(false);return true;
} catch (const std::exception &e) {
    if (error && cap) std::snprintf(error,cap,"%s",e.what());return false;
} catch (...) {
    if (error && cap) std::snprintf(error,cap,"unknown compute shader error");return false;
}
