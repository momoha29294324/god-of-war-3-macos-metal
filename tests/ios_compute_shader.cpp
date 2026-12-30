// SPDX-License-Identifier: GPL-2.0-or-later
// Read a local shader and candidate index; no game code is embedded here.
#include "ComputeShader.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <fstream>
#include <iterator>
#include <string>
#include <unistd.h>
#include <vector>

struct Memory {
    std::vector<uint8_t> code;
    uint32_t table[1024]{},image[1024]{};
    static bool read(void *context,uint64_t at,void *out,uint64_t size) {
        auto &m=*static_cast<Memory *>(context);
        const uint8_t *p=nullptr;uint64_t off=0,n=0;
        if (at>=0x3000000 && at-0x3000000<m.code.size()) {p=m.code.data();off=at-0x3000000;n=m.code.size();}
        else if (at>=0x100000 && at-0x100000<sizeof m.table) {p=(uint8_t *)m.table;off=at-0x100000;n=sizeof m.table;}
        else if (at>=0x200000 && at-0x200000<sizeof m.image) {p=(uint8_t *)m.image;off=at-0x200000;n=sizeof m.image;}
        if (!p || size>n-off) return false;
        memcpy(out,p+off,size);return true;
    }
};
static std::vector<uint8_t> readfile(const char *path) {
    std::ifstream f(path,std::ios::binary);
    assert(f.good());return {std::istreambuf_iterator<char>(f),{}};
}
static void buffer(uint32_t *p,uint32_t address,uint32_t stride,uint32_t n) {
    p[0]=address;p[1]=stride<<16;p[2]=n;p[3]=0x20077fac;
}
int main(int argc,char **argv) {
    assert(argc==5); // id, exact program+footer, header, index
    uint64_t id=std::stoull(argv[1],nullptr,16);
    Memory memory{};memory.code=readfile(argv[2]);auto bytes=readfile(argv[3]);
    assert(bytes.size()==52);uint32_t h[13];memcpy(h,bytes.data(),bytes.size());
    const bool volume=h[10]==0x0300000a;
    uint32_t regs[1024]{};regs[0x20c]=0x3000000>>8;regs[0x212]=h[4];regs[0x213]=h[5];
    regs[0x207]=h[6];regs[0x208]=h[7];regs[0x209]=h[8];uint32_t *ud=regs+0x240;
    if (volume) {
        ud[0]=0x100000;ud[2]=0x200000;buffer(ud+6,0x300000,16,1024);
        memory.image[0]=0x4000;memory.image[1]=0x1ccu<<20;memory.image[2]=0x7c03f;
        memory.image[3]=0xa0800977;memory.image[4]=0x7e00f;
    } else {
        buffer(ud+4,0x300000,4,1024);buffer(ud+8,0x400000,4,1024);buffer(ud+12,0x500000,16,2);
    }
    int fd=open(argv[4],O_RDONLY);assert(fd>=0);off_t n=lseek(fd,0,SEEK_END);assert(n>0);
    G3ComputeCache *cache=g3ComputeCreate();assert(cache && g3ComputePrebake(cache,fd,0,n,nullptr));close(fd);
    G3ComputeStage stage{};G3LiveResult result{};char why[512]{};
    auto resolve=[&] {return g3ComputeResolve(cache,id,regs,Memory::read,&memory,&stage,&result,why,sizeof why);};
    if (!resolve()) {fprintf(stderr,"baseline: %s\n",why);return 1;}
    assert(!result.translated && !result.source && result.library && result.librarySize);
    assert(stage.threads[0]==h[6] && stage.threads[1]==h[7] && stage.threads[2]==h[8]);
    if (volume) assert(stage.buffers==2 && stage.images==1 && stage.writtenImages==1 && !stage.writtenBuffers);
    else assert(stage.buffers==4 && !stage.images && stage.writtenBuffers==(1u<<2));
    uint32_t token=result.token;assert(resolve() && result.token==token);
    // Address relocation is safe; changed stage settings or program bytes are not.
    ud[volume?6:4]+=0x100;assert(resolve() && result.token==token);ud[volume?6:4]-=0x100;
    ++regs[0x207];assert(!resolve());--regs[0x207];
    memory.code[8]^=1;assert(!resolve());memory.code[8]^=1;
    if (volume) {memory.image[3]^=0x30000000;assert(!resolve());memory.image[3]^=0x30000000;}
    else {ud[7]^=1u<<15;assert(!resolve());ud[7]^=1u<<15;}
    assert(resolve() && result.token==token);
    g3ComputeDestroy(cache);puts("compute offline match, relocation, and mutation guards passed");
}
