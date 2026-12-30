// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
// Audit only, never executes an IB, resolves predicates, or follows guest
// pointers. Recognize an interrupt directly in the current owned PM4 chunk;
// a job-end, branch or other command must remain unknown.
static inline int g3LinearEop(const uint32_t *p,uint32_t n) {
    while (p && n) {
        uint32_t h=*p;
        if ((h>>30)==2) { ++p; --n; continue; }
        uint32_t l=2+((h>>16)&0x3fff), op=(h>>8)&255;
        if ((h>>30)!=3 || l>n || (h&1)) return -2;
        if (op==0x47 && l==6) {
            unsigned src=p[3]>>29,irq=(p[3]>>24)&3;
            return src<=4 && (irq==2 || (irq==1 && !src)) ? 1 : -(int)(op+16);
        }
        if (op!=0x10 && op!=0x12 && op!=0x28 && op!=0x2a && op!=0x2f &&
            op!=0x69 && op!=0x76 && op!=0x79) return -(int)(op+16);
        p+=l; n-=l;
    }
    return 0;
}

// The original draw has already finished encoding. A debt may span Type-2
// padding and unconditional PM4 NOP only. It never escapes this owned chunk
// or crosses register state, guest memory access, draw, dispatch, event or IB.
static inline const uint32_t *g3NextHostDrain(const uint32_t *p,uint32_t n) {
    while (p && n) {
        uint32_t h=*p;
        if ((h>>30)==2) { ++p; --n; continue; }
        uint32_t l=2+((h>>16)&0x3fff),op=(h>>8)&255;
        if ((h>>30)!=3 || l>n || (h&1)) return 0;
        if (op==0x3c && l==7) return p;
        if (op==0x50 && l==7) return p;
        if (op!=0x10) return 0;
        p+=l; n-=l;
    }
    return 0;
}

#if defined(G3_HOST_EOP_PROBE)
#include <stdio.h>
#include <string.h>
// Host-only inspection of decoded operator *kinds*. Never record game commands,
// addresses, payloads or pixels. Stops at the current immutable chunk's end.
static inline void g3EopTailKinds(const uint32_t *p,uint32_t n,char out[256]) {
    char *s=out; size_t left=256;
    *s=0;
    for (unsigned k=0;p && n && k<12;) {
        uint32_t h=*p;
        if ((h>>30)==2) { ++p;--n;continue; }
        uint32_t l=2+((h>>16)&0x3fff),op=(h>>8)&255;
        if ((h>>30)!=3 || l>n) break;
        char kind[32]={0};
        if (op==0x46 && l>=2) snprintf(kind,sizeof(kind),"46:%x",p[1]);
        else if (op==0x47 && l==6)
            snprintf(kind,sizeof(kind),"47:s%u:i%u",p[3]>>29,(p[3]>>24)&3);
        else if (op==0x3c && l==7) snprintf(kind,sizeof(kind),"3c:f%x",p[1]);
        else if (op!=0x10 && op!=0x12 && op!=0x28 && op!=0x2a && op!=0x2f &&
                 op!=0x69 && op!=0x76 && op!=0x79) snprintf(kind,sizeof(kind),"%02x",op);
        if (*kind) {
            int w=snprintf(s,left,"%s%s",k?"/":"",kind);
            if (w<0 || (size_t)w>=left) break;
            s+=w;left-=w;++k;
        }
        p+=l;n-=l;
    }
}
#endif
