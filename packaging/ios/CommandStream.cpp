// SPDX-License-Identifier: GPL-2.0-or-later
// GNM DCB adapter for the unmodified PS4 Native walker. Primary PM4 storage
// belongs to Submission. Acquire an indirect chunk only when the processor
// enters it, after earlier GPU stores are visible to the CPU.
#include <cstddef>
#include <cstdint>
#include <vector>
#include <mutex>
#include <unordered_map>
#include "GnmLabels.h"
#include "GnmStop.h"
#include "third_party/ps4-native-mac/ps4_gnm_ib.h"

extern "C" int gow3_ios_flush(int);
extern "C" int runtime_memory_is_mapped(uintptr_t,uint64_t);
extern "C" void runtime_memory_read_backing(uintptr_t,void *,uint64_t);

namespace {
// Only one GNM ring feeds this Metal queue. There is no second queue
// whose pending writes could be mistaken for ordered work.
int CpQueue() { return 0; }
struct GuestContext { uint32_t word; };
const void *GuestMemPtr(GuestContext *ctx, uint64_t address, size_t size) {
    // Copy under the VM's mapping lock. The upstream code can inspect
    // this snapshot even if the guest remaps the address immediately.
    runtime_memory_read_backing(address,&ctx->word,size);
    return &ctx->word;
}
#include "third_party/ps4-native-mac/pending_label.inc"
}

extern "C" void g3_pending_label(uintptr_t address,uint64_t value,unsigned source,int add) {
    if ((source!=kDataSel32 && source!=kDataSel64) ||
        (address & (source==kDataSel32 ? 3u : 7u))) return;
    PendingLabel(address,source,(uint32_t)value,(uint32_t)(value>>32),add!=0,0);
}

extern "C" int g3_queue_wait_ready(const uint32_t *p,uint32_t words) {
    // Unlike a permissive CP, reject malformed packets, register waits
    // and unmapped addresses before entering the imported wait resolver.
    if (!p || words!=6 || (p[0]!=0x13 && p[0]!=0x14) || (p[1]&3) || (p[2]>>16)) return 0;
    uintptr_t address=p[1]|((uintptr_t)p[2]<<32);
    if (!runtime_memory_is_mapped(address,4)) return 0;
    GuestContext ctx{};
    return WaitRegMemReady(&ctx,p,words);
}

extern "C" const char *g3_walk(void *context, const uint32_t *words, uint32_t total,
                               G3GnmExecute execute,G3GnmStop *stop) {
    using namespace ps4gnm_ib;
    static_assert(kMaxDepth==G3_GNM_MAX_IB_DEPTH);
    std::vector<Frame> frames{{words,total,0}};
    // A chained chunk replaces the current frame and can reuse its storage.
    std::vector<uint32_t> chunks[kMaxDepth+1];
    const char *error=nullptr;
    unsigned entered=0;
    Walk(frames,false,[&](const Frame& f,int depth,Packet& pk) {
        const uint32_t *p=f.words+f.pc;
        uint32_t left=f.dw-f.pc;
        // Pass continuous work to the native decoder as a run. Do not call
        // across the C boundary once per register update.
        while (pk.step<left) {
            uint32_t h=p[pk.step], type=h>>30;
            uint32_t n=type==2 ? 1 : 2+((h>>16)&0x3fff);
            if (type<2 || n>left-pk.step) {
                error="GNM truncated DCB";
                g3_gnm_packet_stop(stop,G3_GNM_WALK,depth,f.pc+pk.step,-1);
                break;
            }
            if (type==3 && ((h>>8)&255)==0x3f) break;
            pk.step+=n;
        }
        if (!error && pk.step) {
            error=execute(context,p,pk.step);
            if (error && stop) {
                if (stop->site==G3_GNM_PACKET && stop->hasPacket && stop->packetWord<pk.step) {
                    stop->packetWord+=f.pc;
                    stop->depth=depth;
                } else {
                    // An executor that cannot report a validated packet
                    // still gets a stage, without guessing its position.
                    *stop={};
                    stop->site=G3_GNM_PACKET;
                }
            }
        } else if (!error) {
            pk.step=2+((*p>>16)&0x3fff);
            if (pk.step!=4 || (*p&1) || ++entered>65536) {
                error="GNM indirect packet or cyclic chain";
                g3_gnm_packet_stop(stop,G3_GNM_WALK,depth,f.pc,0x3f);
            } else {
                const uint32_t *payload=p+1;
                pk.chain=IsChained(payload,3);
                const uintptr_t addr=(payload[0]&~3u)|((uintptr_t)(payload[1]&0xffff)<<32);
                pk.ib_dw=payload[2]&0xfffff;
                int child=ChainReplacesTop(pk.chain,false) ? depth : depth+1;
                if (child>kMaxDepth || !pk.ib_dw || !gow3_ios_flush(1) ||
                    !runtime_memory_is_mapped(addr,pk.ib_dw*4ull)) {
                    error="GNM invalid indirect range or depth";
                    g3_gnm_packet_stop(stop,G3_GNM_WALK,depth,f.pc,0x3f);
                } else {
                    auto &chunk=chunks[child];
                    chunk.resize(pk.ib_dw);
                    runtime_memory_read_backing(addr,chunk.data(),chunk.size()*4);
                    pk.ib=chunk.data();
                }
            }
        }
        pk.suspend=error!=nullptr;
    },[](uint32_t){});
    return error;
}
