// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the layout cache with a synthetic guest and no game data.
#include <assert.h>
#include <stdint.h>
#include <string.h>

enum { RSP=4, F_ARITH=0x8d5 };
typedef struct { uint64_t q[4]; } BbVec;
typedef struct { uint64_t r[16], rip, flags; BbVec v[16]; } BbCpu;
static struct { uint64_t image_base; } runtime;
#define rc (&runtime)

static unsigned calls,stores;
static uint64_t label=0x1234;
static uint64_t rc_ld(uint64_t addr,int size) {
    if (addr==rc->image_base+0x408d28) return label;
    uint64_t x=0;
    memcpy(&x,(void *)addr,size);
    return x;
}
#define rc_lds rc_ld
static void rc_st(uint64_t addr,int size,uint64_t x) {
    ++stores;
    memcpy((void *)addr,&x,size);
}

static void g3LayoutOriginal(BbCpu *c,int *qualified) {
    ++calls;
    const uint8_t *in=(void *)c->r[6];
    uint32_t *out=(void *)c->r[7];
    const uint64_t sp=c->r[RSP];
    if (!in || !out || in[0]==255) {
        c->r[0]=1;
        return;
    }
    *qualified=!in[0];
    for (int i=0;i<13;++i)
        if (i!=3) out[i]=i+in[44];
    c->r[0]=0;
    c->r[1]=rc->image_base+0x366a70;
    c->r[2]=label;
    c->r[6]=3;
    c->r[7]=sp-60;
    c->r[8]=1;
    c->r[9]=sp-92;
    c->v[0].q[1]=in[44];
    c->flags=(c->flags&~(uint64_t)F_ARITH)|1;
    c->rip=rc_lds(sp,8);
    c->r[RSP]+=8;
}

#include "SurfaceLayout.inc"

static uint64_t stack[256];
static uint8_t input[48] __attribute__((aligned(8)));
static uint32_t out[13];
int main(void) {
    BbCpu cpu={.r={[6]=(uintptr_t)input,[7]=(uintptr_t)out}};
    cpu.r[RSP]=(uintptr_t)&stack[200];
    BbCpu first=cpu;
    assert(!g3Layout(&first,0) && calls==1);
    memset(out,0xff,sizeof out);
    label=55;
    cpu.r[RSP]=(uintptr_t)&stack[216];
    cpu.r[11]=42;
    cpu.flags=0x240;
    stack[216]=987;
    BbCpu hit=cpu;
    assert(g3Layout(&hit,0) && calls==1 && stores==11);
    for(int i=0;i<13;i++) assert(out[i]==(i==3?UINT32_MAX:(uint32_t)i));
    assert(hit.flags==0x201 && hit.r[2]==55 && hit.r[11]==42 && hit.rip==987);
    assert(hit.r[9]==cpu.r[RSP]-92 && hit.r[RSP]==cpu.r[RSP]+8);
    BbCpu verify=cpu;
    assert(g3Layout(&verify,1) && calls==2 && !memcmp(&verify,&hit,sizeof hit));
    // Byte 44 participates in equality even though it does not select the bucket.
    for(unsigned i=1;i<=3;i++) {
        input[44]=i;
        BbCpu miss=cpu;
        assert(!g3Layout(&miss,0) && out[0]==i);
        hit=cpu;
        assert(g3Layout(&hit,0) && hit.v[0].q[1]==i);
    }
    input[44]=0;
    hit=cpu;
    assert(g3Layout(&hit,0) && out[0]==0);
    rc->image_base+=16;
    hit=cpu;
    assert(!g3Layout(&hit,0));
    for(int i=0;i<2;i++) {
        input[0]=1;
        hit=cpu;
        assert(!g3Layout(&hit,0)); // successful but unqualified
        input[0]=255;
        hit=cpu;
        assert(!g3Layout(&hit,0) && hit.r[0]==1);
        input[0]=0;
        hit=cpu;
        hit.r[6]++;
        assert(!g3Layout(&hit,0));
        hit=cpu;
        hit.r[7]=hit.r[RSP]-128;
        assert(!g3Layout(&hit,0));
    }
}
