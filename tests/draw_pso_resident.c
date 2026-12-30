// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/DrawPsoKey.h"
#include "../packaging/ios/PsoResident.h"
#include <assert.h>
#include <stdatomic.h>
#include <stdio.h>
#include <time.h>

#if defined(__APPLE__)
#include <mach/mach_time.h>
static double now(void) {
    return (double)clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
}
#else
static double now(void) {
    struct timespec ts;
    assert(!clock_gettime(CLOCK_MONOTONIC,&ts));
    return (double)ts.tv_sec*1e9+ts.tv_nsec;
}
#endif

typedef struct { unsigned refs, id; } Receipt;
static Receipt *add(unsigned id) {
    Receipt *r=malloc(sizeof(*r));
    assert(r); *r=(Receipt){1,id}; return r;
}
static unsigned destroyed;
static void drop(void *pointer) {
    Receipt *r=pointer;
    if (!--r->refs) { ++destroyed; free(r); }
}
static G3PipelineKey key(unsigned i) {
    G3PipelineKey k={.vs=1,.ps=2,.variant=3,.clip=1,.format=80,.samples=2,.mask=15,
                     .liveVS=i&1 ? 4 : 0,.livePS=i&2 ? 7 : 0};
    k.type[0]=28;
    // A real descriptor field (not a hash or a synthetic shader identity).
    k.stride[0]=i/4+16;
    return k;
}
static int releasePressure(void) {
    G3PsoResident resident;
    g3PsoResidentInit(&resident,sizeof(G3PipelineKey),G3PsoResidentLimit);
    enum { churn=65536, hot=8 };
    unsigned baseline=destroyed;
    for(unsigned i=0;i<hot;i++) {
        const G3PipelineKey k=key(i);
        assert(g3PsoResidentPut(&resident,&k,add(i),drop,NULL,NULL));
    }
    const G3PipelineKey keep=key(0);
    G3PipelineKey packed=keep;
    packed.interleavedQuad=1;
    assert(!g3PsoResidentGet(&resident,&packed));
    packed=keep;
    packed.meshField[1]=1; // An alias at byte zero still changes the buffer slot.
    assert(!g3PsoResidentGet(&resident,&packed));
    packed=keep;
    packed.meshField[11]=33;
    assert(!g3PsoResidentGet(&resident,&packed));
    Receipt *hold=g3PsoResidentGet(&resident,&keep);
    ++hold->refs;
    for(unsigned i=hot;i<churn;i++) {
        const G3PipelineKey cold=key(i);
        for(unsigned j=0;j<hot;j++) {
            const G3PipelineKey h=key(j);
            Receipt *p=g3PsoResidentGet(&resident,&h);
            assert(p && p->id==j);
        }
        assert(g3PsoResidentPut(&resident,&cold,add(i),drop,NULL,NULL));
        assert(resident.map.n<=G3PsoResidentLimit && resident.capacity<=G3PsoResidentLimit);
        // Periodic arbitrary removal from the ring leaves no holes in lookups.
        if (i%19==0) {
            g3PsoResidentDelete(&resident,&cold,drop,NULL,NULL);
            assert(!g3PsoResidentGet(&resident,&cold));
        }
    }
    size_t buckets=resident.map.cap*(sizeof(G3PipelineKey)+sizeof(void*));
    size_t bookkeeping=resident.capacity*sizeof(void*)+resident.map.n*(sizeof(G3PsoSlot)+sizeof(G3PipelineKey));
    printf("%u churn: %u max cache owners, %zu bucket bytes, %zu live bookkeeping bytes\n",
           churn,G3PsoResidentLimit,buckets,bookkeeping);
    g3PsoResidentDestroy(&resident,drop);
    assert(destroyed-baseline==churn-1 && hold->refs==1);
    drop(hold);
    assert(destroyed-baseline==churn);
    return 0;
}
int main(void) {
    nvn_hmap map;
    nvn_hm_init(&map,sizeof(G3PipelineKey));
    enum { entries=2048, lookups=1000000 };
    for(unsigned i=0;i<entries;i++) {
        G3PipelineKey k=key(i);
        assert(!nvn_hm_put(&map,&k,add(i)));
    }
    assert(map.n==entries);
    for(unsigned i=0;i<entries;i++) {
        G3PipelineKey k=key(i);
        Receipt *r=nvn_hm_get(&map,&k);
        assert(r && r->id==i);
    }
    G3PipelineKey missing=key(entries);
    assert(!nvn_hm_get(&map,&missing));
    G3PipelineKey first=key(0);
    Receipt *flight=nvn_hm_get(&map,&first);
    flight->refs++;
    double start=now();
    uint64_t sum=0;
    for(unsigned i=0;i<lookups;i++) {
        G3PipelineKey k=key((i*73u)%entries);
        Receipt *r=nvn_hm_get(&map,&k);
        sum+=r->id;
    }
    double elapsed=now()-start;
    assert(sum>0);
    printf("%u resident, %u buckets, %zu key/value bytes, %.2f ns lookup mean, checksum=%llu\n",
           entries,map.cap,map.cap*(sizeof(G3PipelineKey)+sizeof(void*)),elapsed/lookups,
           (unsigned long long)sum);
    nvn_hm_clear(&map,drop);
    assert(!map.n && destroyed==entries-1 && flight->refs==1 && flight->id==0);
    drop(flight);
    assert(destroyed==entries);
    free(map.keys);
    free(map.vals);

    nvn_hm_init(&map,sizeof(G3PostKey));
    for(unsigned i=0;i<entries;i++) {
        const G3PostKey p={.vs=1,.ps=2,.format=80,.vertices=i};
        assert(!nvn_hm_put(&map,&p,add(i)));
    }
    for(unsigned i=0;i<entries;i++) {
        const G3PostKey p={.vs=1,.ps=2,.format=80,.vertices=i};
        Receipt *r=nvn_hm_get(&map,&p);
        assert(r && r->id==i);
        G3PostKey remapped=p;
        remapped.mapped=1;
        assert(!nvn_hm_get(&map,&remapped));
    }
    nvn_hm_clear(&map,drop);
    assert(destroyed==2*entries);
    free(map.keys);
    free(map.vals);
    return releasePressure();
}
