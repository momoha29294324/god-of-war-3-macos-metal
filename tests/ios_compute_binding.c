// SPDX-License-Identifier: GPL-2.0-or-later
#include "ComputeBinding.h"
#include <assert.h>
#include <stdint.h>
#include <string.h>

static void aliases_share_writes(void) {
    // Views 0 and 1 are connected only through view 2. View 3 has the
    // same numeric offsets but a different backing; view 4 just touches.
    G3ComputeView v[] = {
        {.physical=100,.bytes=8,.fd=7},
        {.physical=114,.bytes=8,.fd=7},
        {.physical=106,.bytes=10,.fd=7},
        {.physical=100,.bytes=8,.fd=8},
        {.physical=122,.bytes=2,.fd=7},
        {.physical=0,.bytes=0,.fd=-1},
    };
    G3ComputeSpan s[6];
    assert(g3ComputePlan(v,6,s));
    unsigned root=g3ComputeRoot(v,0);
    assert(root==g3ComputeRoot(v,1) && root==g3ComputeRoot(v,2));
    assert(root!=g3ComputeRoot(v,3) && root!=g3ComputeRoot(v,4));
    assert(s[root].fd==7 && s[root].lo==100 && s[root].hi==122);
    assert(s[g3ComputeRoot(v,3)].fd==8 && s[g3ComputeRoot(v,3)].hi==108);
    assert(s[g3ComputeRoot(v,4)].lo==122 && s[g3ComputeRoot(v,4)].hi==124);

    // Match the runtime's offsets within the shared staging allocation.
    uint8_t shared[22],other[8];
    memset(shared,0,sizeof shared);memset(other,0,sizeof other);
    uint8_t *a=shared+v[0].physical-s[root].lo;
    uint8_t *b=shared+v[1].physical-s[root].lo;
    uint8_t *bridge=shared+v[2].physical-s[root].lo;
    a[6]=0x35;bridge[8]=0xa7;
    assert(bridge[0]==0x35 && b[0]==0xa7 && other[6]==0);
}

static void rejects_invalid_ranges(void) {
    G3ComputeView v[13]={{0}};G3ComputeSpan s[13];
    assert(!g3ComputePlan(v,13,s));
    v[0]=(G3ComputeView){.physical=UINT64_MAX-2,.bytes=3,.fd=1};
    assert(!g3ComputePlan(v,1,s));
    v[0]=(G3ComputeView){.physical=0,.bytes=1,.fd=-1};
    assert(!g3ComputePlan(v,1,s));
    v[0]=(G3ComputeView){.physical=0,.bytes=32u*1024*1024+1,.fd=1};
    assert(!g3ComputePlan(v,1,s));
    // Neither individual view is too large, but their overlapping union is.
    v[0]=(G3ComputeView){.physical=0,.bytes=32u*1024*1024,.fd=1};
    v[1]=(G3ComputeView){.physical=32u*1024*1024-1,.bytes=2,.fd=1};
    assert(!g3ComputePlan(v,2,s));
}

int main(void) {
    aliases_share_writes();
    rejects_invalid_ranges();
    return 0;
}
