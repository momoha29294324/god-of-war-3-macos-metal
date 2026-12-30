// SPDX-License-Identifier: GPL-2.0-or-later
// Offline only. Synthetic resource descriptors produce candidates, never
// proof that any real dispatch has those descriptors.
#define G3_COMPUTE_OFFLINE 1
#include "ComputeShader.cpp"
#include <fstream>

namespace {
std::vector<uint32_t> input(const char *path,size_t maximum) {
    std::ifstream file(path,std::ios::binary|std::ios::ate);
    need(file.good(),"cannot open compute input");
    auto n=file.tellg();
    need(n>0 && size_t(n)<=maximum && !(size_t(n)%4),"invalid compute input length");
    std::vector<uint32_t> data(size_t(n)/4);
    file.seekg(0);file.read(reinterpret_cast<char *>(data.data()),n);
    need(file.good(),"cannot read compute input");return data;
}
struct SyntheticMemory {uint32_t table[1024]{}, output[1024]{};bool failed=false;};
bool readSynthetic(void *p,uint64_t address,void *out,uint64_t size) {
    auto &m=*static_cast<SyntheticMemory *>(p);
    const uint8_t *data=nullptr;uint64_t offset=0;
    if (address>=0x100000 && address-0x100000<sizeof m.table) {
        data=reinterpret_cast<const uint8_t *>(m.table);offset=address-0x100000;
    } else if (address>=0x200000 && address-0x200000<sizeof m.output) {
        data=reinterpret_cast<const uint8_t *>(m.output);offset=address-0x200000;
    }
    if (!data || size>sizeof(m.table)-offset) {m.failed=true;return false;}
    std::memcpy(out,data+offset,size);return true;
}
void buffer(uint32_t *p,uint32_t addr,uint32_t stride,uint32_t records) {
    p[0]=addr;p[1]=stride<<16;p[2]=records;p[3]=0x20077fac;
}
void output(const char *path,const void *data,size_t size) {
    std::ofstream file(path,std::ios::binary);file.write(static_cast<const char *>(data),size);
    file.close();need(file.good(),"cannot write compute candidate");
}
}
int main(int argc,char **argv) try {
    need(argc==6,"usage: gcn-static-compute header code id output.gcns output.metal");
    auto h=input(argv[1],4096),code=input(argv[2],65536);
    need(h.size()==13 && (h[0]>>24)==3 && h[2]==h.size()*4 && h[3]==0xffffffff &&
         code.size()>=2 && code[0]==0xbeeb03ff && uint64_t(code[1]+1)*8>=code.size()*4 &&
         uint64_t(code[1]+1)*8<=65536,"invalid linked compute program");
    const bool buffers=h[10]==0x00040000 && h[11]==0x00080004 && h[12]==0x000c0002;
    const bool volume=h[10]==0x0300000a && h[11]==0x0004001a && h[12]==0x00060f02;
    need(buffers || volume,"unknown compute resource declarations");
    uint64_t id=std::stoull(argv[3],nullptr,16);need(id,"invalid program ID");
    std::vector<uint32_t> regs(0xd000);
    regs[0x2e12]=h[4];regs[0x2e13]=h[5];
    regs[0x2e07]=h[6];regs[0x2e08]=h[7];regs[0x2e09]=h[8];
    SyntheticMemory mem{};uint32_t *ud=regs.data()+0x2e40;
    if (buffers) {
        buffer(ud+4,0x300000,4,1024);buffer(ud+8,0x400000,4,1024);buffer(ud+12,0x500000,16,2);
    } else {
        ud[0]=0x100000;ud[2]=0x200000;buffer(ud+6,0x300000,16,1024);
        // One 3D storage image candidate. Actual T# and all other state must
        // match gcn_shader_is_compatible before it can be used.
        mem.output[0]=0x4000;mem.output[1]=0x1ccu<<20;mem.output[2]=0x7c03f;
        mem.output[3]=0xa0800977;mem.output[4]=0x7e00f;
    }
    gcn_profile profile{};gcn_profile_default_metal(&profile);profile.supports_depth_clip_control=true;
    gcn_runtime_info rt{};
    need(gcn_runtime_info_from_regs(regs.data(),regs.size(),GCN_HW_CS,GCN_SW_COMPUTE,&profile,&rt),
         "cannot decode compute registers");
    gcn_compile_desc d{};d.hw_stage=GCN_HW_CS;d.sw_stage=GCN_SW_COMPUTE;
    d.code=code.data();d.code_size=uint32_t(code.size()*4);d.hash=id;d.flags=GCN_COMPILE_ALLOW_NO_FOOTER;
    d.runtime=&rt;d.profile=&profile;d.read_guest=readSynthetic;d.read_ctx=&mem;
    std::copy_n(ud,16,d.user_data);
    char error[1024]{};gcn_shader *raw=nullptr;
    auto status=gcn_compile(&d,&raw,error,sizeof error);Shader shader(raw,gcn_shader_destroy);
    need(status==GCN_OK && raw,error[0]?error:"cannot compile compute candidate");
    gcn_shader_info info{};gcn_shader_get_info(raw,&info);supported(info);
    need(!mem.failed && gcn_shader_is_compatible(raw,d.user_data,&rt,readSynthetic,&mem) && !mem.failed,
         "compute candidate does not match synthetic bindings");
    void *blob=nullptr;size_t size=0;
    need(gcn_shader_serialize(raw,&blob,&size)==GCN_OK && blob && size,"cannot serialize compute candidate");
    std::unique_ptr<void,decltype(&gcn_free)> owner(blob,gcn_free);
    gcn_shader *again=nullptr;
    need(gcn_shader_deserialize(blob,size,0,&again,error,sizeof error)==GCN_OK && again,
         error[0]?error:"cannot restore compute candidate");
    Shader restored(again,gcn_shader_destroy);gcn_shader_info verify{};gcn_shader_get_info(again,&verify);
    need(verify.pgm_hash==id && verify.code_size==d.code_size &&
         gcn_shader_is_compatible(again,d.user_data,&rt,readSynthetic,&mem) && !mem.failed,
         "restored compute specialization mismatch");
    supported(verify);
    std::string msl=sourceFor(again,verify);
    output(argv[4],blob,size);output(argv[5],msl.data(),msl.size());
    return 0;
} catch (const std::exception &e) {std::fprintf(stderr,"%s\n",e.what());return 1;}
