// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "Bootstrap.h"

// Inspect one upcoming geometry draw in the current owned PM4 chunk. No
// guest memory access, mutation, or borrowing register pointers after return.
typedef struct { uint32_t blend[2],mask; } G3NextBlend;
static inline int g3NextBlend(const G3Draw *draw,G3NextBlend *result) {
    const uint32_t *q=draw->following,*c=draw->context;
    if (!q || !c || !draw->shader) return 0;
    unsigned left=draw->remaining<512 ? draw->remaining : 512;
    uint32_t masks[2]={c[0x8e],c[0x8f]},initial=masks[0]&masks[1];
    G3NextBlend next={{c[0x1e0],c[0x1e1]},initial};
    for (unsigned packets=0;left && packets<64;packets++) {
        uint32_t h=q[0];
        if ((h>>30)==2) { q++; left--; continue; }
        unsigned n=2+((h>>16)&0x3fff),op=(h>>8)&255;
        if ((h>>30)!=3 || (h&1) || n>left) return 0;
        switch (op) {
            case 0x10: case 0x28: break;
            case 0x2a: case 0x2f:
                if (n!=2) return 0;
                break;
            case 0x69: case 0x76: {
                unsigned base=q[1];
                if (n<3 || base>=1024 || n-2>1024-base) return 0;
                for (unsigned i=0;i<n-2;i++) {
                    unsigned reg=base+i,v=q[2+i];
                    if (op==0x76) {
                        if (draw->shader[reg]!=v) return 0;
                    } else if (reg==0x8e || reg==0x8f) masks[reg-0x8e]=v;
                    else if (reg==0x1e0 || reg==0x1e1) next.blend[reg-0x1e0]=v;
                    else if (c[reg]!=v) return 0;
                }
                break;
            }
            case 0x27: case 0x2d:
                if (op==0x27) {
                    if (n!=6 || !(q[2]|q[3]) || !q[4] || q[4]>q[1] || q[5]) return 0;
                } else if (n!=3 || q[2]!=2 || q[1]<=3) return 0;
                next.mask=masks[0]&masks[1];
                if (next.mask>255 || !!(initial&15)!=!!(next.mask&15) ||
                    !!(initial&240)!=!!(next.mask&240)) return 0;
                if (next.mask==initial && (!(initial&15) || next.blend[0]==c[0x1e0]) &&
                    (!(initial&240) || next.blend[1]==c[0x1e1])) return 0;
                *result=next;
                return 1;
            default: return 0;
        }
        q+=n;
        left-=n;
    }
    return 0;
}
