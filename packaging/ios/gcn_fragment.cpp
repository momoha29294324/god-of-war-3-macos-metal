// SPDX-License-Identifier: GPL-2.0-or-later
// Mac-only adapter for PS4 Native's unmodified 3rdparty/gcn-recompiler.
// The replay windows are Liverpool SH and CONTEXT registers, exactly as in
// ps4_gnm_draw.mm. Only a read-only pixel stage is exported. No walker,
// register data, address or compiler goes into the game binary.
#include <gcn_recompiler.h>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <stdexcept>
#include <vector>

static void require(bool ok, const char *what) {
    if (!ok) throw std::runtime_error(what);
}

struct Table {
    uint64_t base;
    uint32_t words[128];
    bool locations = false, failed = false;
};

static bool readTable(void *ctx, uint64_t addr, void *dst, uint64_t size) {
    auto &t = *static_cast<Table *>(ctx);
    if (t.locations) {
        // Re-run the upstream SRT walker against a distinct virtual base for
        // each direct SGPR pair. Two pointers into today's table may point
        // at different tables on the next draw.
        const uint64_t slot=(addr >> 20)-1, offset=addr&0xfffff;
        if (slot>14 || (offset|size)%4 || offset+size>sizeof(t.words)) return false;
        for (size_t i=0; i<size/4; ++i)
            static_cast<uint32_t *>(dst)[i]=0x80000000u | (slot<<16) | (offset/4+i);
        return true;
    }
    uint64_t at = addr - t.base;
    if (!t.base || (at | size) % 4 || at >= sizeof(t.words) || size > sizeof(t.words)-at) {
        // CompileSnapshot::Read probes aligned 256-byte chunks, then
        // retries the exact requested range if the chunk is unmapped.
        if (size!=256 || (addr&255)) t.failed=true;
        return false;
    }
    std::memcpy(dst, t.words + at/4, size);
    return true;
}

int main(int argc, char **argv) try {
    require(argc==5, "usage: g3-fragment capture.regs code.bin hash output.spv");
    std::vector<uint32_t> regs(0x10000);
    std::ifstream capture(argv[1], std::ios::binary);
    Table table{};
    capture.read(reinterpret_cast<char *>(&regs[0xa000]), 4096);
    capture.read(reinterpret_cast<char *>(&regs[0x2c00]), 4096);
    capture.read(reinterpret_cast<char *>(table.words), sizeof(table.words));
    require(capture.good() && capture.peek()==EOF, "incomplete register file");
    std::ifstream file(argv[2], std::ios::binary | std::ios::ate);
    auto length=file.tellg();
    require(length>0 && length<=65536 && length%4==0, "bad program length");
    std::vector<uint32_t> code(length/4);
    file.seekg(0);
    file.read(reinterpret_cast<char *>(code.data()), length);
    require(file.good(),"short program");
    gcn_compile_desc d{};
    gcn_runtime_info rt{};
    gcn_profile profile{};
    gcn_profile_default_metal(&profile);
    d.hw_stage=GCN_HW_PS;
    d.sw_stage=GCN_SW_FRAGMENT;
    require(gcn_stage_from_regs(regs.data(),regs.size(),GCN_HW_PS,&d.code_addr,d.user_data) &&
            gcn_runtime_info_from_regs(regs.data(),regs.size(),GCN_HW_PS,GCN_SW_FRAGMENT,&profile,&rt),
            "invalid shader registers");
    table.base=d.user_data[2] | (uint64_t(d.user_data[3]&255)<<32);
    // BGRA attachment views already perform this swap (ps4_gnm_draw.mm).
    for (unsigned i=0; i<8; ++i) {
        auto &c=rt.fs.color_buffers[i];
        if (!c.data_format) continue;
        uint32_t format=regs[0xa31c+15*i];
        if (format==0x28828 || format==0x28e28)
            for (unsigned k=0; k<4; ++k) c.swizzle[k]=4+k;
    }
    d.code=code.data();
    d.code_size=length;
    d.hash=std::stoull(argv[3],nullptr,16);
    d.flags=GCN_COMPILE_ALLOW_NO_FOOTER;
    d.runtime=&rt;
    d.profile=&profile;
    d.read_guest=readTable;
    d.read_ctx=&table;
    char error[1024]{};
    gcn_shader *shader=nullptr;
    require(gcn_compile(&d,&shader,error,sizeof(error))==GCN_OK,error);
    require(!table.failed,"reference compiler requested an uncaptured table");
    gcn_shader_info info{};
    gcn_shader_get_info(shader,&info);
    fprintf(stderr,"PS inputs %u, buffers %u, textures %u, samplers %u, flat %u\n",
            rt.fs.num_inputs, info.num_buffers, info.num_images, info.num_samplers, info.flatbuf_size_dw);
    require(info.num_buffers<=12 && info.num_images<=12 && info.num_samplers<=12 &&
            !info.num_fmasks && !info.num_image_tables && !info.uses_guest_memory && !info.translation_failed &&
            info.flatbuf_size_dw>=16 && info.flatbuf_size_dw<=255,"unsupported shader resources");
    // Use the actual SRT walker a second time with source dword indices.
    // This is not a copy of the resource values from the captured frame.
    std::vector<uint32_t> words(info.flatbuf_size_dw);
    require(gcn_shader_build_flatbuf(shader,d.user_data,readTable,&table,words.data(),words.size()),
            "incomplete captured user data");
    require(info.mrt_mask,"fragment does not export a color");
    table.locations=true;
    uint32_t tagged[16]{};
    for (unsigned i=0; i<16; i+=2) tagged[i]=(i+1)<<20;
    require(gcn_shader_build_flatbuf(shader,tagged,readTable,&table,words.data(),words.size()),
            "cannot locate indirect descriptors");
    auto emit=[&](unsigned type, const gcn_sharp_fetch &s, unsigned op) {
        fprintf(stderr,"type %u kind %u offset %u size %u op %u\n",type,s.kind,s.offsets[0],s.num_dwords,op);
        const unsigned n=type==1?8:4;
        const unsigned index=s.offsets[0];
        require(!op && s.kind==0 && s.num_dwords==n && index+n<=words.size(),"unsupported descriptor");
        if (index<16) {
            require(index+n<=16,"invalid direct descriptor");
            printf("%u 255 %u\n",type,index);
        } else {
            unsigned offset=words[index]&0xffffu, slot=(words[index]^0x80000000u)>>16;
            require(slot<=14 && offset<=128-n,"invalid table index");
            for (unsigned j=1;j<n;++j) require(words[index+j]==words[index]+j,"split descriptor");
            printf("%u %u %u\n",type,slot,offset);
        }
    };
    for (unsigned i=0;i<info.num_buffers;++i) {
        gcn_buffer_binding b{};
        require(gcn_shader_get_buffer(shader,i,&b) && b.type==GCN_BUFFER_GUEST &&
                !b.is_written && b.buffer_slot==i,"unsupported buffer");
        emit(0,b.sharp,b.post_op);
    }
    for (unsigned i=0;i<info.num_images;++i) {
        gcn_image_binding b{};
        require(gcn_shader_get_image(shader,i,&b) && !b.is_storage && !b.is_atomic &&
                b.num_bindings==1,"unsupported image");
        emit(1,b.sharp,b.post_op);
    }
    for (unsigned i=0;i<info.num_samplers;++i) {
        gcn_sampler_binding b{};
        require(gcn_shader_get_sampler(shader,i,&b),"unknown sampler");
        emit(2,b.sharp,b.post_op);
    }
    size_t count=0;
    const uint32_t *spirv=gcn_shader_spirv(shader,&count);
    require(spirv && count,"empty shader");
    std::ofstream output(argv[4],std::ios::binary);
    output.write(reinterpret_cast<const char *>(spirv),count*4);
    output.close();
    gcn_shader_destroy(shader);
    require(output.good(),"shader write failed");
    return 0;
} catch (const std::exception &e) {
    fprintf(stderr,"g3-fragment: %s\n",e.what());
    return 1;
}
