// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise process(), the production PM4 walker and real wait handling. The
// fake guest can stop while reading a flip label. No wall-clock sleeps.
#include <assert.h>
#include <unistd.h>
#define G3_HOST_EOP_PROBE 1
#include "packaging/ios/EopLookahead.h"
static unsigned sleeps;
static int test_sleep(useconds_t us) { assert(us==1000); ++sleeps; return 0; }
#define usleep test_sleep
#include "packaging/ios/Submit.c"
#undef usleep
_Atomic bool g3EopTraceEnabled;
_Thread_local bool g3PS4ComputeEncoderOpen; /* Screen.m host state in the isolated worker test. */


static int stopping, cancel, stops, seals, reads, releases, flushFailure;
static uint32_t memory;
static int barrierTest,dependencyPaid,submits,drains,unlockAfterRead;
static unsigned wakeups;
uint32_t g3FlipProgress(void) { assert(submits==1); return reads; }
int g3WaitForFlipProgress(uint32_t observed) {
    assert(observed+1==(unsigned)reads && !releases);
    ++wakeups;
    return 1;
}
static const char *reason;
int gow3_ios_stopping(void) { return stopping; }
void gow3_ios_post_stop(const char *msg) { ++stops; reason=msg; stopping=1; }
int runtime_memory_is_mapped(uintptr_t addr,uint64_t size) {
    return addr==0x1000 && size==4;
}
void runtime_memory_read_backing(uintptr_t addr,void *dst,uint64_t size) {
    assert(runtime_memory_is_mapped(addr,size));
    if (barrierTest) assert(dependencyPaid);
    memcpy(dst,&memory,4);
    if (++reads==2 && cancel) stopping=1;
    if (reads==unlockAfterRead) memory=0;
}
int gow3_ios_flush(int mode) {
    if (mode==G3_SEAL) ++seals;
    if (mode==G3_WAIT_LABEL) ++drains;
    if (barrierTest && mode==G3_WAIT_LABEL) { assert(!dependencyPaid); dependencyPaid=1; }
    if (flushFailure) { stopping=1; return 0; }
    return 1;
}
int gow3_ios_release(G3Release event) {
    assert(event.value==23);
    if (event.interrupt) assert(event.interrupt==2 && event.source==1 && memory==0);
    ++releases;
    return 1;
}
int gow3_ios_checked_pair(uint64_t vs,uint64_t ps) { (void)vs; (void)ps; abort(); }
int gow3_ios_draw(const G3Draw *d) { (void)d; abort(); }
int gow3_ios_query(uintptr_t a,int op) {
    assert(op==G3_WAIT_WORD && a==0x1000 && reads==1);
    ++submits;
    return !flushFailure;
}
int gow3_ios_dma(G3Dma t) { (void)t; abort(); }
void gow3_ios_eop(void) { abort(); }
uint64_t runtime_read_tsc(void) { abort(); }
uint64_t runtime_tsc_frequency(void) { abort(); }
int runtime_memory_write_backing_tracked(uintptr_t addr,const void *src,uint64_t bytes,uint64_t *phys) {
    assert(addr==0x2000 && src && bytes==4 && phys);
    *phys=UINT64_MAX;
    return 0;
}

static void run(uint32_t addr,int shouldStop,int ready,int failFlush) {
    // A following EOS must only execute if the label condition really passed.
    uint32_t words[]={0xc0053c00,0x13,addr,0,1,UINT32_MAX,0,
                      0xc0034800,0x62f,0x1000,0x40000000,23};
    Submission *job=calloc(1,sizeof(*job)+sizeof(words));
    assert(job);
    job->total=sizeof(words)/4;
    memcpy(job->words,words,sizeof(words));
    atomic_store(&failed,0);
    stopping=stops=seals=reads=releases=0;
    reason=NULL; sleeps=0; cancel=shouldStop; memory=ready; flushFailure=failFlush;
    strictWaits=1;
    process(job);
}
static void exact_successor(void) {
    uint32_t words[]={0x80000000,0xc0001000,0,0xc0053c00,0x13,0x1000,0,1,UINT32_MAX,0};
    assert(g3NextHostDrain(words,10)==words+3 && !g3NextHostDrain(words,9));
    uint32_t effect[]={0xc0004600,0x716,0xc0053c00,0x13,0x1000,0,1,UINT32_MAX,0};
    assert(!g3NextHostDrain(effect,9)); effect[0]=0xc0003f00; assert(!g3NextHostDrain(effect,9));
    for (int strict=0;strict<=1;strict++) {
        Replay state={0}; barrierTest=1; dependencyPaid=reads=stopping=flushFailure=cancel=0;
        strictWaits=strict; memory=1; currentIngress=7;
        assert(g3CanDeferSlotDrain()); g3DeferSlotDrain(g3NextHostDrain(words,10));
        assert(!g3CanDeferSlotDrain());
        assert(!execute(&state,words,10) && dependencyPaid && reads>0 && !drainSuccessor);
    }
    barrierTest=dependencyPaid=0; currentIngress=0; assert(!g3CanDeferSlotDrain());
}
static void terminal_wait(void) {
    uint32_t words[]={0xc0053c00,0x14,0x1000,0,2,UINT32_MAX,0,
                      0xc0044700,0x504,0x2000,0x22000000,23,0,0x80000000};
    Replay state={.jobEnd=words+13};
    assert(finalLabelWait(&state,words,13,0,7));
    assert(!finalLabelWait(&state,words,12,0,7));
    assert(!finalLabelWait(&state,words,13,0,6));
    uint32_t ib[13];
    memcpy(ib,words,sizeof(ib));
    assert(!finalLabelWait(&state,ib,13,0,7));
    const unsigned changes[]={0,1,2,5,7,8,9,10};
    for (unsigned k=0;k<sizeof(changes)/sizeof(changes[0]);++k) {
        unsigned i=changes[k],mask=i==10 ? 0x02000000 : 1;
        words[i]^=mask;
        assert(!finalLabelWait(&state,words,13,0,7));
        words[i]^=mask;
    }
    enum { delayed, strict, extraPacket, cancelled, failedSubmit, alreadyReady, spurious };
    for (int test=delayed;test<=spurious;test++) {
        int trailing=test==extraPacket;
        strictWaits=test==strict;
        cancel=test==cancelled;
        flushFailure=test==failedSubmit;
        memory=test==alreadyReady ? 0 : 2;
        reads=releases=submits=drains=sleeps=wakeups=stopping=0;
        unlockAfterRead=cancel ? 0 : test==spurious ? 4 : 2;
        state.jobEnd=words+13+trailing;
        const char *err=execute(&state,words,13+trailing);
        assert(drains==(strictWaits || trailing));
        assert(submits==(!strictWaits && !trailing && test!=alreadyReady));
        assert(wakeups==(test==spurious ? 3 : test==delayed));
        if (cancel) assert(err==waitCancelled && !releases);
        else if (flushFailure) assert(err && !strcmp(err,"Metal 4 memory wait") && !releases && reads==1);
        else assert(!err && releases==1 && reads==(test==alreadyReady ? 1 : unlockAfterRead+1));
    }
    unlockAfterRead=0;
}
int main(void) {
    exact_successor();
    terminal_wait();
    run(0x1000,1,0,0);
    assert(stopping && reads==2 && sleeps==1 && !atomic_load(&failed));
    assert(!stops && !releases && !seals);
    run(0x1000,0,1,0);
    assert(!stops && !atomic_load(&failed) && releases==1 && seals==1);
    run(0x1000,0,0,0);
    assert(sleeps==4500 && stops==1 && atomic_load(&failed) && !releases && !seals);
    assert(!strcmp(reason,"GNM WAIT_REG_MEM"));
    run(0x2000,1,0,0);
    assert(stops==1 && atomic_load(&failed) && !reads && !releases && !seals);
    assert(!strcmp(reason,"GNM WAIT_REG_MEM"));
    run(0x1000,1,0,1);
    assert(stops==1 && atomic_load(&failed) && !reads && !releases && !seals);
    assert(!strcmp(reason,"Metal 4 render pass completion"));
    atomic_store(&failed,0);
    stops=stopping=0;
    uint64_t physical=0;
    assert(!gow3_ios_publish((G3Release){0x2000,23,1,2},&physical));
    assert(physical==UINT64_MAX && stops==1 && atomic_load(&failed));
    assert(!strcmp(reason,"GNM completion writeback"));
    return 0;
}
