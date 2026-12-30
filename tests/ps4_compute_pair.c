// SPDX-License-Identifier: GPL-2.0-or-later
#include "PS4NativeComputePair.h"
#include <assert.h>

int main(void) {
    uint32_t volume[8]={0,0x1ccu<<20,0x7c03f,0xa0800977,0x7e00f};
    uint32_t cube[8]={0,10u<<20,0x1c007,0xd0800fac,0x1e005};
    assert(g3PS4ComputeBytes(0x40e31a6e2c3526e4ULL,volume)==64*32*16*8);
    assert(g3PS4ComputeBytes(0x35e6d1c958998c1eULL,cube)==16*8*6*4);
    assert(!g3PS4ComputeBytes(0x2bde139b09d577bcULL,cube));
    cube[3]^=1u<<20;
    assert(!g3PS4ComputeBytes(0x35e6d1c958998c1eULL,cube));

    G3ComputePairSpan a={32,64,4,1,0}, b={64,192,4,2,0};
    assert(g3PS4ComputeSeparate(a,b) && g3PS4ComputeSeparate(b,a));
    b.begin=63; assert(!g3PS4ComputeSeparate(a,b)); b.begin=64;
    b.resource=1; assert(!g3PS4ComputeSeparate(a,b)); b.resource=2;
    b.epoch=6; assert(!g3PS4ComputeSeparate(a,b)); b.epoch=4;
    b.backing=1; assert(!g3PS4ComputeSeparate(a,b)); b.backing=0;
    assert(!g3PS4ComputeSeparate(a,(G3ComputePairSpan){0}));
    a.epoch=b.epoch=5; assert(!g3PS4ComputeSeparate(a,b));
}
