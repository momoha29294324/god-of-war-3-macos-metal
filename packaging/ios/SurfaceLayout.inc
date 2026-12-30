// SPDX-License-Identifier: GPL-2.0-or-later
// Compiled into the pinned Play translation by surface_layout.py.
#include <stdlib.h>
#include <stdio.h>

typedef struct {
    uint8_t key[45];
    uint8_t valid;
    uint32_t result[13];
    uint64_t image, mode, arithmetic;
    BbVec vector;
} G3SurfaceLayout;

static _Thread_local G3SurfaceLayout g3Layouts[256][2];

// A successful layout writes bytes 0..11 and 16..51. The intervening word
// belongs to the caller. Preserve the 64-bit store of the surface size.
static void g3LayoutStore(uint64_t out, const G3SurfaceLayout *p) {
    for (int i=0;i<3;i++) rc_st(out+4*i,4,p->result[i]);
    uint64_t size;
    memcpy(&size,p->result+4,sizeof size);
    rc_st(out+16,8,size);
    for (int i=6;i<13;i++) rc_st(out+4*i,4,p->result[i]);
}

static void g3LayoutReturn(BbCpu *c, const G3SurfaceLayout *p) {
    const uint64_t sp=c->r[RSP];
    c->r[0]=0;
    c->r[1]=rc->image_base+0x366a70;
    c->r[2]=rc_ld(rc->image_base+0x408d28,8);
    c->r[6]=p->mode;
    c->r[7]=sp-60;
    c->r[8]=1;
    c->r[9]=sp-92;
    c->flags=(c->flags&~(uint64_t)F_ARITH)|p->arithmetic;
    c->v[0]=p->vector;
    c->rip=rc_lds(sp,8);
    c->r[RSP]=sp+8;
}

// Audit a prediction against the real call, leaving all its effects intact.
static void g3LayoutVerify(BbCpu *c, const G3SurfaceLayout *p) {
    const uint64_t out=c->r[7], in=c->r[6];
    const uint32_t pad=(uint32_t)rc_ld(out+12,4);
    BbCpu expected=*c;
    g3LayoutReturn(&expected,p);
    int qualified=0;
    g3LayoutOriginal(c,&qualified);
    if (!qualified || memcmp(expected.r,c->r,sizeof c->r) ||
        expected.rip!=c->rip || expected.flags!=c->flags ||
        memcmp(expected.v,c->v,sizeof c->v) ||
        memcmp((const void *)out,p->result,12) || rc_ld(out+12,4)!=pad ||
        memcmp((const void *)(out+16),p->result+4,36) ||
        memcmp((const void *)in,p->key,sizeof p->key)) {
        fprintf(stderr,"AOT surface layout verification failed\n");
        abort();
    }
}

static int g3Layout(BbCpu *c, int verify) {
    const uint64_t in=c->r[6], out=c->r[7], sp=c->r[RSP];
    int qualified=0;
    // Disallow overlap with either the result or the private guest frame.
    if (!in || !out || ((in|out)&3) || (in<out+52 && out<in+45) ||
        (in<sp+8 && in+45>sp-1024) || (out<sp+8 && out+52>sp-1024)) {
        g3LayoutOriginal(c,&qualified);
        return 0;
    }
    uint8_t key[45];
    uint32_t hash=0;
    for (int i=0;i<44;i+=4) {
        uint32_t word=(uint32_t)rc_ld(in+i,4);
        memcpy(key+i,&word,4);
        hash=(hash^word)*0x9e3779b1u;
    }
    key[44]=(uint8_t)rc_ld(in+44,1);
    G3SurfaceLayout *bucket=g3Layouts[hash>>24];
    for (unsigned i=0;i<2;i++) {
        const G3SurfaceLayout *p=bucket+i;
        if (!p->valid || p->image!=rc->image_base || memcmp(p->key,key,sizeof key)) continue;
        if (verify) g3LayoutVerify(c,p);
        else {
            g3LayoutStore(out,p);
            g3LayoutReturn(c,p);
        }
        return 1;
    }

    const uint64_t old9=c->r[9],old10=c->r[10];
    g3LayoutOriginal(c,&qualified);
    if (qualified && !c->r[0] && c->r[1]==rc->image_base+0x366a70 &&
        c->r[7]==sp-60 && c->r[8]==1 && c->r[9]==sp-92 && old9!=sp-92 &&
        c->r[10]==old10 && c->r[6]<=32) {
        G3SurfaceLayout *p=bucket+(bucket->valid ? 1 : 0);
        memcpy(p->key,key,sizeof key);
        memcpy(p->result,(const void *)out,12);
        memcpy(p->result+4,(const void *)(out+16),36);
        p->image=rc->image_base;
        p->arithmetic=c->flags&F_ARITH;
        p->mode=c->r[6];
        p->vector=c->v[0];
        p->valid=1;
    }
    return 0;
}
