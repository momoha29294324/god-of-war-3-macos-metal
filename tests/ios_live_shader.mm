// SPDX-License-Identifier: GPL-2.0-or-later
// Adapted from ps4-native-mac 40062a1, 3rdparty/gcn-recompiler/tools/gcn_test.mm,
// WithFooter and SelfTest (interpolate param0, sample, export MRT0). No game data.
#import <Foundation/Foundation.h>
#include "LiveLibrary.h"
#include "LiveRecord.h"
#include <cassert>
#include <cstring>
#include <vector>
#include <algorithm>
#include <string>
#include <gcn_recompiler.h>
#include <fcntl.h>
#include <unistd.h>

static constexpr uint64_t address=0x300000, program=0x1234567890abcdef;
struct Memory {
    std::vector<uint32_t> data;
    bool mapped=true;
    static bool read(void *ctx,uint64_t addr,void *out,uint64_t size) {
        auto &mem=*static_cast<Memory *>(ctx);
        uint64_t offset=addr-address, total=mem.data.size()*4;
        if (!mem.mapped || offset>total || size>total-offset) return false;
        std::memcpy(out,reinterpret_cast<const uint8_t *>(mem.data.data())+offset,size);
        return true;
    }
};

int main(int argc, char **argv) { @autoreleasepool {
    for (unsigned misalignment=0;misalignment<4;++misalignment) {
        uintptr_t addr=0x1000+misalignment;
        size_t bytes=7;
        uint32_t bound=0;
        assert(g3LiveBufferRange(&addr,&bytes,&bound));
        assert(addr==0x1000 && bound==7+misalignment);
        assert(bytes==(misalignment ? ((bound+3)&~3u) : 7));
    }
    // Set IMAGE_SAMPLE.DA to let the descriptor select array addressing.
    Memory mem{{0xbeeb03ff,7,0xC8080000,0xC8090001,0xC80C0100,0xC80D0101,0xC8100200,
        0xC8110201,0xC8140300,0xC8150301,0xF0804F00,0x00610602,
        0xBF8C0000,0xF800180F,0x09080706,0xBF810000,0,0,64<<8,0,
        uint32_t(program),uint32_t(program>>32),0,0}};
    std::memcpy(&mem.data[16],"OrbShdr\7",8);
    uint32_t c[1024]{},s[1024]{};
    s[8]=address>>8;
    s[10]=2;
    s[11]=16<<1;
    c[0x1b3]=c[0x1b4]=2;
    c[0x1b6]=1;
    c[0x1c5]=9;
    c[0x202]=0xcc0010; // CB_COLOR_CONTROL normal, copy
    c[0x318]=0x6000;
    c[0x31c]=0x28828;
    c[0x8e]=c[0x8f]=15;
    uint32_t *tex=s+12+4;
    tex[0]=0x4000; tex[1]=0x00a00000; tex[2]=0x003fc0ff;
    tex[3]=0x90000fac; tex[4]=0x001fe000;
    tex[9]=0x00fff000; tex[10]=(1<<20)|(1<<22);
    G3LiveCache *cache=g3LiveCreate();
    assert(cache);
    G3Stage stage{};
    G3LiveResult first{},again{},other{};
    char why[512]{};
    auto resolve=[&](G3LiveResult *out) {
        bool ok=g3LiveResolve(cache,G3LiveCompileIfMissing,false,program,c,s,Memory::read,&mem,&stage,out,why,sizeof(why));
        if (!ok) fprintf(stderr,"resolve: %s\n",why);
        return ok;
    };
    auto probe=[&](G3LiveResult *out) {
        return g3LiveResolve(cache,G3LiveLookupOnly,false,program,c,s,Memory::read,&mem,&stage,out,nullptr,0);
    };
    // CPU resolver conformance only; Metal archive-hit receipts belong to the
    // separate draw fixture. Two invocations never share process-local tokens.
    if (argc==3 && (!strcmp(argv[1],"record-write") || !strcmp(argv[1],"record-read"))) {
        const bool load=!strcmp(argv[1],"record-read");
        g3LiveRecordCaching(cache,true);
        auto io=[&](int number,std::vector<uint8_t> &bytes) {
            const std::string name=std::string(argv[2])+std::to_string(number);
            FILE *f=fopen(name.c_str(),load?"rb":"wb"); assert(f);
            if (load) {
                assert(!fseek(f,0,SEEK_END)); long n=ftell(f); assert(n>0 && n<2*1024*1024);
                rewind(f); bytes.resize((size_t)n); assert(fread(bytes.data(),1,bytes.size(),f)==bytes.size());
            } else assert(fwrite(bytes.data(),1,bytes.size(),f)==bytes.size());
            assert(!fclose(f));
        };
        for (unsigned i=0;i<2;i++) {
            tex[3]=i?0xd0000fac:0x90000fac; tex[4]=i?0x001fe001:0x001fe000;
            std::vector<uint8_t> bytes;
            if (load) {
                io(i,bytes);
                assert(!g3LiveAddRecord(cache,bytes.data(),bytes.size()-1));
                bytes.back()^=1; assert(!g3LiveAddRecord(cache,bytes.data(),bytes.size())); bytes.back()^=1;
                assert(g3LiveAddRecord(cache,bytes.data(),bytes.size()));
                assert(g3LiveAddRecord(cache,bytes.data(),bytes.size()));
            }
            assert(!probe(&again) && resolve(&first) && first.translated==!load &&
                   first.restoredFromDisk==load && first.source && first.record && first.recordSize);
            assert(stage.images==1 && stage.descriptors[stage.imageAt[0]]==tex[0]);
            G3LiveRecordView v; assert(g3ParseLiveRecord(first.record,first.recordSize,&v));
            assert(!v.vertex && v.program==program && v.codeBytes==64 && v.sourceBytes==strlen(first.source));
            if (!load) {
                const auto *p=(const uint8_t *)first.record; bytes.assign(p,p+first.recordSize);
                io(i,bytes);
            }
            assert(probe(&again) && !again.translated && again.token==first.token);
            tex[0]+=0x1000;
            assert(probe(&again) && stage.descriptors[stage.imageAt[0]]==tex[0]);
        }
        if (load) {
            // New empty resolver, only the 2D specialization is available;
            // same ID/code but currently bound array must genuinely translate.
            g3LiveDestroy(cache); cache=g3LiveCreate(); assert(cache); g3LiveRecordCaching(cache,true);
            std::vector<uint8_t> bytes; io(0,bytes); assert(g3LiveAddRecord(cache,bytes.data(),bytes.size()));
            assert(resolve(&other) && other.translated && !other.restoredFromDisk);
        }
        printf("record %s: 2D/array real compatibility + fresh descriptors passed\n",argv[1]);
        g3LiveDestroy(cache); return 0;
    }
    // A separate fixture process generates its own GCN serialization; no game data.
    if (argc == 3 && !strcmp(argv[1], "prepare")) {
        assert(resolve(&first) && first.translated && first.source);
        std::vector<uint32_t> regs(0x10000);
        std::copy_n(c, 1024, regs.data()+0xa000);
        std::copy_n(s, 1024, regs.data()+0x2c00);
        gcn_profile profile{}; gcn_profile_default_metal(&profile);
        profile.supports_depth_clip_control=true;
        gcn_runtime_info rt{}; gcn_compile_desc d{};
        assert(gcn_stage_from_regs(regs.data(),regs.size(),GCN_HW_PS,&d.code_addr,d.user_data));
        assert(gcn_runtime_info_from_regs(regs.data(),regs.size(),GCN_HW_PS,GCN_SW_FRAGMENT,&profile,&rt));
        d.hw_stage=GCN_HW_PS; d.sw_stage=GCN_SW_FRAGMENT; d.profile=&profile; d.runtime=&rt;
        d.code=mem.data.data(); d.code_size=64; d.hash=program;
        d.read_guest=Memory::read; d.read_ctx=&mem; d.flags=GCN_COMPILE_ALLOW_NO_FOOTER;
        gcn_shader *shader=nullptr; char log[1024]{};
        assert(gcn_compile(&d,&shader,log,sizeof(log))==GCN_OK && shader);
        void *blob=nullptr; size_t blobSize=0;
        assert(gcn_shader_serialize(shader,&blob,&blobSize)==GCN_OK && blobSize);
        auto write=[&](const char *suffix,const void *data,size_t size) {
            std::string path=std::string(argv[2])+suffix;
            FILE *f=fopen(path.c_str(),"wb"); assert(f);
            assert(fwrite(data,1,size,f)==size); assert(!fclose(f));
        };
        write(".blob",blob,blobSize); write(".code",mem.data.data(),64);
        write(".metal",first.source,strlen(first.source));
        gcn_free(blob); gcn_shader_destroy(shader); g3LiveDestroy(cache); return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "offline")) {
        int fd=open(argv[2],O_RDONLY); assert(fd>=0);
        off_t length=lseek(fd,0,SEEK_END); assert(length>0);
        assert(g3LivePrebake(cache,fd,0,length,nullptr)); close(fd);
        // MRT0-only fragment. A previous pass left CB1 bound and enabled
        // in CB_TARGET_MASK, but CB_SHADER_MASK still excludes it.
        c[0x327]=0x7000;
        c[0x32b]=0x28828;
        c[0x8e]=0xff;
        assert(resolve(&first) && !first.translated && first.library && first.librarySize);
        c[0x32b]=0x28e28;
        assert(probe(&again) && again.token==first.token);
        c[0x8f]=0x1f; // Even one writable CB1 component changes the specialization.
        assert(!probe(&other));
        c[0x8f]=15;
        c[0x1c5]=0x99; // An explicit second export must also remain distinct.
        assert(!probe(&other));
        c[0x1c5]=9;
        c[0x8e]=15;
        c[0x327]=c[0x32b]=0;
        assert(probe(&again) && again.token==first.token);
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        NSError *error=nil;
        static_assert(G3StageTextureLimit==16 && G3LiveDescriptorWords >= 12*4 + 16*12);
        MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
        layout.maxBufferBindCount=30;
        layout.maxTextureBindCount=layout.maxSamplerStateBindCount=G3StageTextureLimit;
        id<MTL4ArgumentTable> table=[device newArgumentTableWithDescriptor:layout error:&error];
        MTLTextureDescriptor *td=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                    width:1 height:1 mipmapped:NO];
        MTLSamplerDescriptor *sd=[MTLSamplerDescriptor new];
        sd.supportArgumentBuffers=YES;
        id<MTLTexture> texture=[device newTextureWithDescriptor:td];
        id<MTLSamplerState> sampler=[device newSamplerStateWithDescriptor:sd];
        assert(table && texture && sampler && !error);
        [table setTexture:texture.gpuResourceID atIndex:G3StageTextureLimit-1];
        [table setSamplerState:sampler.gpuResourceID atIndex:G3StageTextureLimit-1];
        auto compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
        G3LiveLibrarySlot libraries[G3LiveCacheLimit]{};
        id<MTLLibrary> baked=g3LiveLibrary(compiler,libraries,first,&error);
        assert(baked && libraries[first.slot].token==first.token);
        assert(stage.descriptors[stage.imageAt[0]]==0x4000);
        tex[0]=0x5000;
        assert(probe(&again) && !again.translated && again.library && again.librarySize);
        assert(g3LiveLibrary(compiler,libraries,again,&error)==baked);
        assert(stage.descriptors[stage.imageAt[0]]==0x5000);
        tex[3]=0xd0000fac; tex[4]|=1;
        assert(!probe(&other));
        assert(resolve(&other) && other.translated && !other.library && other.source);
        tex[3]=0x90000fac; tex[4]&=~1u;
        mem.data[5]^=1; assert(!probe(&other)); mem.data[5]^=1;
        assert(probe(&other) && !other.translated && other.library);
        // Fill the GCN LRU. The second entry (array) is older than the
        // re-probed 2D entry. Reuse its slot first, then the 2D slot, but
        // never its pipeline token or its Metal library.
        const auto slot=first.slot;
        const auto token=first.token;
        for (unsigned i=1;i<=G3LiveCacheLimit;i++) {
            auto id=program+i;
            mem.data[20]=uint32_t(id);
            mem.data[21]=uint32_t(id>>32);
            assert(g3LiveResolve(cache,G3LiveCompileIfMissing,false,id,c,s,Memory::read,&mem,
                                 &stage,&other,why,sizeof(why)));
            assert(other.translated && other.slot<G3LiveCacheLimit && other.token!=token);
            assert((other.slot==slot)==(i==G3LiveCacheLimit));
        }
        assert(g3LiveLibrary(compiler,libraries,other,&error));
        assert(libraries[slot].token==other.token);
        mem.data[20]=uint32_t(program);
        mem.data[21]=uint32_t(program>>32);
        assert(!probe(&again));
        assert(resolve(&again) && again.library && !again.translated && again.token!=token);
        // Single-sample re-emission keeps the checked specialization, makes
        // a live record and never changes the object behind a stale token.
        g3LiveRecordCaching(cache,true);
        assert(!g3LiveReemitForSingleSample(cache,&first));
        assert(g3LiveReemitForSingleSample(cache,&again));
        assert(!again.library && again.source && again.record && again.recordSize);
        G3LiveRecordView view{};
        assert(g3ParseLiveRecord(again.record,again.recordSize,&view));
        assert(view.program==program && !view.vertex && view.codeBytes==64);
        assert(view.sourceBytes==strlen(again.source) && !memcmp(view.source,again.source,view.sourceBytes));
        uint8_t codeHash[32]; CC_SHA256(mem.data.data(),64,codeHash);
        assert(!memcmp(view.codeSHA,codeHash,32));
        assert(!g3LiveReemitForSingleSample(cache,&again));
        assert(probe(&other) && other.token==again.token && other.record==again.record);
        g3LiveDestroy(cache);
        cache=g3LiveCreate(); assert(cache);
        fd=open(argv[2],O_RDONLY); assert(fd>=0);
        assert(g3LivePrebake(cache,fd,0,length,nullptr)); close(fd);
        assert(resolve(&again) && again.library && !again.translated);
        // If the driver rejects the paired library, regenerate source from
        // the restored plan. Subsequent probes must retain this exact token.
        const uint32_t restored=again.token;
        assert(g3LiveFallbackSource(again));
        assert(probe(&again) && !again.library && !again.librarySize && again.source && again.token==restored);
        assert(strstr(again.source,"texture2d<") && g3LiveLibrary(compiler,libraries,again,&error));
        assert(libraries[again.slot].token==restored);
        g3LiveDestroy(cache); puts("offline specialization hits and misses passed"); return 0;
    }
    assert(!probe(&again) && !again.token);
    assert(resolve(&first) && first.translated && first.token);
    assert(stage.images==1 && stage.samplers==1);
    assert(stage.descriptors[stage.imageAt[0]]==0x4000);
    assert(strstr(first.source,"texture2d<") && strstr(first.source,"[[texture(0)]]"));
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    assert([device supportsFamily:MTLGPUFamilyMetal4]);
    NSError *error=nil;
    auto compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    G3LiveLibrarySlot libraries[G3LiveCacheLimit]{};
    id<MTLLibrary> metal=g3LiveLibrary(compiler,libraries,first,&error);
    if (!metal) NSLog(@"%@",error);
    assert(metal);
    // Relocate a texture without changing its type. The shader is reused,
    // but the descriptor and bound guest address must be fresh.
    tex[0]=0x5000;
    assert(resolve(&again) && !again.translated && first.token==again.token);
    assert(g3LiveLibrary(compiler,libraries,again,&error)==metal);
    assert(stage.descriptors[stage.imageAt[0]]==0x5000);
    // A view with a different specialization cannot hit the stale entry.
    tex[3]=0xd0000fac;
    tex[4]|=1;
    assert(!probe(&other) && !other.token);
    assert(resolve(&other) && other.translated && first.token!=other.token);
    assert(strstr(other.source,"texture2d_array<"));
    assert(g3LiveLibrary(compiler,libraries,other,&error)!=nil);
    tex[3]=0x90000fac;
    tex[4]&=~1u;
    assert(probe(&again) && again.token==first.token && !again.translated);
    // The same ID cannot select a stale translation for different code.
    mem.data[5]^=1;
    assert(!probe(&other) && !other.token);
    mem.data[5]^=1;
    assert(probe(&other) && other.token==first.token);
    mem.data[20]^=1;
    assert(!resolve(&other) && !other.token);
    mem.data[20]^=1;
    mem.mapped=false;
    assert(!resolve(&other) && !other.token);
    g3LiveDestroy(cache);
    puts("Metal 4 compile, reuse, fresh descriptors, view change, corrupt footer and unmapped source passed");
} }
