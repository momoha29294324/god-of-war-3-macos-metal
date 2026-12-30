// SPDX-License-Identifier: GPL-2.0-or-later
#include "packaging/ios/AudioGapDiag.h"
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
enum { threads=4, tries=4000 };
static G3GapRing ring;
static atomic_uint finished;
static void *producer(void *arg) {
    uintptr_t port=(uintptr_t)arg;
    for(unsigned i=1;i<=tries;++i) {
        uint64_t batch=i+port*tries;
        g3GapPut(&ring,(G3GapEvent){batch,3,batch,batch+1,batch+2,batch+3,G3GapBatch,(int)port});
    }
    atomic_fetch_add_explicit(&finished,1,memory_order_release);
    return NULL;
}
static unsigned consume(bool *seen) {
    unsigned got=0;
    for(unsigned j=0;j<G3GapSlots;++j) {
        G3GapEvent e;
        if(!g3GapTake(&ring,j,&e)) continue;
        assert(e.kind==G3GapBatch && e.epoch==3 && e.uptime==e.batch);
        assert(e.a==e.batch+1 && e.b==e.batch+2 && e.c==e.batch+3);
        assert(e.batch>=1 && e.batch<=threads*tries);
        assert(e.port==(int)((e.batch-1)/tries));
        assert(!seen[e.batch]);
        seen[e.batch]=true;
        ++got;
    }
    return got;
}
int main(void) {
    _Static_assert(ATOMIC_INT_LOCK_FREE==2,"event producers require lock-free slot atomics");
    assert(g3GapPaceBefore(12,0,1)==0);
    assert(g3GapPaceBefore(12,12,2)==0);
    assert(g3GapPaceBefore(28,12,2)==G3GapAlreadyLate);
    assert(g3GapPaceBefore(29,12,2)==G3GapRebase);
    assert(!g3GapOverslept(12,12,18));
    assert(g3GapOverslept(11,12,13));
    assert(!g3GapLongCallback(0,100,20));
    assert(!g3GapLongCallback(20,80,20));
    assert(g3GapLongCallback(20,81,20));
    _Atomic uint64_t stamp=0;
    uint64_t prior=9;
    assert(g3GapAdvanceCallback(&stamp,20,&prior) && prior==0);
    assert(!g3GapAdvanceCallback(&stamp,19,&prior) && atomic_load(&stamp)==20);
    assert(!g3GapAdvanceCallback(&stamp,20,&prior) && atomic_load(&stamp)==20);
    assert(g3GapAdvanceCallback(&stamp,99,&prior) && prior==20);
    uint64_t next=0;
    assert(g3GapSample(5,&next,10) && !g3GapSample(14,&next,10) && g3GapSample(15,&next,10));
    G3GapRing fill={0};
    G3GapEvent e={.kind=G3GapLow,.port=1};
    for(unsigned i=0;i<G3GapSlots;++i) assert(g3GapPut(&fill,e));
    assert(!g3GapPut(&fill,e) && atomic_load(&fill.dropped)==1);
    for(unsigned i=0;i<G3GapSlots;++i) assert(g3GapTake(&fill,i,&e) && e.kind==G3GapLow);
    assert(g3GapPut(&fill,e));
    pthread_t writers[threads];
    for(unsigned i=0;i<threads;++i) assert(!pthread_create(&writers[i],NULL,producer,(void *)(uintptr_t)i));
    unsigned samples=0; static bool seen[threads*tries+1];
    while(atomic_load_explicit(&finished,memory_order_acquire)!=threads) {
        samples+=consume(seen);
        sched_yield();
    }
    for(unsigned i=0;i<threads;++i) assert(!pthread_join(writers[i],NULL));
    samples+=consume(seen);
    unsigned drops=atomic_load(&ring.dropped);
    assert(samples>0 && samples+drops==threads*tries);
    printf("audio gap diagnostics: concurrent samples=%u explicitDrops=%u attempts=%u\n",samples,drops,threads*tries);
    return 0;
}
