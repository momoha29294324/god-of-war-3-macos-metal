// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
typedef struct {
    unsigned packet_dwords,event_type,event_index,source,interrupt;
    bool complete,release_shape,address_present,address_aligned;
} G3AirEopAudit;
/* length includes the PM4 header. Do not inspect unavailable payload DWORDs
 * and never retain the guest address or opaque EOP value in the audit. */
static inline G3AirEopAudit g3AirEopAudit(unsigned opcode,unsigned length,const uint32_t *p) {
    G3AirEopAudit a={.packet_dwords=length};
    if(opcode!=0x47 || length!=6 || !p)return a;
    a.complete=true;
    a.event_type=p[0]&63;
    a.event_index=(p[0]>>8)&15;
    a.source=p[2]>>29;
    a.interrupt=(p[2]>>24)&3;
    a.release_shape=a.interrupt!=3 && (a.interrupt!=1 || !a.source) && a.source<=4;
    a.address_present=p[1] || (p[2]&0xffff);
    a.address_aligned=!(p[1]&7);
    return a;
}
// A valid four-byte source is necessary, not label ownership. Capture
// event/index without assuming a previously observed width's event shape.
static inline bool g3AirEopMayInspect4(G3AirEopAudit a,uint64_t epoch) {
    return epoch && !(epoch&1) && a.complete && a.release_shape &&
        a.source==1 && a.address_present && a.address_aligned;
}
typedef enum {G3AirLabelUnknown,G3AirLabelStale,G3AirLabelAbsent,G3AirLabelReadOnly,
              G3AirLabelScanoutOverlap,G3AirLabelMappedUnproven} G3AirLabelProof;
static inline bool g3AirEopExactShape(G3AirEopAudit a) {
    return a.complete && a.packet_dwords==6 && a.event_type==4 && a.event_index==5 &&
           a.source==1 && a.interrupt==2 && a.release_shape && a.address_present && a.address_aligned;
}
static inline bool g3AirBlankExact(int handle,int slot,int mode,bool active,bool drained,uint64_t e,uint64_t current) {
    return handle==1 && slot==-1 && mode==1 && active && drained && e && !(e&1) && current==e;
}
static inline bool g3AirEopEligible(G3AirEopAudit a,bool active,bool drained,uint64_t e,uint64_t current) {
    return g3AirEopExactShape(a) && active && drained && e && !(e&1) && current==e;
}
typedef struct { unsigned mapping, protection, owner_type, owner_count; } G3AirLabelOwner;
static inline void g3AirObserveOwner(G3AirLabelOwner *owner,bool used,uint64_t loc,uint64_t start,uint64_t size,unsigned type) {
    if(!owner || !used || loc<start || loc-start>size || size-(loc-start)<4)return;
    if(++owner->owner_count==1)owner->owner_type=type;
    else owner->owner_type=0;
}
/* Observation only: the exact immediately following packet from this
 * already bounded replay span. No IB descent or guest memory access. */
typedef enum {G3AirWaitNone,G3AirWaitOther,G3AirWaitMalformed,G3AirWaitDifferent,
              G3AirWaitSameNotSatisfied,G3AirWaitSameSatisfied} G3AirWaitProof;
static inline G3AirWaitProof g3AirWaitSuccessor(const uint32_t *words,unsigned count,
                                               uint64_t label,uint32_t written) {
    if(!words || !count)return G3AirWaitNone;
    const uint32_t h=words[0];
    if(h>>30!=3 || ((h>>8)&255)!=0x3c)return G3AirWaitOther;
    if(count<7 || 2+((h>>16)&0x3fff)!=7)return G3AirWaitMalformed;
    const uint32_t *p=words+1;
    if((p[0]!=0x14 && p[0]!=0x13) || (p[1]&3) || (p[2]>>16) || !p[4])
        return G3AirWaitMalformed;
    if((p[1]|((uint64_t)p[2]<<32))!=label)return G3AirWaitDifferent;
    return (((written&p[4])==p[3])==(p[0]==0x13)) ? G3AirWaitSameSatisfied:G3AirWaitSameNotSatisfied;
}
enum { G3AirWaitMaxCandidates=8, G3AirWaitMaxScanWords=2048 };
typedef struct { uint32_t wait[G3AirWaitMaxCandidates][7]; unsigned count; bool complete; } G3AirWaitCandidates;
static inline G3AirWaitCandidates g3AirWaitIngress(const uint32_t *words,unsigned n) {
    G3AirWaitCandidates r={0};
    if(!words || n>G3AirWaitMaxScanWords)return r;
    for(unsigned i=0;i<n;) {
        const uint32_t h=words[i];
        if(h>>30==2){++i;continue;}
        const unsigned len=2+((h>>16)&0x3fff);
        if(h>>30!=3 || len>n-i)return r;
        if(((h>>8)&255)==0x3c && len==7) {
            if(r.count==G3AirWaitMaxCandidates)return r;
            for(unsigned j=0;j<7;j++)r.wait[r.count][j]=words[i+j];
            ++r.count;
        }
        i+=len;
    }
    r.complete=true;
    return r;
}
#if G3_AIR_WIDE_NEXT_BOUNDARY
void g3AirEopAuditPacket(G3AirEopAudit audit,uint64_t epoch,uintptr_t label,G3AirWaitProof successor);
G3AirLabelProof g3AirEopLabelProof(uintptr_t label,const uintptr_t slots[3],uint64_t epoch,G3AirLabelOwner *owner);
#endif
