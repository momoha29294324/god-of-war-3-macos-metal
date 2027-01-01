// SPDX-License-Identifier: GPL-2.0-or-later
/* The initial graphics ring uses a subset of base-console type-3 PM4.
 * Read the physical backing, including for guest pages with GPU protection.
 * Never acknowledge a draw, wait or fence that hasn't actually completed. */
#include "EopReceipt.h"
#if defined(G3_HOST_EOP_PROBE)
#include "FixedReplay.h"
#endif
#if G3_AIR_WIDE_REGISTRATION && !defined(G3_AIR_WIDE_HEIGHT)
#define G3_AIR_WIDE_HEIGHT 720
#endif
#include "AirNativeMetadataProfile.h"
#if G3_AIR_NATIVE_METADATA
#include "AirWide1680Metadata.h"
#include "AirWideEopAudit.h"
extern uint64_t g3AirNativeRegistrationEpoch(void);
#if G3_AIR_NATIVE_FIRST_DRAW
#include "TileLayout.h"
extern uint64_t runtime_memory_metal_generation(void);
extern bool g3AirWideFragment(uintptr_t,void *);

#endif
#endif
#if G3_AIR_WIDE_FIRST_RECT
#include "AirWideRectangle.h"
#if G3_AIR_WIDE_NEXT_BOUNDARY
#include "AirWideBoundary.h"
#include "AirWideEopAudit.h"
#endif
#include "TileLayout.h"
extern uint64_t runtime_memory_metal_generation(void);
#endif
#include "RenderOptions.h"
#include <dispatch/dispatch.h>
#include <stdatomic.h>
#include "Bootstrap.h"
#if G3_AIR_NATIVE_FIRST_DRAW
extern bool g3AirWide1680SlotZero(const G3Draw *,uint64_t);
extern bool g3AirWide1680DrawOnce(const G3Draw *,uint64_t);
#if G3_AIR_NATIVE_AFTER_RECT
extern uint64_t g3Air1680BoundaryEop(G3AirEopAudit,uintptr_t,G3AirWaitProof);
#if G3_AIR_NATIVE_STOCK_SIGNAL
extern void g3Air1680DisarmStockSignal(void);
extern void g3Air1680MarkActualSignal(void);
extern int runtime_memory_write_backing_if_generation(uintptr_t,const void *,uint64_t,uint64_t,uint64_t *);
#endif
#endif
#endif
#include "MobileEnv.h"
#include "MobileLog.h"
#include "RenderDiagnostic.h"
#include "Texture.h"
#include "SubmitValidation.h"
#include "DualColorLayout.h"
#if G3_AIR_NATIVE_STOCK_FLOW
#include "AirNativeDualAudit.h"
#endif
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_DUAL_PADDED_PROOF || G3_AIR_NATIVE_STOCK_FLOW
#include "AirNativeDualPadded.h"
#endif
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_VERTPLUS_COMPOSITE
#include "AirNativeVertPlusComposite.h"
#endif
#if G3_AIR_NATIVE_VERTPLUS_COMPOSITE
extern bool g3AirNativeVertPlusWorldAuthorized(void);
#endif
#include "GnmLabels.h"
#include "GnmRegisters.h"
#include "DrawScissor.h"
#include "OutputPass.h"
#include "Exposure.h"
#include "MeshPredicate.h"
#include "GnmStop.h"
#include "FirstBattleReplay.h"
#include "GnmProvenance.h"
#include "PerfPhases.h"
#include "ReplayTiming.h"
#include "runtime.h"
#include <stdio.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>

#include "PM4Worker.h"
#include "../../src/thread_qos.h"
#include "third_party/ps4-native-mac/submit_qos.inc"
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
#include <mach/mach.h>
#include <mach/thread_info.h>
#endif
#include "third_party/nxnative/dm/gfx/nvn/dynamic.inc"

// Map changed SET_CONTEXT_REG runs to nxnative's encoder dirty bits.
// A missing screen scissor falls back to the color extent hint.
static unsigned changed_state(unsigned first,unsigned n) {
    unsigned end=first+n, bits=0;
    if (g3ScissorRegisters(first,end)) bits|=ED_SC;
    if (first<0x109 && end>0x105) bits|=ED_BLEND;
    if (first<0x10e && end>0x10c) bits|=ED_SREF;
    if (first<0x115 && end>0x10f) bits|=ED_VP;
    if (first<=0x204 && end>0x204) bits|=ED_CLIP|ED_VP;
    if (first<=0x205 && end>0x205) bits|=ED_CULL|ED_WIND;
    return bits;
}

typedef struct {
    uint32_t dirty;
    uint32_t context[0x400], sh[0x400], uconfig[0x400];
    uint32_t instances, index_type;
    uintptr_t query;
    int culled;
    bool gpuPredicate;
} Registers;

static uint64_t program(const uint32_t *regs) {
    if (regs[1]>255) return 0;
    uintptr_t addr=((uintptr_t)regs[1]<<40)|((uintptr_t)regs[0]<<8);
    uint32_t head[2];
    runtime_memory_read_backing(addr,head,sizeof(head));
    if (head[0]!=0xbeeb03ff || head[1]>=8192) return 0;
    uint8_t footer[24];
    runtime_memory_read_backing(addr+(head[1]+1)*8,footer,sizeof(footer));
    if (memcmp(footer,"OrbShdr",7) || footer[7]!=7) return 0;
    uint64_t hash;
    memcpy(&hash,footer+16,sizeof(hash));
    return hash;
}

static uintptr_t pointer(const uint32_t *p) {
    return p[0]|((uintptr_t)p[1]<<32);
}

static int read_buffer(const uint32_t *desc,unsigned stride,unsigned count,void *dst) {
    uintptr_t addr=desc[0]|((uintptr_t)(desc[1]&0xfff)<<32);
    if ((desc[1]>>16)!=stride || desc[2]!=count || !runtime_memory_is_mapped(addr,stride*count)) return 0;
    runtime_memory_read_backing(addr,dst,stride*count);
    return 1;
}

#if G3_AIR_WIDE_NEXT_BOUNDARY
/* Published only after the exact stock draw has been drained successfully. */
static atomic_bool airWideDrained;
static atomic_flag airWideBoundaryClaimed=ATOMIC_FLAG_INIT;
/* Audit only the actual host-owned DCB copy. No guest IB dereference.
 * Interlock normal enqueue order with observer ranks; never enqueue a rejected job. */
static pthread_mutex_t airIngressLock=PTHREAD_MUTEX_INITIALIZER;
static uint64_t airIngressRank, airEopRank, airEopLabel, airEopEpoch;
static uint32_t airEopValue;
static unsigned airLaterReports;
static _Thread_local uint64_t airWorkerRank;
typedef struct {uint64_t rank,epoch; G3AirWaitCandidates snapshot;} AirIngressReceipt;
static AirIngressReceipt airIngressHistory[8];
static void airObserveLater(const AirIngressReceipt *s) {
    if(!airEopRank || s->rank<=airEopRank || airLaterReports>=8)return;
    unsigned matched=0,satisfied=0;
    if(s->epoch==airEopEpoch) for(unsigned i=0;i<s->snapshot.count;i++) {
        G3AirWaitProof w=g3AirWaitSuccessor(s->snapshot.wait[i],7,airEopLabel,airEopValue);
        matched+=(w==G3AirWaitSameNotSatisfied || w==G3AirWaitSameSatisfied);
        satisfied+=w==G3AirWaitSameSatisfied;
    }
    ++airLaterReports;
    fprintf(stderr,"AIR_WIDE_LATER scope=dcb eop_rank=%llu job_rank=%llu epoch_match=%u scan_complete=%u candidates=%u matched=%u satisfied=%u executed=0\n",
        (unsigned long long)airEopRank,(unsigned long long)s->rank,(unsigned)(s->epoch==airEopEpoch),
        (unsigned)s->snapshot.complete,s->snapshot.count,matched,satisfied);
}
static void airRetainEopIdentity(uint64_t label,uint32_t written,uint64_t epoch) {
    pthread_mutex_lock(&airIngressLock);
    if(!airEopRank && airWorkerRank && epoch && !(epoch&1)) {
        airEopRank=airWorkerRank;airEopLabel=label;airEopValue=written;airEopEpoch=epoch;
        for(unsigned i=1;i<=8;i++) {
            if(airEopRank>UINT64_MAX-i)break;
            const uint64_t rank=airEopRank+i;
            const AirIngressReceipt *r=&airIngressHistory[rank%8];
            if(r->rank==rank)airObserveLater(r);
        }
    }
    pthread_mutex_unlock(&airIngressLock);
}
static const char *airWideReportBoundary(G3WideBoundary b) {
    if(atomic_flag_test_and_set(&airWideBoundaryClaimed))return "Air wider boundary already owned";
    fprintf(stderr,"AIR_WIDE_NEXT role=%u extent=%ux%u pitch=%u tiles=%u format=%x attrib=%x cmask=%x/%x "
        "db=%x clear=%x dbinfo=%x dbsize=%x topology=%u vertices=%u instances=%u indexed=%u "
        "color=%llx color2=%llx depth_r=%llx stencil_r=%llx depth_w=%llx stencil_w=%llx "
        "vs=%llx ps=%llx cs=%llx epoch=%llu admitted=0\n",
        (unsigned)g3WideBoundaryRole(b),b.width,b.height,b.pitch,b.tiles,b.format,b.attrib,b.mask,b.mask2,
        b.depth_control,b.clear,b.db_info,b.db_pitch_rows,b.primitive,b.vertices,b.instances,b.indexed,
        b.color,b.color2,b.depth_read,b.stencil_read,b.depth_write,b.stencil_write,b.vs,b.ps,b.cs,
        (unsigned long long)runtime_memory_metal_generation());
    return "Air wide next typed boundary captured; no second dispatch";
}
#endif

static bool joinOutput,joinExposure,joinFills;

static int postDraw(G3Draw *d,G3Draw *pending) {
    if (pending->address) {
        if ((g3OutputPair(pending,d) && gow3_ios_slot(d->color_source)==16) ||
            (g3FillPair(pending,d) && gow3_ios_slot(d->address)==16) ||
            (g3ExposurePair(pending,d) && gow3_ios_slot(d->address)==16))
            d->postPrefix=pending;
        else if (!gow3_ios_draw(pending)) return 0;
    }
    int ok=gow3_ios_draw(d);
    pending->address=0;
    return ok;
}

static const char *draw(Registers *r,uint32_t vertices,uintptr_t indices,const uint32_t *next,uint32_t left,
                        bool conditional,G3Draw *pending) {
    const uint32_t *c=r->context, *s=r->sh;
    G3Draw d={.vs=program(s+0x48),.ps=program(s+8),.address=(uintptr_t)c[0x318]<<8,
              .width=c[0xd]&0x7fff,.height=(c[0xd]>>16)&0x7fff};
#if G3_TRACK_GUEST_EOP
    if (g3EopTraceEnabled) { d.following=next; d.remaining=left; }
#endif
    // Flush before any path that could bypass the fullscreen decoder.
    if (pending->address) {
        const bool fills=pending->format==0x28828;
        bool partner;
        if (fills) {
            partner=d.vs==pending->vs && d.ps==pending->ps && vertices==3 &&
                    r->uconfig[0x242]==0x11 && c[0x31c]==0x28e28;
        } else if (pending->format==0x61714) {
            partner=d.vs==0x7c0bee175087a0e7ULL && d.ps==0x7c0bee17cbe29a81ULL &&
                    vertices==3 && r->uconfig[0x242]==4 && c[0x31c]==0x61714;
        } else {
            partner=d.vs==0x6d2dc8a4d84593a1ULL && d.ps==0x6d2dc8a47f6d9c23ULL &&
                    vertices==4 && r->uconfig[0x242]==6 && c[0x31c]==0x28e28 && d.address==pending->address;
        }
        if (!partner || indices || conditional || r->query || r->instances!=1 || c[0x8e]!=15 ||
            (!fills && gow3_ios_checked_pair(d.vs,d.ps))) {
            if (!gow3_ios_draw(pending)) return "Metal 4 post prefix";
            pending->address=0;
        }
    }
    uint32_t depth_control=c[0x200]&0xff;
    // Some reset packets omit the scissor. The color target descriptor
    // carries the display dimensions in the GNM extent hint.
    if (!c[0xd] && !c[0xc]) {
        d.width=c[0x31e]&0xffff;
        d.height=c[0x31e]>>16;
    }
#if G3_AIR_NATIVE_METADATA
    const uint64_t epoch=g3AirNativeRegistrationEpoch();
    if (epoch) {
        const G3Air1680Draw m=g3Air1680Draw(c);
        fprintf(stderr,G3_AIR_NATIVE_TAG " draw w=%u h=%u pitch=%u tiles=%u format=%#x attrib=%#x "
            "mask=%#x depth=%#x db_info=%#x db_pitch_rows=%#x stencil_info=%#x color_present=%u "
            "color2_present=%u depth_read_present=%u depth_write_present=%u primitive=%u indexed=%u "
            "vertices=%u instances=%u vs=%llx ps=%llx generation=%llu\n",
            d.width,d.height,m.pitch,m.tiles,m.format,m.attrib,m.mask,m.depth,m.db_info,m.db_pitch_rows,
            m.stencil_info,m.color,m.color2,m.depth_read,m.depth_write,r->uconfig[0x242],indices!=0,
            vertices,r->instances,(unsigned long long)d.vs,(unsigned long long)d.ps,(unsigned long long)epoch);
        if (m.color2) {
            const G3Air1680Source t=g3Air1680Source(s);
            const size_t footprint=t.has_source && t.known_encoding && t.width==d.width && t.height==d.height
                ? g3DualColorBytes(t.width,t.height,t.pitch,false) : 0;
            fprintf(stderr,G3_AIR_NATIVE_TAG " candidate-dual-source width=%u height=%u pitch=%u format=%#x "
                "present=%u stock_encoding=%u stock_footprint=%zu lease=unverified\n",
                t.width,t.height,t.pitch,t.format,t.has_source,t.known_encoding,footprint);
        }
#if G3_AIR_NATIVE_FIRST_DRAW
        unsigned rowBytes=0,tiledBytes=0;
        const bool fixed=c[0x8f]==15 && !c[0xc] && !r->query && !(c[0x1e0]&0x40000000) && c[0]==3 &&
            !c[0x31b] && !c[0x31f] && !c[0x321] && !c[0x325] && c[0x31e]==(G3_AIR_WIDE_WIDTH|(G3_AIR_WIDE_HEIGHT<<16));
        const bool native43=G3_AIR_WIDE_HEIGHT==960;
        if (!g3AirNativeFirstRect(m,d.width,d.height,r->uconfig[0x242],vertices,r->instances,
                 indices!=0,d.vs,d.ps,fixed,native43) ||
            !g3_tile_layout(10,d.width,d.height,m.pitch,32,&rowBytes,&tiledBytes) ||
            rowBytes!=G3_AIR_NATIVE_RECT_ROW || tiledBytes!=G3_AIR_NATIVE_SCOPE_BYTES || !g3AirWide1680SlotZero(&d,epoch))
            return G3_AIR_NATIVE_TAG " exact stock rectangle descriptors/slot rejected";
        const uint32_t *f=s+0x10;
        const uintptr_t address=(uintptr_t)f[0]|((uintptr_t)(f[1]&0xfffu)<<32);
        if ((f[1]>>16)!=16 || f[2]!=1 || !g3AirWideFragment(address,d.color) ||
             runtime_memory_metal_generation()!=epoch)
            return G3_AIR_NATIVE_TAG " exact live fragment binding rejected";
        d.format=m.format;d.color_samples=1;
        fprintf(stderr,G3_AIR_NATIVE_TAG " stock-fragment bytes=16 verified_slot=0 generation=%llu\n",(unsigned long long)epoch);
        if (!g3AirWide1680DrawOnce(&d,epoch)) return G3_AIR_NATIVE_TAG " exact stock Metal rectangle rejected";
#if G3_AIR_NATIVE_AFTER_RECT
        return NULL; // One genuine drain; no later draw or flip is permitted.
#else
        return G3_AIR_NATIVE_RECT_DONE;
#endif
#endif
    }
#if G3_AIR_NATIVE_REGISTERED_FLIP
    if (!epoch) {
        extern void g3AirNativeWaitForFlip(void);
        g3AirNativeWaitForFlip();
    }
#endif
    return epoch ? G3_AIR_NATIVE_OBSERVED_DRAW : G3_AIR_NATIVE_TAG " rejected draw without registration lease";
#endif
#if G3_AIR_WIDE_FIRST_RECT
    d.format=c[0x31c];d.color_samples=1;
    unsigned pitch=((c[0x319]&2047u)+1)*8u,pixels=((c[0x31a]&0x3fffffu)+1)*64u;
#if G3_AIR_WIDE_NEXT_BOUNDARY
    if(atomic_load_explicit(&airWideDrained,memory_order_acquire)) {
        const uint32_t *t=s+0x10;
        return airWideReportBoundary((G3WideBoundary){
            .width=d.width,.height=d.height,.pitch=pitch,.tiles=pixels,.format=d.format,.attrib=c[0x31d],
            .mask=c[0x8e],.mask2=c[0x8f],.depth_control=c[0x200],.clear=c[0],.db_info=c[0x10],
            .db_pitch_rows=c[0x16],.stencil_info=c[0x11],.primitive=r->uconfig[0x242],.vertices=vertices,
            .instances=r->instances,.indexed=indices!=0,.scissor=c[0xc],.user_blend=c[0x1e0],
            .texture_format=t[1]>>20,.texture_word=t[3],.texture_word8=t[8],.texture_word10=t[10],
            .color=d.address,.color2=(uintptr_t)c[0x327]<<8,.depth_read=(uintptr_t)c[0x12]<<8,
            .stencil_read=(uintptr_t)c[0x13]<<8,.depth_write=(uintptr_t)c[0x14]<<8,
            .stencil_write=(uintptr_t)c[0x15]<<8,.vs=d.vs,.ps=d.ps});
    }
#endif
    unsigned rowBytes=0,tiledBytes=0;
    const uint64_t generation=runtime_memory_metal_generation();
    if (!g3AirRectGate(&d,vertices,r->instances,r->uconfig[0x242],indices!=0,c[0x8e],c[0x8f],
                      pitch,pixels,c[0x31d],c[0x200],c[0x12]||c[0x13]||c[0x14]||c[0x15],
                      c[0xc]||r->query||(c[0x1e0]&0x40000000)||c[0]!=3||
                      c[0x31b]||c[0x31f]||c[0x321]||c[0x325]||
                      c[0x31e]!=(1560u|(720u<<16))) ||
        !g3_tile_layout(10,1560,720,pitch,32,&rowBytes,&tiledBytes) ||
        rowBytes!=6656 || tiledBytes!=5111808 || !generation || (generation&1))
        return "Air wide exact rectangle descriptors rejected";
    const uint32_t *f=s+0x10;
    const uintptr_t addr=(uintptr_t)f[0]|((uintptr_t)(f[1]&0xfffu)<<32);
    if((f[1]>>16)!=16 || f[2]!=1 || !g3AirWideFragment(addr,d.color) ||
       runtime_memory_metal_generation()!=generation) return "Air wide exact fragment binding rejected";
    if(!g3AirWideDrawOnce(&d,generation))return "Air wide rectangle dispatch failed";
#if G3_AIR_WIDE_NEXT_BOUNDARY
    atomic_store_explicit(&airWideDrained,true,memory_order_release);
    return NULL; /* the existing submission now owns a completed, real stock draw */
#else
    return "Air wide one rectangle complete";
#endif
#endif
    if (!c[0x8e] && !s[8] && c[0]==0x60 && vertices==3 && r->uconfig[0x242]==0x11) {
        // In-place DB decompress. The native depth attachment has no separate HTILE representation.
        d.address=(uintptr_t)c[0x14]<<8;
        d.depth_sync=1;
        return gow3_ios_draw(&d) ? NULL : "Metal depth barrier";
    }
    int filter=((depth_control==0x10 || depth_control==0x30) && (c[0x8e]&15) &&
                c[0x31c]!=0x61714 && d.vs!=0xabd418f256453c3eULL && d.vs!=0x107d87f956453c3eULL &&
                d.vs!=0x4add57aa8b1a1fbcULL && c[0x1e0]!=0x40000504);
    // Route a direct, incomplete exposure TriangleList to the real geometry
    // encoder. Preserve its count and fetch/execute the bound vertex program;
    // never turn the incomplete list into a fullscreen primitive. Keep the
    // existing complete and two-vertex exposure paths (including 1x1 EOP
    // result mirroring), and do not admit amplified or queried work here.
    const int incompleteExposure=vertices==1 && !indices && r->uconfig[0x242]==4 && c[0x31c]==0x61714;
    if (incompleteExposure && (r->instances!=1 || r->query || c[0xc] ||
        c[0x8e]!=15 || c[0x8f]!=15 || (c[0x1e0]&0x40000000u) ||
        (depth_control!=0x10 && depth_control!=0x30) || (c[0x31d]&0x7000u) ||
        !d.width || !d.height || d.width>4096 || d.height>4096 || !d.vs || !d.ps ||
        (c[0x2d5]&0x1ffu) || (c[0x290]&3u) || (c[0x2e5]&15u) || (c[0x2e6]&0xffffu)))
        return "GNM primitive count";
    if (indices || (r->uconfig[0x242]==4 && (vertices>3 || !c[0x8e] || (c[0x8e]&15)==7 || filter)) ||
        incompleteExposure ||
        (r->uconfig[0x242]==6 && d.vs!=0x6d2dc8a4d84593a1ULL) ||
        ((r->uconfig[0x242]==4 || r->uconfig[0x242]==6) && gow3_ios_checked_pair(d.vs,d.ps))) {
        // PS4 Native OcclBeforeDraw: DB_COUNT_CONTROL.ZPASS_INCREMENT_DISABLE.
        d.samples_passed=r->query!=0 && !(c[1]&1);
        d.gpu_predicate=conditional && r->gpuPredicate;
        d.following=next;
        d.remaining=left;
        d.strip=r->uconfig[0x242]==6;
        d.context=c;
        d.dirty=r->dirty;
        r->dirty=0;
        d.shader=s;
        d.format=c[0x31c];
        d.color_samples=1u<<((c[0x31d]>>12)&7);
        d.index_count=vertices;
        d.instances=r->instances;
        d.index_address=indices;
        if (r->index_type>1 || (!d.strip && r->uconfig[0x242]!=4) || !d.vs || !d.ps ||
            !vertices || vertices>0x100000 || !r->instances || r->instances>65535)
            return "GNM indexed state";
        d.index_size=2u<<r->index_type;
        if (indices && !runtime_memory_is_mapped(indices,vertices*d.index_size)) return "GNM index range";
        return gow3_ios_draw(&d) ? NULL : "Metal 4 indexed triangles";
    }
    if (r->instances!=1) return "GNM primitive count";
    if (vertices!=3 && !(vertices==4 && r->uconfig[0x242]==6) && !(vertices==2 && c[0x31c]==0x61714)) return "GNM primitive count";
    if (!c[0x8e] && !s[8] && r->uconfig[0x242]==0x11 && (c[0]&3)==3 &&
        (c[0x10]&3)==3 && (c[0x11]&1) && c[0x14] && c[0x15] && !c[0xc]) {
        d.address=(uintptr_t)c[0x14]<<8;
        d.stencil_address=(uintptr_t)c[0x15]<<8;
        unsigned pitch=((c[0x16]&0x7ff)+1)*8, rows=(((c[0x16]>>11)&0x7ff)+1)*8;
        if (pitch==rows && pitch<=4096 && pitch>=d.width && rows>=d.height) d.width=d.height=pitch;
        d.depth_samples=1u<<((c[0x10]>>2)&3);
        d.stencil=c[0xa]&255;
        memcpy(&d.depth,c+0xb,sizeof(float));
        return gow3_ios_draw(&d) ? NULL : "Metal 4 depth and stencil";
    }
    d.format=c[0x31c];
    d.color_samples=1u<<((c[0x31d]>>12)&7);
    if (c[0x8e]&0xfffffff0u) {
        // The two-output pass samples the live multisample color target.
        if (r->uconfig[0x242]!=4 || c[0x8e]!=255 || c[0x8f]!=255 || (c[0x1e0]&0x40000000) ||
            depth_control!=0x30 || c[0x31c]!=0x28e28 || c[0x32b]!=0x28e28 ||
            c[0x32d]!=c[0xd] || c[0xc] || !d.width || !d.height || d.width>4096 || d.height>4096 ||
            d.color_samples!=1 || !d.vs || !d.ps) return "GNM multiple render targets";
        d.second=(uintptr_t)c[0x327]<<8;
        const uint32_t *t=s+0x10;
        d.color_source=(pointer(t)&0x3fffffffffULL)<<8;
        const unsigned sourceWidth=(t[2]&0x3fff)+1, sourceHeight=((t[2]>>14)&0x3fff)+1;
        const unsigned sourcePitch=((t[4]>>13)&0x3fff)+1;
#if G3_PLAY_ASPECT
        const G3PlayExtent live=g3PlayBoundExtent();
        if (sourceWidth==live.width && sourceHeight==live.height && sourcePitch!=g3PlayPitch(sourceWidth))
            return "GNM dual color pitch";
#endif
#if G3_INTERNAL_540_LOCAL_PROOF
        const bool local540=true;
#else
        const bool local540=false;
#endif
        size_t sourceBytes=g3DualColorBytes(sourceWidth,sourceHeight,sourcePitch,local540);
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_DUAL_PADDED_PROOF
        const size_t padded=g3PlayPaddedSource(sourceWidth,sourceHeight,sourcePitch);
        if (padded && sourceWidth==d.width && sourceHeight==d.height &&
            (t[1]>>20)==0x24a && t[3]==0xe4e10f2e &&
            g3PlayDualAttachments(c,sourcePitch,padded) &&
            g3PlayDualLease(d.address,d.second,d.color_source,padded,NULL)) {
            sourceBytes=padded;
#if G3_AIR_NATIVE_DUAL_PADDED_PROOF
            static atomic_flag logged=ATOMIC_FLAG_INIT;
            if (!atomic_flag_test_and_set(&logged))
                fprintf(stderr,"AIR_NATIVE_DUAL_PADDED admit=1 sr_pitch=%u source_bytes=%zu cb_bytes=%zu\n",
                        sourcePitch,padded,padded/2);
#endif
        }
#endif
        if ((t[1]>>20)!=0x24a || t[3]!=0xe4e10f2e || sourceWidth!=d.width ||
            sourceHeight!=d.height || !sourceBytes || !runtime_memory_is_mapped(d.second,d.width*d.height*4ull)) {
#if TARGET_OS_OSX
#if G3_AIR_NATIVE_STOCK_FLOW
            const bool mapped=runtime_memory_is_mapped(d.second,d.width*d.height*4ull);
            const unsigned reject=g3AirDualReject(t[1]>>20,t[3],d.width,d.height,sourceWidth,sourceHeight,sourceBytes,mapped);
            G3AirNativeDualVM map[3];
            const uint64_t epoch=g3AirNativeDualMappings(d.address,d.second,d.color_source,map);
            fprintf(stderr,"AIR_NATIVE_DUAL_REJECT bits=%u generation=%llu draw=%ux%u source=%ux%u source_pitch=%u "
                "source_format=%#x source_flags=%#x source_sizes=%#x source_layout=%#x stock_bytes=%zu dest_needed=%llu "
                "cb0_format=%#x cb0_pitch_reg=%#x cb0_slice_reg=%#x cb0_attrib=%#x cb1_format=%#x "
                "cb1_pitch_reg=%#x cb1_slice_reg=%#x cb1_attrib=%#x\n",
                reject,(unsigned long long)epoch,d.width,d.height,sourceWidth,sourceHeight,sourcePitch,
                t[1]>>20,t[3],t[2],t[4],sourceBytes,(unsigned long long)d.width*d.height*4,
                c[0x31c],c[0x319],c[0x31a],c[0x31d],c[0x32b],c[0x328],c[0x329],c[0x32c]);
            for (unsigned i=0;i<3;++i)
                fprintf(stderr,"AIR_NATIVE_DUAL_VM role=%u kind=%u prot=%#x bytes_from_base=%llu "
                    "owners=%u owner_type=%u owner_bytes_from_base=%llu\n",
                    i,map[i].kind,map[i].protect,(unsigned long long)map[i].vm_bytes,
                    map[i].owners,map[i].owner_type,(unsigned long long)map[i].owner_bytes);
#endif
            if(getenv("G3_PROOF_OUTPUT_WIDTH")) fprintf(stderr,"raster-proof rejected dual draw=%ux%u source=%ux%u pitch=%u format_ok=%u layout_ok=%u mapped=%u\n",
                    d.width,d.height,sourceWidth,sourceHeight,sourcePitch,
                    (unsigned)((t[1]>>20)==0x24a),(unsigned)(t[3]==0xe4e10f2e),(unsigned)runtime_memory_is_mapped(d.second,d.width*d.height*4ull));
#endif
            return "GNM dual color descriptors";
        }
        d.tex_pitch=sourcePitch;
        uint32_t vb[4];
        runtime_memory_read_backing(pointer(s+0x4e),vb,sizeof(vb));
        if (!read_buffer(vb,20,3,d.vertices) || !read_buffer(s+0x18,16,2,d.fragment_params) ||
            !read_buffer(s+0x54,16,1,d.vertex_params)) return "GNM dual color buffers";
#if G3_AIR_NATIVE_DUAL_PADDED_PROOF
        if (padded) {
            const int drawn=gow3_ios_draw(&d);
            static atomic_flag logged=ATOMIC_FLAG_INIT;
            if (!atomic_flag_test_and_set(&logged))
                fprintf(stderr,"AIR_NATIVE_DUAL_PADDED stock_draw_queued=%d\n",drawn);
            return drawn ? NULL : "Metal 4 dual color pass";
        }
#endif
        return gow3_ios_draw(&d) ? NULL : "Metal 4 dual color pass";
    }
    // The exposure chain alternates two RG16F surfaces, with each pass
    // sampling the previous logical extent. The final blit uses a strip.
    if (d.format==0x61714 || vertices==4) {
        int exposure=d.format==0x61714;
        const uint32_t *t=s+0x10;
        if (c[0xc] || c[0x8e]!=15 || c[0x8f]!=15 || c[0x1e0]&0x40000000 ||
            (depth_control!=0x30 && depth_control!=0x10) || d.color_samples!=1 || !d.vs || !d.ps ||
            (exposure ? r->uconfig[0x242]!=4 : d.format!=0x28e28)) return "GNM fullscreen state";
        if (!(((t[1]>>20)==10 && (t[3]==0x94e00f2e || t[3]==0x94a00f2e)) ||
              ((t[1]>>20)==0x1c5 && t[3]==0x94e00225)) ||
            (t[10]!=0x2500000 && t[10]!=0x1000000)) return "GNM fullscreen texture";
        d.color_source=(pointer(t)&0x3fffffffffULL)<<8;
        d.tex_width=1+(t[2]&0x3fff);
        d.tex_height=1+((t[2]>>14)&0x3fff);
        d.tex_format=t[1]>>20;
        d.point_sample=t[10]==0x1000000;
        d.vertex_count=vertices;
        uint32_t attrs[12];
        if (!runtime_memory_is_mapped(pointer(s+0x4e),sizeof(attrs))) return "GNM fullscreen attributes";
        runtime_memory_read_backing(pointer(s+0x4e),attrs,sizeof(attrs));
        if (exposure && vertices==2) {
            // Some sequences submit an incomplete triangle. Fetch the
            // two vertices at the declared stride and preserve the load.
            uint32_t pair[14];
            if (attrs[0]+20!=attrs[8] || !read_buffer(attrs,28,2,pair)) return "GNM exposure pair";
            for (unsigned i=0;i<2;i++) {
                memcpy(d.vertices+5*i,pair+7*i,12);
                memcpy(d.vertices+5*i+3,pair+7*i+5,8);
            }
        } else if (attrs[0]+12!=attrs[8] || attrs[1]!=attrs[9] || attrs[2]!=attrs[10] ||
            attrs[3]!=0x2006f3ac || attrs[11]!=0x2005f22c ||
            !read_buffer(attrs,20,vertices,d.vertices)) return "GNM fullscreen vertex buffer";
        if (exposure) {
            if (!read_buffer(s+0x54,16,4,d.vertex_params)) return "GNM exposure transform";
            d.vertex_bytes=64;
            uint32_t params[4];
            if (runtime_memory_is_mapped(pointer(s+0xe),sizeof(params))) {
                runtime_memory_read_backing(pointer(s+0xe),params,sizeof(params));
                if (read_buffer(params,16,1,d.fragment_params)) d.fragment_bytes=16;
            }
        }
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_VERTPLUS_COMPOSITE
#if G3_PLAY_ASPECT
        const G3PlayExtent live=g3PlayBoundExtent();
        const bool world=d.width==live.width && d.height==live.height;
#else
        const bool world=g3AirNativeVertPlusWorldAuthorized();
#endif
        if (g3AirVertPlusExpandComposite((G3AirVertPlusComposite){
                d.width,d.height,d.tex_width,d.tex_height,d.vertex_count,gow3_ios_slot(d.address),
                d.format,d.tex_format,d.vs,d.ps,world
            },d.vertices)) {
            const int drawn=postDraw(&d,pending);
#if G3_AIR_NATIVE_VERTPLUS_COMPOSITE
            static atomic_flag logged=ATOMIC_FLAG_INIT;
            if (!atomic_flag_test_and_set(&logged))
                fprintf(stderr,"AIR_NATIVE_VERTPLUS_COMPOSITE width=1280 height=960 sampled_full_native=1 "
                               "before_y=0.75 after_y=1 stock_draw_queued=%d\n",drawn);
#endif
            return drawn ? NULL : "Metal 4 fullscreen pass";
        }
#endif
        if (exposure && joinExposure && !pending->address && !conditional && !r->query &&
            g3ExposureStage(&d,false) && gow3_ios_slot(d.address)==16 && gow3_ios_slot(d.color_source)==16 &&
            g3ExposureAhead(next,left)) {
            *pending=d;
            return NULL;
        }
        return postDraw(&d,pending) ? NULL : "Metal 4 fullscreen pass";
    }
    if (c[0xc] || c[0x8e]!=15 || c[0x8f]!=15 ||
        (d.format!=0x28828 && d.format!=0x28e28 && d.format!=0x60710) ||
        !d.width || !d.height || !d.vs || !d.ps) return "GNM render state";
    if (r->uconfig[0x242]==0x11) {
        if (c[0x1e0]&0x40000000 || !read_buffer(s+0x10,16,1,d.color)) return "GNM PS bindings";
        if (pending->address) return postDraw(&d,pending) ? NULL : "Metal 4 fill pair";
        if (joinFills && !conditional && !r->query && vertices==3 && r->instances==1 &&
            d.format==0x28828 && d.color_samples==1 && d.address && gow3_ios_slot(d.address)==16 &&
            g3PostCoverage(&d)==G3FillColor && g3PostDrawAhead(next,left,3)) {
            *pending=d;
            return NULL;
        }
        if (joinOutput && !conditional && !r->query && d.format==0x28e28 && d.color_samples==1 &&
            g3PostCoverage(&d)==G3FillColor && d.address && gow3_ios_slot(d.address)<16 &&
            g3PostDrawAhead(next,left,4)) {
            *pending=d; // Includes the original fragment constants, not a guest pointer.
            return NULL;
        }
        return gow3_ios_draw(&d) ? NULL : "Metal 4 rectangle";
    }
    if (r->uconfig[0x242]!=4) return "GNM triangle topology";
    uint32_t desc[4];
    runtime_memory_read_backing(pointer(s+0x4e),desc,sizeof(desc));
    if (!read_buffer(desc,8,3,d.vertices)) return "GNM vertex buffer";
    const uint32_t *t=s+0x10;
    if (d.format==0x60710 && !(c[0x1e0]&0x40000000) && depth_control==0x76 && t[3]==0xe4110204) {
        if (!read_buffer(s+0x18,16,1,d.depth_params)) return "GNM depth constants";
        d.input_z=(pointer(t)&0x3fffffffffULL)<<8;
        d.output_z=(uintptr_t)c[0x14]<<8;
        d.stencil_address=(uintptr_t)c[0x15]<<8;
        d.tex_width=1+(t[2]&0x3fff);
        d.tex_height=1+((t[2]>>14)&0x3fff);
        if (!d.input_z || !d.output_z || !runtime_memory_is_mapped(d.output_z,d.width*d.height*4ull))
            return "GNM depth target";
        return gow3_ios_draw(&d) ? NULL : "Metal 4 depth downsample";
    }
    if (!(c[0x1e0]&0x40000000) && depth_control==0xf7 && c[0x10b]==0x333333 && t[3]==0xe4110204) {
        uint32_t table[16];
        runtime_memory_read_backing(pointer(s+0xe),table,sizeof(table));
        if (table[3]!=0xe4110924 || t[2]!=table[2] || (t[1]>>20)!=0x1c4 ||
            (table[1]>>20)!=1 || !read_buffer(table+12,16,9,d.depth_params)) return "GNM depth descriptors";
        d.input_z=(pointer(t)&0x3fffffffffULL)<<8;
        d.input_stencil=(pointer(table)&0x3fffffffffULL)<<8;
        d.output_z=(uintptr_t)c[0x14]<<8;
        d.stencil_address=(uintptr_t)c[0x15]<<8;
        d.tex_width=1+(t[2]&0x3fff);
        d.tex_height=1+((t[2]>>14)&0x3fff);
        d.stencil=c[0x10c]&255;
        if (!d.input_z || !d.input_stencil || !d.output_z || !d.stencil_address ||
            !runtime_memory_is_mapped(d.output_z,d.width*d.height*4ull)) return "GNM depth target";
        return gow3_ios_draw(&d) ? NULL : "Metal 4 depth prepass";
    }
    // The opening's three color passes use the previous MRT output, then a
    // depth mask, then alpha-blend the result over the original scene.
    if (d.format==0x28e28 && (depth_control==0x30 || depth_control==0x10) &&
        (!(c[0x1e0]&0x40000000) || c[0x1e0]==0x60410504) &&
        (t[1]>>20)==10 && (t[3]==0x94a00f2e || t[3]==0x94e00f2e) &&
        t[8]==0x100012 && t[10]==0x2500000 && d.color_samples==1) {
        d.color_source=(pointer(t)&0x3fffffffffULL)<<8;
        d.tex_width=1+(t[2]&0x3fff);
        d.tex_height=1+((t[2]>>14)&0x3fff);
        d.post_blend=(c[0x1e0]>>30)&1;
        if (!d.color_source || d.address==d.color_source ||
            (d.vs!=0xabd418f256453c3eULL && d.vs!=0x107d87f956453c3eULL))
            return "GNM post-processing source";
        uint32_t bindings[16];
        if (!runtime_memory_is_mapped(pointer(s+0xe),sizeof(bindings))) return "GNM post-processing table";
        runtime_memory_read_backing(pointer(s+0xe),bindings,sizeof(bindings));
        if (d.ps==0xabd418f2b4587d5dULL && d.vs==0xabd418f256453c3eULL) {
            d.post_inputs=1;
            if (!read_buffer(bindings,16,1,d.fragment_params)) return "GNM color parameters";
        } else if (d.ps==0x107d87f9d56574cfULL && d.vs==0x107d87f956453c3eULL && !d.post_blend) {
            d.post_inputs=2;
            if (((pointer(bindings)&0x3fffffffffULL)<<8)!=d.address || (bindings[1]>>20)!=10 ||
                bindings[2]!=t[2] || bindings[3]!=0x94e00f2e || bindings[8]!=0x12 || bindings[10]!=0x1000000 ||
                !read_buffer(bindings+12,16,2,d.fragment_params)) return "GNM color mask";
        } else return "GNM post-processing program";
        return gow3_ios_draw(&d) ? NULL : "Metal 4 post-processing";
    }
    if (c[0x1e0]!=0x40000504) return "GNM post-processing";
    runtime_memory_read_backing(pointer(s+0xe),desc,sizeof(desc));
    if (!read_buffer(desc,16,1,d.color)) return "GNM fragment buffer";
    d.tex_width=1+(t[2]&0x3fff);
    d.tex_height=1+((t[2]>>14)&0x3fff);
    d.tex_pitch=1+((t[4]>>13)&0x3fff);
    d.tex_format=t[1]>>20;
    int bc1=d.tex_format==35 && t[3]==0x90d003ac;
    int bc4=d.tex_format==38 && t[3]==0x90d00324;
    if ((!bc1 && !bc4) || d.tex_width>d.tex_pitch ||
        d.tex_pitch>4096 || d.tex_height>4096) return "GNM texture format";
    uintptr_t address=(pointer(t)&0x3fffffffffULL)<<8;
    size_t bytes=g3_bc_size(d.tex_pitch,d.tex_height);
    if (!runtime_memory_is_mapped(address,bytes)) return "GNM texture address";
    uint8_t *copy=malloc(bytes);
    if (!copy) return "GNM texture allocation";
    runtime_memory_read_backing(address,copy,bytes);
    d.texture=copy;
    int ok=gow3_ios_draw(&d);
    free(copy);
    return ok ? NULL : "Metal 4 textured triangle";
}

// The ambient-light program writes the six faces of an 8x8 array. Its SRT
// follows the first 16 user registers and contains the output T# at word 34.
// One lookup for the PM4 walker, Metal encoder and final archive audit.
// These are CUSA01740 executable programs, independent of any playthrough.
typedef struct { uint64_t program; uint32_t path,version; } ComputeAdapter;
__attribute__((used,section("__TEXT,__g3csabi")))
static const ComputeAdapter computeAdapters[]={
    {0x2bde139b09d577bcULL,G3CSCopy,1},
    {0x35e6d1c958998c1eULL,G3CSAmbient,1},
    {0x40e31a6e2c3526e4ULL,G3CSVolume,1},
    {0x2bde139b5f05c855ULL,G3CSPrebaked,1},
    {0x2bde139b7eb5f0b2ULL,G3CSPrebaked,1},
    {0x40e31a6e952b7ec1ULL,G3CSPrebaked,1},
};

static const char *dispatch_direct(const Registers *r,const uint32_t *p) {
#if G3_AIR_NATIVE_METADATA
    const uint64_t epoch=g3AirNativeRegistrationEpoch();
    if (epoch) fprintf(stderr,G3_AIR_NATIVE_TAG " dispatch x=%u y=%u z=%u control=%#x cs=%llx generation=%llu\n",
        p[0],p[1],p[2],p[3],(unsigned long long)program(r->sh+0x20c),(unsigned long long)epoch);
    return epoch ? G3_AIR_NATIVE_OBSERVED_COMPUTE : G3_AIR_NATIVE_TAG " rejected compute without registration lease";
#endif
#if G3_AIR_WIDE_FIRST_RECT
#if G3_AIR_WIDE_NEXT_BOUNDARY
    if(atomic_load_explicit(&airWideDrained,memory_order_acquire))
        return airWideReportBoundary((G3WideBoundary){.cs=program(r->sh+0x20c),
            .width=p[0],.height=p[1],.vertices=p[2]});
#endif
    return "Air wide compute rejected before completion";
#endif
    const uint32_t *s=r->sh;
    G3Draw d={.cs=program(s+0x20c)};
    for (unsigned i=0;i<sizeof(computeAdapters)/sizeof(computeAdapters[0]);i++)
        if (d.cs==computeAdapters[i].program) { d.compute_path=computeAdapters[i].path; break; }
    if (d.compute_path==G3CSPrebaked) {
        // Keep the actual CS register window and dispatch dimensions together
        // until the synchronous Metal 4 callback has consumed them.
        if (((p[0]|p[1]|p[2])>>31) || p[3]!=1 ||
            !s[0x207] || s[0x207]>1024 || !s[0x208] || s[0x208]>1024 ||
            !s[0x209] || s[0x209]>1024) return "GNM compute dispatch arguments";
        if (!p[0] || !p[1] || !p[2]) return NULL; // no workgroups
        d.shader=s;
        memcpy(d.compute_groups,p,sizeof(d.compute_groups));
        return gow3_ios_draw(&d) ? NULL : "Metal 4 compute dispatch";
    }
    if (d.compute_path==G3CSCopy) {
        memcpy(d.flat,s+0x240,64);
        if (!p[0] || p[0]>2048 || !p[1] || p[1]>2048 || p[2]!=1 || p[3]!=1 ||
            s[0x207]!=8 || s[0x208]!=8 || s[0x209]!=1 ||
            !runtime_memory_is_mapped(pointer(d.flat+2),32) || !read_buffer(d.flat+12,16,2,d.flat+24))
            return "GNM image transfer arguments";
        runtime_memory_read_backing(pointer(d.flat+2),d.flat+16,32);
        const uint32_t *src=d.flat+4, *dst=d.flat+16;
        unsigned format=(src[1]>>20)&1023;
        int unbound=!format && !src[2] && src[3]==0x04000000 && !dst[2] && !dst[3];
        unsigned from=(src[3]>>20)&31,to=(dst[3]>>20)&31;
        if (!unbound && ((format!=0x10e && format!=0x10c && format!=0x10a && format!=0x104 && format!=0x101 &&
             format!=0x102 && format!=0x103 && format!=0x105 && format!=0x10b) ||
            ((dst[1]>>20)&1023)!=format ||
            (from!=8 && from!=10 && from!=14) || (to!=8 && to!=10 && to!=14) ||
            (src[3]&~(31u<<20))!=0x94000fac || (dst[3]&~(31u<<20))!=0x90000fac)) {
            fprintf(stderr,"GNM transfer src=%08x,%08x,%08x,%08x dst=%08x,%08x,%08x,%08x grid=%ux%u\n",
                    src[0],src[1],src[2],src[3],dst[0],dst[1],dst[2],dst[3],p[0],p[1]);
            fprintf(stderr,"GNM pitches %u %u offsets %u,%u -> %u,%u size %ux%u\n",
                    1+((src[4]>>13)&16383),1+((dst[4]>>13)&16383),
                    d.flat[26],d.flat[27],d.flat[24],d.flat[25],d.flat[28],d.flat[29]);
            return "GNM image transfer format";
        }
        d.address=(pointer(dst)&0x3fffffffffULL)<<8;
        d.width=1+(dst[2]&16383); d.height=1+((dst[2]>>14)&16383);
        d.flat[32]=p[0]; d.flat[33]=p[1];
        return gow3_ios_draw(&d) ? NULL : "Metal 4 image transfer";
    }
    if (d.compute_path==G3CSVolume) {
        // The volume-lighting kernel consumes a packed SRT with selected
        // ranges from two user-data tables and a separate light buffer.
        if (p[0]!=8 || p[1]!=4 || p[2]!=1 || p[3]!=1 ||
            s[0x207]!=8 || s[0x208]!=8 || s[0x209]!=1) return "GNM light grid";
        memcpy(d.flat,s+0x240,64);
        uintptr_t params=pointer(d.flat), output=pointer(d.flat+2);
        if (!runtime_memory_is_mapped(params,78*4) || !runtime_memory_is_mapped(output,32))
            return "GNM light volume descriptors";
        runtime_memory_read_backing(params,d.flat+16,16*4);
        runtime_memory_read_backing(params+32*4,d.flat+32,4*4);
        runtime_memory_read_backing(params+40*4,d.flat+36,30*4);
        runtime_memory_read_backing(params+74*4,d.flat+66,4*4);
        runtime_memory_read_backing(output,d.flat+70,32);
        const uint32_t *t=d.flat+70;
        if (((t[1]>>20)&1023)!=0x1cc || t[2]!=0x7c03f || t[3]!=0xa0800977 || t[4]!=0x7e00f ||
            (d.flat[7]>>16)!=16 || !d.flat[8] || d.flat[8]>65536) return "GNM light volume";
        d.address=(pointer(t)&0x3fffffffffULL)<<8;
        d.width=64; d.height=32;
        return gow3_ios_draw(&d) ? NULL : "Metal 4 volume lighting";
    }
    if (d.compute_path!=G3CSAmbient || p[0]!=1 || p[1]!=1 || p[2]!=6 || p[3]!=1 ||
        s[0x207]!=8 || s[0x208]!=8 || s[0x209]!=1) return "GNM compute program";
    memcpy(d.flat,s+0x240,64);
    if (!runtime_memory_is_mapped(pointer(d.flat),28*4)) return "GNM light table";
    runtime_memory_read_backing(pointer(d.flat),d.flat+16,18*4);
    runtime_memory_read_backing(pointer(d.flat)+20*4,d.flat+34,8*4);
    const uint32_t *t=d.flat+34;
    if (((t[1]>>20)&1023)!=10 || t[2]!=0x1c007 || t[3]!=0xd0800fac || t[4]!=0x1e005)
        return "GNM light cube";
    d.address=(pointer(t)&0x3fffffffffULL)<<8;
    d.width=d.height=8;
    return gow3_ios_draw(&d) ? NULL : "Metal 4 ambient light";
}

// A stopped guest can no longer retire a flip to satisfy a pending wait.
// Suspend the entire DCB (including any enclosing IB) without acknowledging
// the wait or replacing the original stop reason with a second failure.
static const char waitCancelled[]="cancelled during guest shutdown";
#if G3_PLAY_ASPECT
_Thread_local G3ProducerTimes g3ProducerTimes;
static inline double g3ProducerNow(void) {
    return clock_gettime_nsec_np(CLOCK_UPTIME_RAW)*1.e-9;
}
#endif
static const char *wait_memory(const uint32_t *p,bool flipWait) {
    uintptr_t addr=p[1]|((uintptr_t)p[2]<<32);
    if ((p[0]!=0x14 && p[0]!=0x13) || (p[1]&3) || (p[2]>>16) ||
        !runtime_memory_is_mapped(addr,4)) return "GNM WAIT_REG_MEM";
    uint32_t value=0;
    for (unsigned i=0;i<4500;i++) {
        uint32_t observed=flipWait ? g3FlipProgress() : 0;
        runtime_memory_read_backing(addr,&value,4);
        if (((value&p[4])==p[3])==(p[0]==0x13)) return NULL;
        if (gow3_ios_stopping()) return waitCancelled;
        if (!flipWait) usleep(1000);
        else if (!g3WaitForFlipProgress(observed)) return "GNM WAIT_REG_MEM";
    }
    fprintf(stderr,"GNM timeout at 0x%llx cmd=%x value=%x mask=%x ref=%x\n",
            (unsigned long long)addr,p[0],value,p[4],p[3]);
    return "GNM WAIT_REG_MEM";
}

extern uint64_t runtime_read_tsc(void), runtime_tsc_frequency(void);

// Capture the immediate payload, never a pointer into a retired DCB.
// Timestamp values are sampled on completion, before the interrupt is raised.
static int publishStockRelease(G3Release event,uint64_t *physical,uint64_t exactEpoch) {
#if !G3_AIR_NATIVE_STOCK_SIGNAL
    (void)exactEpoch;
#endif
    uint64_t value=event.value;
    if (event.source==3) value=clock_gettime_nsec_np(CLOCK_MONOTONIC);
    if (event.source==4) value=(__uint128_t)runtime_read_tsc()*800000000/runtime_tsc_frequency();
    const uint64_t bytes=event.source==1 ? 4 : 8;
    if (event.source && !(
#if G3_AIR_NATIVE_STOCK_SIGNAL
        exactEpoch ? runtime_memory_write_backing_if_generation(event.address,&value,bytes,exactEpoch,physical) :
#endif
        runtime_memory_write_backing_tracked(event.address,&value,bytes,physical))) {
        g3_submit_failed();
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
        // Feedback may run off the serial PM4 worker; don't attach whatever
        // job happens to be executing when this older completion fails.
        static atomic_flag logged=ATOMIC_FLAG_INIT;
        if (!atomic_flag_test_and_set_explicit(&logged,memory_order_relaxed)) {
            const G3GnmStop stop={.site=G3_GNM_WRITEBACK};
            g3_mobile_log_gnm_stop(&stop,"GNM completion writeback",0);
        }
#endif
        gow3_ios_post_stop("GNM completion writeback");
        return 0;
    }
#if G3_AIR_NATIVE_STOCK_SIGNAL
    if(exactEpoch) {
        fprintf(stderr,"AIR_1680_STOCK_SIGNAL generation=%llu bytes=4 actual_write=1\n",(unsigned long long)exactEpoch);
        g3Air1680MarkActualSignal();
    }
#endif
    if (event.interrupt) gow3_ios_eop();
    return 1;
}
int gow3_ios_publish(G3Release event,uint64_t *physical) {
    return publishStockRelease(event,physical,0);
}
#if G3_AIR_NATIVE_STOCK_SIGNAL
int g3Air1680PublishProvenStock(G3Release event,uint64_t *physical,uint64_t epoch) {
    return epoch && event.source==1 && event.interrupt==2 && publishStockRelease(event,physical,epoch);
}
#endif

static int finish_event(const uint32_t *p) {
    G3Release event={p[1]|((uintptr_t)(p[2]&0xffff)<<32),
                     p[3]|((uint64_t)p[4]<<32),p[2]>>29,(p[2]>>24)&3};
    if (event.interrupt==3 || (event.interrupt==1 && event.source!=0) || event.source>4) return 0;
    return gow3_ios_release(event);
}

// PS4 Native ZpassDoneImpl: begin and end each snapshot the running
// count. Only the queue owns the sample slots. No pointer into this job
// can escape into a later GPU completion.
static int zpass(Registers *r,uintptr_t address) {
    if (!address || address%8) return 0;
    if (!r->query) {
        if (!runtime_memory_is_mapped(address,128)) return 0;
        r->query=address;
    } else {
        if (address!=r->query+8) return 0;
        r->query=0;
    }
    return gow3_ios_query(address,G3_ZPASS_EVENT);
}

static int predicate(Registers *r,const uint32_t *p,const uint32_t *next,unsigned left) {
    r->gpuPredicate=false;
    if (!p[0] && !p[1]) { r->culled=0; return 1; }
    if ((p[1]&~0xffu)!=0x10100) return 0;
    uintptr_t address=p[0]|((uintptr_t)(p[1]&255)<<32);
    uint64_t counters[16],visible=0;
    if (!runtime_memory_is_mapped(address,sizeof(counters))) return 0;
    if (!r->query && g3IndexedPredicateRun(next,left)) {
        int hit=gow3_ios_query(address,G3_TRY_GPU_PREDICATE);
        if (hit<0) return 0;
        if (hit) {
            r->gpuPredicate=true;
            r->culled=0;
            return 1;
        }
    }
    if (!gow3_ios_query(address,G3_TEST_PREDICATE)) return 0;
    runtime_memory_read_backing(address,counters,sizeof(counters));
    for (unsigned i=0;i<16;i+=2) {
        if (!(counters[i]&counters[i+1]&(1ull<<63))) return 0;
        visible|=counters[i+1]-counters[i];
    }
    r->culled=!visible;
    return 1;
}

typedef struct {
    Registers registers;
    const uint32_t *jobEnd;
    int queries;
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
    G3GnmStop stop;
#endif
} Replay;

// Only a terminal memory wait followed by a single, unconditional interrupt
// EOP can overlap its polling with GPU execution. The CP still consumes the
// actual word before scheduling the EOP. Never look across an IB boundary.
static bool finalLabelWait(const Replay *state,const uint32_t *words,uint32_t total,
                           uint32_t at,uint32_t length) {
    if (length!=7 || total-at!=13 || words+total!=state->jobEnd) return false;
    const uint32_t *w=words+at,*e=w+7;
    return w[0]==0xc0053c00 && w[1]==0x14 && !(w[2]&3) && !(w[3]>>16) &&
           w[5]==UINT32_MAX && e[0]==0xc0044700 && e[1]==0x504 &&
           (e[3]&0xffff0000)==0x22000000 && !(e[2]&3);
}

#if G3_TRACK_GUEST_EOP
// Only the single PM4 worker may create or consume this receipt. The caller
// checks eligibility before it issues the registered output's physical submit.
static _Thread_local const uint32_t *drainSuccessor;
bool g3CanDeferSlotDrain(void) { return !drainSuccessor && g3WorkerIngressJob()!=0; }
void g3DeferSlotDrain(const uint32_t *successor) { drainSuccessor=successor; }
#endif
static int strictBarriers,strictWaits,ps4ComputePair;
static bool strictBarrierObserved;
extern _Thread_local bool g3PS4ComputeEncoderOpen;
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
#define G3_PACKET_STOP(reason, opcode) do { \
    g3_gnm_packet_stop(&state->stop,G3_GNM_PACKET,0,at,opcode); \
    return reason; \
} while (0)
#else
#define G3_PACKET_STOP(reason, opcode) return reason
#endif
static const char *execute(void *opaque,const uint32_t *words,uint32_t total) {
    Replay *state=opaque;
    Registers *r=&state->registers;
    G3Draw pending;
    pending.address=0;
    for (uint32_t at=0;at<total;) {
        uint32_t header=words[at];
        if (header>>30==2) { ++at; continue; }
        uint32_t length=2+((header>>16)&0x3fff);
        if (header>>30!=3 || length>total-at) G3_PACKET_STOP("GNM malformed packet",-1);
        unsigned op=(header>>8)&255;
        const uint32_t *p=words+at+1;
        // Register mutations/NOPs between known compute dispatches are host
        // bookkeeping. Every other packet closes any deliberately open
        // encoder. Genuine waits, indirect-buffer reads and job seals keep
        // their original completion paths.
        if (ps4ComputePair && g3PS4ComputeEncoderOpen && op!=0x10 && op!=0x15 && op!=0x76 &&
            !gow3_ios_flush(G3_END_COMPUTE)) G3_PACKET_STOP("Metal 4 compute pair boundary",op);
#if G3_TRACK_GUEST_EOP
        bool paid=false;
        if (drainSuccessor && op!=0x10) {
            bool selected=drainSuccessor==words+at && (op==0x3c || op==0x50);
            drainSuccessor=NULL;
            // Preserve old timing of the guest memory/pending-label *read*.
            // Do not skip this payment even if the WAIT predicate now passes.
            if (!gow3_ios_flush(op==0x50 ? G3_DMA_WAIT : G3_WAIT_LABEL))
                G3_PACKET_STOP("Metal 4 delegated output completion",op);
            if (!selected) G3_PACKET_STOP("Metal 4 output successor mismatch",op);
            paid=true;
        }
#endif
        // Immediate labels can satisfy later work on the same queue.
        // CPU predicates independently check all in-flight query ranges.
        int ready=op==0x3c && !strictWaits && g3_queue_wait_ready(p,length-1);
        int wait=(op==0x3c && !ready) || op==0x50 ||
                 (strictWaits && (op==0x47 || op==0x48) && state->queries);
        int mode=!wait ? G3_END_PASS : op==0x3c ? G3_WAIT_LABEL :
                 op==0x50 ? G3_DMA_WAIT : G3_QUERY;
        // PS4 Native ComputeBarrierImpl only targets an open compute
        // encoder. Here each dispatch already closes its own encoder.
        // All encoder starts still use Device | ResourceAlias ordering.
        int boundary=op==0x58 || (op==0x46 && p[0]!=0x139);
#if G3_TRACK_GUEST_EOP
        if (paid && wait) wait=0; // no intervening guest operation since the guaranteed wait
#endif
        const bool forcedBoundary=strictBarriers && boundary;
        const bool flipWait=wait && mode==G3_WAIT_LABEL && !strictWaits && finalLabelWait(state,words,total,at,length);
        if (flipWait) {
            if (!gow3_ios_query(pointer(p+1),G3_WAIT_WORD))
                G3_PACKET_STOP("Metal 4 memory wait",op);
        } else if ((wait || forcedBoundary) && !gow3_ios_flush(mode))
            G3_PACKET_STOP("Metal 4 render pass completion",op);
        if (forcedBoundary && !wait && !strictBarrierObserved) {
            strictBarrierObserved=true;
            fprintf(stderr,"G3 strict barrier pass closed opcode=%#x\n",op);
        }
        switch (op) {
            case 0x10: case 0x28: case 0x58: break; /* NOP, context, acquire */
            case 0x12:
                memset(r,0,sizeof(*r));
                g3ResetDrawScissors(r->context);
                r->instances=1;
                r->dirty=ED_ALL_DYN;
                break;
            case 0x2a:
                if (length!=2) G3_PACKET_STOP("GNM INDEX_TYPE",op);
                r->index_type=p[0];
                break;
            case 0x2f: r->instances=p[0]; break;
            case 0x69: case 0x76: case 0x79: {
                uint32_t *regs=op==0x69 ? r->context : op==0x76 ? r->sh : r->uconfig;
                if (p[0]>=0x400 || length<3 || length-2>0x400-p[0]) G3_PACKET_STOP("GNM register range",op);
                unsigned dirty=op==0x69 ? changed_state(p[0],length-2) : 0;
                r->dirty|=g3WriteRegisters(regs+p[0],p+1,length-2,dirty);
                break;
            }
            case 0x20:
                if (length!=3 || !predicate(r,p,words+at+length,total-at-length)) G3_PACKET_STOP("GNM SET_PREDICATION",op);
                break;
            case 0x27: case 0x2d: {
                if ((header&1) && r->culled) break;
                int indexed=op==0x27;
                if (indexed) {
                    if (length!=6 || !pointer(p+1) || p[3]>p[0] || p[4]!=0) G3_PACKET_STOP("GNM DRAW_INDEX_2",op);
                } else if (length!=3 || p[1]!=2) G3_PACKET_STOP("GNM DRAW_INDEX_AUTO",op);
                const bool hadPrefix=pending.address!=0;
                const char *err=draw(r,indexed ? p[3] : p[0],indexed ? pointer(p+1) : 0,
                                     words+at+length,total-at-length,(header&1)!=0,&pending);
                if (err) G3_PACKET_STOP(err,op);
                if (hadPrefix && pending.address) G3_PACKET_STOP("Metal 4 unmatched post draw",op);
                break;
            }
            case 0x46: /* Cache boundary or ZPASS completion. */
                if (length==4 && p[0]==0x138 && p[1]==0x7fc00 && !p[2]) break;
                if (length==4 && p[0]==0x139) {
                    if (!zpass(r,pointer(p+1))) G3_PACKET_STOP("GNM ZPASS_DONE",op);
                    state->queries=1;
                    break;
                }
                if (length!=2 || (p[0]!=0x716 && p[0]!=0x72a && p[0]!=0x72c)) G3_PACKET_STOP("GNM EVENT_WRITE",op);
                break;
            case 0x3c: {
                if (length!=7) G3_PACKET_STOP("GNM WAIT_REG_MEM",op);
#if G3_PLAY_ASPECT
                if (flipWait && g3ProducerTimes.started) g3ProducerTimes.flipStart=g3ProducerNow();
#endif
                const char *result=ready ? NULL : wait_memory(p,flipWait);
#if G3_PLAY_ASPECT
                if (flipWait && g3ProducerTimes.started) g3ProducerTimes.flipEnd=g3ProducerNow();
#endif
                if (result) G3_PACKET_STOP(result,op);
                break;
            }
            case 0x15: {
                if (length!=5 || (header&1)) G3_PACKET_STOP("GNM DISPATCH_DIRECT",op);
                const char *err=dispatch_direct(r,p);
                if (err) G3_PACKET_STOP(err,op);
                break;
            }
            case 0x50: {
                G3Dma transfer;
                if (!g3DecodeDma(p,length-1,&transfer) || (transfer.size && !gow3_ios_dma(transfer)))
                    G3_PACKET_STOP("GNM DMA_DATA",op);
                break;
            }
            case 0x48:
                if (length!=5 || p[0]!=0x62f || (p[2]>>16)!=0x4000 ||
                    !gow3_ios_release((G3Release){p[1]|((uintptr_t)(p[2]&0xffff)<<32),p[3],1,0}))
                    G3_PACKET_STOP("GNM EVENT_WRITE_EOS",op);
                break;
            case 0x47:
#if G3_AIR_NATIVE_METADATA
                {
                    const G3AirEopAudit a=g3AirEopAudit(op,length,p);
#if G3_AIR_NATIVE_AFTER_RECT
                    const uintptr_t label=a.complete ? p[1]|((uintptr_t)(p[2]&0xffff)<<32) : 0;
                    const G3AirWaitProof successor=a.complete && a.source==1 && a.address_present
                        ? g3AirWaitSuccessor(words+at+length,total-at-length,label,p[3]) : G3AirWaitNone;
                    const uint64_t authorized=g3Air1680BoundaryEop(a,label,successor);
#if G3_AIR_NATIVE_STOCK_SIGNAL
                    if (authorized) {
                        const int released=finish_event(p);
                        g3Air1680DisarmStockSignal();
                        if (released) break; // stock queue now owns this one genuine signal
                        G3_PACKET_STOP("Air 1680 stock ordered signal rejected",op);
                    }
#else
                    (void)authorized;
#endif
#else
                    const uint64_t epoch=g3AirNativeRegistrationEpoch();
                    if (epoch && a.complete)
                        fprintf(stderr,G3_AIR_NATIVE_TAG " eop words=%u event=%u index=%u source=%u interrupt=%u generation=%llu\n",
                            a.packet_dwords,a.event_type,a.event_index,a.source,a.interrupt,(unsigned long long)epoch);
#endif
                    G3_PACKET_STOP(G3_AIR_NATIVE_OBSERVED_EOP,op);
                }
#endif
#if G3_AIR_WIDE_NEXT_BOUNDARY
                {
                    const G3AirEopAudit a=g3AirEopAudit(op,length,p);
                    const uintptr_t label=a.complete ? p[1]|((uintptr_t)(p[2]&0xffff)<<32) : 0;
                    const G3AirWaitProof successor=g3AirEopExactShape(a) ?
                        g3AirWaitSuccessor(words+at+length,total-at-length,label,p[3]):G3AirWaitNone;
                    const uint64_t epoch=runtime_memory_metal_generation();
                    if(g3AirEopExactShape(a) && atomic_load_explicit(&airWideDrained,memory_order_acquire))
                        airRetainEopIdentity(label,p[3],epoch);
                    g3AirEopAuditPacket(a,epoch,label,successor);
                }
#endif
                if (length!=6 || !finish_event(p)) G3_PACKET_STOP("GNM EVENT_WRITE_EOP",op);
                break;
            default:
                fprintf(stderr,"GNM: unsupported opcode %#x at %u\n",op,at);
                G3_PACKET_STOP("GNM opcode",op);
        }
        at+=length;
    }
    return pending.address ? "Metal 4 missing post draw" : NULL;
}
#undef G3_PACKET_STOP

/* Submit copies commands, then returns to the guest event loop. In
 * particular WAIT_REG_MEM can depend on the submitting CPU thread consuming
 * the preceding flip. A synchronous implementation deadlocks there. */
typedef struct {
    G3PM4Item work;
#if G3_PLAY_ASPECT
    double entered,drainedAt,posted;
#endif
    uint32_t total;
#if G3_AIR_WIDE_NEXT_BOUNDARY
    uint64_t airRank;
#endif
#if G3_TRACK_GUEST_EOP
    uint64_t ingress;
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    uint64_t enqueued;
#endif
    uint32_t words[];
} Submission;

static dispatch_queue_t ring;
static bool dedicatedPM4;
static pthread_once_t once=PTHREAD_ONCE_INIT;
static atomic_int failed;
void g3_submit_failed(void) { atomic_store(&failed,1); }
static atomic_int boundary;
static int trace,profile;
static _Atomic uint64_t submitted;
static uint64_t finished;
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
static bool provenance,initiatedQueue;
static G3GnmProvenance gnmBatch;
static unsigned provenanceJobs;
static void gnmReportProvenance(void) {
    if (++provenanceJobs%60) return;
    int rel=0,queueRel=0;
    qos_class_t qos=QOS_CLASS_UNSPECIFIED;
    int qosError=pthread_get_qos_class_np(pthread_self(), &qos, &rel);
    unsigned queueQos=dedicatedPM4 ? 0 : (unsigned)dispatch_queue_get_qos_class(ring,&queueRel);
    thread_extended_info_data_t extended;
    mach_msg_type_number_t count=THREAD_EXTENDED_INFO_COUNT;
    thread_t thread=mach_thread_self();
    kern_return_t info=thread_info(thread,THREAD_EXTENDED_INFO,(thread_info_t)&extended,&count);
    mach_port_deallocate(mach_task_self(),thread);
    g3_mobile_log("first-battle-gnm-worker arm=%s jobs=%u valid=%u dropped=%u queue_qos=%u queue_rel=%d worker_qos=%u worker_rel=%d current_pri=%d base_pri=%d policy=%d dcb_bytes=%llu enqueue_ns=%llu wall_ns=%llu cpu_ns=%llu non_cpu_ns=%llu max_enqueue_ns=%llu max_wall_ns=%llu",
        initiatedQueue ? "user-initiated" : "default", provenanceJobs, gnmBatch.count,gnmBatch.clockDropped,
        queueQos,queueRel,qosError ? 0u : (unsigned)qos,qosError ? 0 : rel,info==KERN_SUCCESS ? extended.pth_curpri : -1,
        info==KERN_SUCCESS ? extended.pth_priority : -1,info==KERN_SUCCESS ? extended.pth_policy : -1,
        (unsigned long long)gnmBatch.bytes,(unsigned long long)gnmBatch.queued,(unsigned long long)gnmBatch.wall,
        (unsigned long long)gnmBatch.cpu,(unsigned long long)gnmBatch.nonCPU,
        (unsigned long long)gnmBatch.maxQueued,(unsigned long long)gnmBatch.maxWall);
    gnmBatch=(G3GnmProvenance){0};
}
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
_Atomic bool g3PhaseEnabled;
_Thread_local G3PhaseJob g3PhaseJob;
static _Atomic uint64_t phaseEvictions;
static uint64_t phaseWindowMetrics[GPCounterCount],phaseWindowCpu[GPTimerCount],phaseWindowSamples[GPTimerCount];
static uint64_t phaseJobOrdinal;
static _Atomic unsigned phaseFreshOutputs;
static pthread_mutex_t phaseLock=PTHREAD_MUTEX_INITIALIZER;
static _Thread_local uint64_t phaseJobWallStart,phaseJobCpuStart;
static G3PhaseMaterial phaseHistory[G3PhaseHistorySlots];

void g3PhaseStartJob(void) {
    if (!atomic_load_explicit(&g3PhaseEnabled,memory_order_relaxed)) return;
    g3PhaseJob=(G3PhaseJob){.active=true,.sampled=++phaseJobOrdinal%G3PhaseStride==1};
    phaseJobWallStart=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    phaseJobCpuStart=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
}
void g3PhaseFinishJob(uint64_t bytes) {
    if (!g3PhaseActive()) return;
    g3PhaseJob.metrics[GPJobCpu]=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)-phaseJobCpuStart;
    g3PhaseJob.metrics[GPJobWall]=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-phaseJobWallStart;
    g3PhaseJob.metrics[GPJobs]=1;
    g3PhaseJob.metrics[GPDcbBytes]=bytes;
    pthread_mutex_lock(&phaseLock);
    for (unsigned i=0;i<GPCounterCount;++i) phaseWindowMetrics[i]+=g3PhaseJob.metrics[i];
    for (unsigned i=0;i<GPTimerCount;++i) {
        phaseWindowCpu[i]+=g3PhaseJob.cpu[i]; phaseWindowSamples[i]+=g3PhaseJob.timed[i];
    }
    pthread_mutex_unlock(&phaseLock);
    g3PhaseJob.active=false;
}
void g3PhaseEvicted(void) {
    if (atomic_load_explicit(&g3PhaseEnabled,memory_order_relaxed))
        atomic_fetch_add_explicit(&phaseEvictions,1,memory_order_relaxed);
}
static G3PhaseMaterial *materialSlot(const uint32_t *key,uint64_t generation) {
    return &phaseHistory[g3PhaseMaterialIndex(key,generation)];
}
void g3PhaseMaterialMiss(const uint32_t *key,uint64_t generation,bool hasObject,bool valid) {
    if (!g3PhaseActive()) return;
    if (valid) { g3PhaseJob.metrics[GPMatHit]++; return; }
    g3PhaseJob.metrics[GPMatMiss]++;
    if (hasObject) g3PhaseJob.metrics[GPMatInvalid]++;
    else {
        G3PhaseMaterial *p=materialSlot(key,generation);
        if (g3PhaseMaterialExact(p,key,generation) && p->tracked) g3PhaseJob.metrics[GPMatNoObjectSeen]++;
    }
}
void g3PhaseMaterialUpload(const uint32_t *key,uint64_t generation,uint64_t bytes,bool tracked) {
    if (!g3PhaseActive()) return;
    g3PhaseJob.metrics[GPMatUpload]++;
    g3PhaseJob.metrics[GPMatUploadBytes]+=bytes;
    if (!tracked) g3PhaseJob.metrics[GPMatTrackFailed]++;
    if (!generation || (generation&1)) return;
    G3PhaseMaterial *p=materialSlot(key,generation);
    if (g3PhaseMaterialExact(p,key,generation)) {
        g3PhaseJob.metrics[GPMatRepeat]++; g3PhaseJob.metrics[GPMatRepeatBytes]+=bytes;
    }
    memcpy(p->words,key,sizeof(p->words)); p->set=true; p->generation=generation; p->tracked=tracked;
}
#define GV(metric) ((unsigned long long)m[metric])
void g3PhaseRendered(void) {
    if (!atomic_load_explicit(&g3PhaseEnabled,memory_order_relaxed)) return;
    unsigned total=atomic_fetch_add_explicit(&phaseFreshOutputs,1,memory_order_relaxed)+1;
    if (!g3PhaseFreshWindow(total)) return;
    uint64_t m[GPCounterCount],cpu[GPTimerCount],n[GPTimerCount];
    uint64_t evicted=atomic_exchange_explicit(&phaseEvictions,0,memory_order_relaxed);
    pthread_mutex_lock(&phaseLock);
    memcpy(m,phaseWindowMetrics,sizeof(m)); memcpy(cpu,phaseWindowCpu,sizeof(cpu)); memcpy(n,phaseWindowSamples,sizeof(n));
    memset(phaseWindowMetrics,0,sizeof(m)); memset(phaseWindowCpu,0,sizeof(cpu)); memset(phaseWindowSamples,0,sizeof(n));
    pthread_mutex_unlock(&phaseLock);
    g3_mobile_log("phase-worker fresh=%u jobs=%llu dcb_bytes=%llu successful_draw_callbacks=%llu thread_cpu_ns=%llu wall_ns=%llu cpu_ms_per_1000_draws=%.3f",
        total,GV(GPJobs),GV(GPDcbBytes),GV(GPDraws),GV(GPJobCpu),GV(GPJobWall),
        m[GPDraws] ? (double)m[GPJobCpu]/m[GPDraws]/1000.0 : 0.0);
    g3_mobile_log("phase-layout fresh=%u layout_calls=%llu descriptor_reads=%llu descriptor_bytes=%llu bind_calls=%llu uniform_probes=%llu compared_requested_bytes=%llu uniform_hits=%llu uniform_misses=%llu uniform_copies=%llu uniform_copy_requested_bytes=%llu",
        total,GV(GPLayout),GV(GPLayoutRead),GV(GPLayoutBytes),GV(GPBind),GV(GPUniformProbe),GV(GPUniformProbeBytes),
        GV(GPUniformHit),GV(GPUniformMiss),GV(GPUniformCopy),GV(GPUniformCopyBytes));
    g3_mobile_log("phase-material fresh=%u sampled_cache_hits=%llu misses=%llu stale_present=%llu seen_enrolled_but_absent=%llu confirmed_eviction_callbacks=%llu untracked_uploads=%llu successful_uploads=%llu upload_payload_bytes=%llu repeated_exact_descriptor_uploads=%llu repeated_payload_bytes=%llu",
        total,GV(GPMatHit),GV(GPMatMiss),GV(GPMatInvalid),GV(GPMatNoObjectSeen),(unsigned long long)evicted,
        GV(GPMatTrackFailed),GV(GPMatUpload),GV(GPMatUploadBytes),GV(GPMatRepeat),GV(GPMatRepeatBytes));
    g3_mobile_log("phase-arena-pso fresh=%u allocs=%llu requested_bytes=%llu aligned_bytes=%llu new_pages=%llu page_bytes=%llu snapshot_reads=%llu snapshot_bytes=%llu zero_bytes=%llu pso_local_hits=%llu pso_shared_hits=%llu pso_archive_hits=%llu pso_miss=%llu pso_created=%llu pso_waited=%llu",
        total,GV(GPArenaAlloc),GV(GPArenaAsked),GV(GPArenaAligned),GV(GPArenaPages),GV(GPArenaPageBytes),
        GV(GPSnapshotRead),GV(GPSnapshotBytes),GV(GPZeroBytes),GV(GPPsoLocalHit),GV(GPPsoSharedHit),GV(GPPsoArchiveHit),GV(GPPsoMiss),GV(GPPsoCreated),GV(GPPsoWait));
    static const char *const names[]={"layout","descriptor-read","bind","uniform-compare","uniform-copy","detile","replace-region","arena","pso-build","pso-condition-wait"};
    for (unsigned i=0;i<GPTimerCount;++i) if(n[i])
        g3_mobile_log("phase-time-sample fresh=%u kind=%s clock=%s n=%llu elapsed_ns=%llu",total,names[i],i==GTPsoWait ? "wall" : "thread-cpu",
            (unsigned long long)n[i],(unsigned long long)cpu[i]);
}
#undef GV
#endif

static bool elevatedSubmitQoS;
static bool submitterQos; // chosen with G3_THREAD_QOS: leave it alone

static void make_ring(void) {
    trace=getenv("G3_GNM_TRACE")!=NULL;
    ps4ComputePair=g3RenderFlag("G3_PS4_COMPUTE_PAIR");
    strictWaits=g3RenderFlag("G3_STRICT_WAITS");
    strictBarriers=g3RenderFlag("G3_STRICT_BARRIERS");
#if G3_PLAY_ASPECT
    joinExposure=g3RenderSwitch("G3_EXPOSURE_TAIL",true) && !strictWaits && !strictBarriers &&
        !g3_render_readback_enabled(getenv("G3_RENDER_READBACK_PROBE"));
    joinFills=g3RenderSwitch("G3_FILL_PAIR",true) && !strictWaits && !strictBarriers &&
        !g3_render_readback_enabled(getenv("G3_RENDER_READBACK_PROBE")) &&
        !g3RenderFlag("G3_EOP_SNAPSHOT") && !g3RenderFlag("G3_EOP_MOBILE_CONTROL");
    joinOutput=g3RenderSwitch("G3_OUTPUT_PASS",true) && !strictWaits && !strictBarriers &&
        !g3_render_readback_enabled(getenv("G3_RENDER_READBACK_PROBE")) &&
        g3SwitchValue(getenv("G3_MAC_WRITER_EXPERIMENT"))!=0 && !g3RenderFlag("G3_EOP_MOBILE_CONTROL") &&
        !g3RenderFlag("G3_EOP_SNAPSHOT") && g3SwitchValue(getenv("G3_COMMON_COLOR_LOAD"))!=0;
#endif
    fprintf(stderr,"G3 strict barriers=%s\n",strictBarriers ? "on" : "off");
    profile=g3RenderFlag("G3_METAL_STATS");
    dispatch_queue_attr_t attr=DISPATCH_QUEUE_SERIAL;
    elevatedSubmitQoS=g3RenderFlag("PS4_GNM_CP_QOS");
    submitterQos=g3_thread_qos("GNM guest entry",QOS_CLASS_UNSPECIFIED)!=QOS_CLASS_UNSPECIFIED;
    if (elevatedSubmitQoS)
        attr=dispatch_queue_attr_make_with_qos_class(attr,g3_thread_qos("gnm",QOS_CLASS_USER_INTERACTIVE),0);
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    atomic_store(&g3PhaseEnabled,g3_mobile_env_flag("G3_METAL_PHASE_STATS") &&
        !g3_mobile_env_flag("G3_GNM_QOS_USER_INITIATED"));
    if (atomic_load(&g3PhaseEnabled)) g3_mobile_log("phase-experiment enabled=1 rendered_window=60 job_sample_stride=16 event_sample_stride=16");
    provenance=g3_mobile_env_flag("G3_GNM_CPU_PROVENANCE");
    initiatedQueue=provenance && g3_mobile_env_flag("G3_GNM_QOS_USER_INITIATED");
    if (initiatedQueue) attr=dispatch_queue_attr_make_with_qos_class(attr,QOS_CLASS_USER_INITIATED,0);
#endif
    dedicatedPM4=g3RenderFlag("G3_PM4_THREAD");
    if (dedicatedPM4) {
        qos_class_t qos=elevatedSubmitQoS ? QOS_CLASS_USER_INTERACTIVE : QOS_CLASS_DEFAULT;
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        if (initiatedQueue) qos=QOS_CLASS_USER_INITIATED;
#endif
        g3PM4Start(qos);
    } else {
        ring=dispatch_queue_create("org.gow3pc.ios.gnm",attr);
    }
}

#if G3_TRACK_GUEST_EOP
static pthread_mutex_t admission=PTHREAD_MUTEX_INITIALIZER;
static uint64_t ingress,retiredIngress,openIngress;
void g3ObservedWorkerState(uint64_t *retired,uint64_t *open) {
    pthread_mutex_lock(&admission); *retired=retiredIngress; *open=openIngress;
    pthread_mutex_unlock(&admission);
}
static _Thread_local uint64_t currentIngress;
uint64_t g3CurrentIngress(void) {
    pthread_mutex_lock(&admission); uint64_t prefix=ingress; pthread_mutex_unlock(&admission);
    return prefix;
}
uint64_t g3WorkerIngressJob(void) { return currentIngress; }
#endif
static void process(void *opaque) {
    Submission *job=opaque;
#if G3_PLAY_ASPECT
    // Only the serial PM4 executor reads or updates the previous wait.
    static double lastFlipStart,lastFlipEnd;
    if (profile) g3ProducerTimes=(G3ProducerTimes){
        .enter=job->entered,.drained=job->drainedAt,.posted=job->posted,.started=g3ProducerNow(),
        .priorFlipStart=lastFlipStart,.priorFlipEnd=lastFlipEnd};
#endif
#if G3_AIR_WIDE_NEXT_BOUNDARY
    airWorkerRank=job->airRank;
#endif
#if G3_TRACK_GUEST_EOP
    if (g3EopTraceEnabled) {
        currentIngress=job->ingress;
        pthread_mutex_lock(&admission); openIngress=currentIngress; pthread_mutex_unlock(&admission);
    }
    int retiredOK=0;
#endif
    if (!atomic_load(&failed) && !gow3_ios_stopping()) {
#if TARGET_OS_IOS
        const uint64_t wallStart=profile ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        uint64_t started=provenance ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
        uint64_t start=(profile || provenance) ? clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) : 0;
#else
        uint64_t start=profile ? clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) : 0;
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        g3PhaseStartJob();
#endif
        Replay state={.registers.instances=1,.jobEnd=job->words+job->total};
        g3ResetDrawScissors(state.registers.context);
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
        // This worker is serial. Count only jobs that enter the real executor,
        // independent of profiling or the diagnostic-only guest EOP ledger.
        static uint64_t replaySequence;
        if (replaySequence<UINT64_MAX) ++replaySequence;
        G3GnmStop *stop=&state.stop;
#else
        G3GnmStop *stop=NULL;
#endif
#if TARGET_OS_IOS
        g3_render_depth_begin_job(replaySequence);
#endif
#if defined(G3_HOST_EOP_PROBE)
        g3FixedBegin(currentIngress,(uint64_t)job->total*4);
#endif
        const char *err=g3_walk(&state,job->words,job->total,execute,stop);
#if G3_TRACK_GUEST_EOP
        if (drainSuccessor) {
            drainSuccessor=NULL;
            if (!gow3_ios_flush(G3_WAIT_LABEL) || !err) {
                err="Metal 4 missing output successor";
                if (stop) *stop=(G3GnmStop){.site=G3_GNM_SUBMIT};
            }
        }
#endif
        if (!err && state.registers.query) {
            err="GNM unfinished visibility query";
            if (stop) *stop=(G3GnmStop){.site=G3_GNM_QUERY_FINALIZE};
        }
        if (!err && !gow3_ios_flush(state.queries && strictWaits ? G3_QUERY : G3_SEAL)) {
            err="Metal 4 submission completion";
            if (stop) *stop=(G3GnmStop){.site=G3_GNM_SUBMIT};
        }
        if (err && ps4ComputePair && g3PS4ComputeEncoderOpen)
            (void)gow3_ios_flush(G3_END_COMPUTE);
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        g3PhaseFinishJob((uint64_t)job->total*4);
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        uint64_t cpuElapsed=(profile || provenance) ? clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)-start : 0;
        if (provenance) {
            g3GnmSample(&gnmBatch,(uint64_t)job->total*4,job->enqueued,started,
                        clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW),cpuElapsed);
            gnmReportProvenance();
        }
#else
        uint64_t cpuElapsed=profile ? clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)-start : 0;
#endif
        if (profile) {
            static unsigned jobs;
            static uint64_t cpu;
#if TARGET_OS_IOS
            static uint64_t wall;
            wall+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-wallStart;
#endif
            cpu+=cpuElapsed;
            if (++jobs%60==0) {
#if TARGET_OS_IOS
                g3_mobile_log("GNM worker CPU %.2f ms/job over last 60 submissions; worker wall %.2f ms/job",
                              cpu/6e7,wall/6e7);
                wall=0;
#else
                printf("GNM worker CPU %.2f ms/job over last 60 submissions\n",cpu/6e7);
#endif
                cpu=0;
            }
        }
        if (trace) fprintf(stderr,"GNM done %llu words=%u %s\n",++finished,job->total,err ?: "ok");
#if G3_TRACK_GUEST_EOP
        retiredOK=!err;
#endif
        if (err && err!=waitCancelled) {
            atomic_store(&failed,1);
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
            g3_mobile_log_gnm_stop(stop,err,replaySequence);
#endif
            fprintf(stderr,"GNM worker stopped: %s\n",err);
#if TARGET_OS_IOS
            gow3_ios_post_packet_stop(err,replaySequence,stop);
#else
            gow3_ios_post_stop(err);
#endif
        }
    }
#if G3_PLAY_ASPECT
    if (profile) {
        lastFlipStart=g3ProducerTimes.flipStart;
        lastFlipEnd=g3ProducerTimes.flipEnd;
        g3ProducerTimes=(G3ProducerTimes){0};
    }
#endif
    free(job);
#if G3_TRACK_GUEST_EOP
    if (g3EopTraceEnabled) {
        pthread_mutex_lock(&admission);
        if (retiredOK && currentIngress && retiredIngress==currentIngress-1) retiredIngress=currentIngress;
        openIngress=0; pthread_mutex_unlock(&admission);
        currentIngress=0;
    }
#endif
}

static void drained(void *unused) {
    (void)unused;
#if G3_PLAY_ASPECT
    // Ordered after every PM4 submission of the previous frame and before
    // any of the next. Scanout runs independently on the fixed VideoOut.
    if (!atomic_load(&failed) && !gow3_ios_flush(G3_FRAME_START))
        gow3_ios_post_stop("Metal 4 scene resize failed");
#endif
}

int32_t g3_submit_done(void) {
    atomic_store(&boundary,1);
    return 0;
}

int32_t g3_submit(uint32_t count,const uint32_t **buffers,const uint32_t *sizes,
                  const uint32_t **constants,const uint32_t *constant_sizes) {
    int32_t invalid=g3ValidateSubmit(count,buffers,sizes,constants,constant_sizes);
    if (invalid) {
        fprintf(stderr,"GNM invalid command array count=%u\n",count);
        return (int32_t)0x80d11000;
    }
    pthread_once(&once,make_ring);
#if G3_PLAY_ASPECT
    const double entered=profile ? g3ProducerNow() : 0;
#endif
    if (elevatedSubmitQoS && !submitterQos) gnm_raise_submit_thread_qos();
    if (atomic_exchange(&boundary,0)) {
        if (dedicatedPM4) g3PM4Post(NULL,NULL,drained);
        else dispatch_sync_f(ring,NULL,drained);
    }
    if (atomic_load(&failed) || gow3_ios_stopping()) return (int32_t)0x80d11000;
    if (!count) return 0;
#if G3_PLAY_ASPECT
    const double drainedAt=profile ? g3ProducerNow() : 0;
#endif
    size_t bytes=0;
    for (uint32_t i=0;i<count;i++) {
        if (!buffers[i] || sizes[i]%4 || bytes+sizes[i]>(uint64_t)UINT32_MAX*4 ||
            (uintptr_t)buffers[i]>UINTPTR_MAX-sizes[i] ||
            !runtime_memory_is_mapped((uintptr_t)buffers[i],sizes[i])) {
            fprintf(stderr,"GNM rejected buffer %u/%u addr=%p bytes=%u\n",i,count,buffers[i],sizes[i]);
            return (int32_t)0x80d11000;
        }
        if (constants && constant_sizes && constant_sizes[i]) gow3_ios_missing("GNM constant commands");
        bytes+=sizes[i];
    }
    Submission *job=malloc(sizeof(*job)+bytes);
    if (!job) gow3_ios_stop("GNM memory allocation");
    job->total=0;
#if G3_AIR_WIDE_NEXT_BOUNDARY
    const uint64_t airCopyEpoch=runtime_memory_metal_generation();
#endif
    for (uint32_t i=0;i<count;i++) {
        runtime_memory_read_backing((uintptr_t)buffers[i],job->words+job->total,sizes[i]);
        job->total+=sizes[i]/4;
    }
    if (trace) fprintf(stderr,"GNM submit %llu dcb=%u bytes=%zu\n",++submitted,count,bytes);
#ifdef G3_IOS_FIRST_BATTLE
    g3FirstBattleDidSubmit(bytes);
#endif
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    job->enqueued=provenance ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0;
#endif
#if G3_TRACK_GUEST_EOP
    const int track=g3EopTraceEnabled;
    if (track) {
        pthread_mutex_lock(&admission);
        job->ingress=ingress<UINT64_MAX ? ++ingress : 0;
    }
#endif
#if G3_AIR_WIDE_NEXT_BOUNDARY
    pthread_mutex_lock(&airIngressLock);
    job->airRank=airIngressRank==UINT64_MAX ? 0:++airIngressRank;
    if(job->airRank) {
        AirIngressReceipt *r=&airIngressHistory[job->airRank%8];
        const uint64_t current=runtime_memory_metal_generation();
        const uint64_t stable=!(airCopyEpoch&1) && airCopyEpoch==current ? current:0;
        *r=(AirIngressReceipt){job->airRank,stable,g3AirWaitIngress(job->words,job->total)};
        airObserveLater(r);
    }
#endif
#if G3_PLAY_ASPECT
    if (profile) {
        job->entered=entered;
        job->drainedAt=drainedAt;
        job->posted=g3ProducerNow();
    }
#endif
    if (dedicatedPM4) g3PM4Post(&job->work,job,process);
    else dispatch_async_f(ring,job,process);
#if G3_AIR_WIDE_NEXT_BOUNDARY
    pthread_mutex_unlock(&airIngressLock);
#endif
#if G3_TRACK_GUEST_EOP
    if (track) pthread_mutex_unlock(&admission);
#endif
    return 0;
}
