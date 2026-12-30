// SPDX-License-Identifier: GPL-2.0-or-later
// No AudioToolbox, guest code, media, or device: actual AudioOut + mutex exports.
#define _GNU_SOURCE
#include <assert.h>
#include <stdatomic.h>
#include <pthread.h>
#include <stdlib.h>
#include <time.h>
#include <sys/event.h>
#include "../packaging/ios/Bootstrap.h"
#include <string.h>
#include "../src/runtime.h"
#include "../packaging/ios/Audio.h"
#include "../src/runtime_audio_wait.h"
static _Thread_local uint64_t virtualWall=1000000000,virtualCpu=200000000;
static _Thread_local unsigned clocks;
static unsigned writes;
static unsigned n;
static bool enabled=true;
static uint64_t epoch=1;
uint64_t fake_clockNS(clockid_t clock) {
    ++clocks;
    return clock==CLOCK_THREAD_CPUTIME_ID ? virtualCpu : virtualWall;
}
static int fake_nanosleep(const struct timespec *req,struct timespec *ignored) {
    assert(!ignored);virtualWall+=req->tv_sec*UINT64_C(1000000000)+req->tv_nsec;
    return 0;
}
static int fake_clock(clockid_t clock,struct timespec *ts) {
    assert(clock==CLOCK_MONOTONIC);
    *ts=(struct timespec){virtualWall/1000000000,virtualWall%1000000000};
    return 0;
}
#define clock_gettime fake_clock
#define nanosleep fake_nanosleep
#include "../src/runtime_audio.c"
#undef nanosleep
#undef clock_gettime
static G3GapEvent events[32];
static bool blocked;
static bool equeueDelay;
int gow3_ios_video_active(void) { abort(); } // not part of the CPU fixture
uint64_t runtime_read_tsc(void) { abort(); }
int fake_kevent(int fd,const struct kevent *in,int count,struct kevent *out,int capacity,const struct timespec *timeout) {
    if(equeueDelay && !count && capacity>0) {
        equeueDelay=false;
        virtualWall+=28380000; virtualCpu+=1851875;
    }
    return kevent(fd,in,count,out,capacity,timeout);
}
static uint64_t mockWall=28380000,mockCpu=1851875;
static unsigned emit_count(unsigned kind);
int fake_pthread_mutex_lock(pthread_mutex_t *m) {
    if(blocked) {
        // Outermost exported guest mutex call remains the owner. Nested
        // instrumentation cannot double-count or replace it.
        const unsigned before=clocks;
        uint64_t nested=g3WaitBegin();
        assert(!nested && clocks==before);
        virtualWall+=mockWall;
        virtualCpu+=mockCpu;
        g3WaitEnd(nested,G3WaitCond);
        blocked=false;
    }
    return pthread_mutex_lock(m);
}
struct G3Audio { int sink; };
static G3Audio fake;
G3Audio *g3_audio_open(int c,int f,int nframes) {assert(c==2 && !f && nframes==256);return &fake;}
void g3_audio_close(G3Audio *s) {assert(s==&fake);}
int g3_audio_queued(G3Audio *s) {assert(s==&fake);return 2048;}
int g3_audio_write(G3Audio *s,const void *p,int bytes) {assert(s==&fake && p && bytes==1024);++writes;return 1;}
uint64_t g3_audio_diag_epoch(void) {return epoch;}
void g3_audio_diag_port(G3Audio *s,int port) {assert(s==&fake && port==0);}
void g3_mobile_log(const char *text,...) {(void)text;}
bool g3_audio_gap_enabled(void) {return enabled;}
void g3_audio_gap_record(G3GapEvent e) {if(n<32) events[n++]=e;else abort();}
uintptr_t runtime_lookup(const RuntimeExport *t,size_t count,const char *name) {
    for(size_t i=0;i<count;++i) if(!strcmp(t[i].name,name)) return (uintptr_t)t[i].function;
    return 0;
}
static unsigned emit_count(unsigned kind) {
    unsigned count=0;
    for(unsigned i=0;i<n;i++) count+=events[i].kind==kind;
    return count;
}
static G3GapEvent event(unsigned kind) {
    for(unsigned i=0;i<n;i++) if(events[i].kind==kind) return events[i];
    return (G3GapEvent){0};
}
int main(int argc,char **argv) {
    assert(argc==2);
    const char *mode=argv[1];
    enabled=strcmp(mode,"off")!=0;
    assert(!unsetenv("GOW3_AUDIO_DUMP"));
    assert(!setenv("GOW3_AUDIO_STATS",enabled?"1":"0",1));
    assert(audio_init()==0);
    const int handle=audio_open(1,0,0,256,48000,1);
    int32_t (*batch)(const OutputParam *,uint32_t)=(void*)runtime_audio_resolve("sceAudioOutOutputs");
    int32_t (*init)(void **,void *,const char *)=(void*)runtime_mutex_resolve("cmo1RIYva9o#libkernel");
    int32_t (*lock)(void **)=(void*)runtime_mutex_resolve("9UK1vLZQft4#libkernel");
    int32_t (*unlock)(void **)=(void*)runtime_mutex_resolve("tn3VlD0hG60#libkernel");
    int32_t (*destroy)(void **)=(void*)runtime_mutex_resolve("2Of0f+3mhhE#libkernel");
    assert(batch && init && lock && unlock && destroy);
    void *mutex=NULL;
    assert(!init(&mutex,NULL,NULL));
    // An exported wait outside any active producer window must take no clocks.
    assert(!lock(&mutex) && !unlock(&mutex) && !clocks);
    int16_t quiet[512]={0};
    OutputParam slot={handle,quiet};
    assert(batch(&slot,1)==512);
    if(!strcmp(mode,"equeue")) {
        typedef struct {
            uint64_t id; int16_t filter; uint16_t flags; uint32_t fflags; uint64_t data; void *user;
        } TestEvent;
        int32_t (*create)(int64_t *,const char *)=(void*)gow3_ios_event_resolve("sceKernelCreateEqueue");
        int32_t (*delete)(int64_t)=(void*)gow3_ios_event_resolve("sceKernelDeleteEqueue");
        int32_t (*add)(int64_t,uint32_t)=(void*)gow3_ios_event_resolve("sceKernelAddUserEvent");
        int32_t (*trigger)(int64_t,uint32_t,void*)=(void*)gow3_ios_event_resolve("sceKernelTriggerUserEvent");
        int32_t (*wait)(int64_t,TestEvent*,int,int*,const uint32_t*)=(void*)gow3_ios_event_resolve("sceKernelWaitEqueue");
        assert(create && delete && add && trigger && wait);
        int64_t queue=0;
        assert(!create(&queue,"cpu-fixture") && !add(queue,7) && !trigger(queue,7,NULL));
        int received=0;
        TestEvent ev={0};
        equeueDelay=true;
        const uint32_t timeout=50000;
        assert(!wait(queue,&ev,1,&received,&timeout) && !equeueDelay && received==1 && ev.id==7);
        assert(batch(&slot,1)==512);
        G3GapEvent e=event(G3GapGuestEqueue);
        assert(e.kind && e.b==28380000 && e.c==1851875 && !event(G3GapGuestWaitUnknown).kind);
        assert(!delete(queue) && !destroy(&mutex) && !audio_close(handle));
        puts("matched resolved sceKernelWaitEqueue: real event delivery with virtual 28.380ms / 1.852ms");
        return 0;
    }
    if(!strcmp(mode,"sampled")) {
        virtualWall+=11000000;
        assert(batch(&slot,1)==512);
        blocked=true;
        assert(!lock(&mutex) && !unlock(&mutex));
        // A previous gap inside the 250ms budget suppresses the 28.38ms
        // sample; no absence-of-wait conclusion can be drawn.
        assert(batch(&slot,1)==512 && emit_count(G3GapGuestWaitUnknown)==1);
        assert(!event(G3GapGuestMutex).kind);
        assert(!destroy(&mutex) && !audio_close(handle));
        puts("28.38ms sample may be suppressed by a prior eligible gap");
        return 0;
    }
    if(!strcmp(mode,"competing")) {
        mockWall=16000000; mockCpu=15999999;
        blocked=true; assert(!lock(&mutex) && !unlock(&mutex));
        mockWall=12380000; mockCpu=500000;
        blocked=true; assert(!lock(&mutex) && !unlock(&mutex));
        assert(batch(&slot,1)==512);
        G3GapEvent e=event(G3GapGuestMutex);
        assert(e.kind && e.b==12380000 && e.c==500000);
        assert(!destroy(&mutex) && !audio_close(handle));
        puts("CPU-heavy 16ms call does not hide shorter 11.88ms off-CPU wait");
        return 0;
    }
    if(!strcmp(mode,"known") || !strcmp(mode,"timed") || !strcmp(mode,"epoch") || !strcmp(mode,"bounds")) {
        if(!strcmp(mode,"bounds"))
            for(unsigned i=0;i<G3WaitLimit;++i) assert(!lock(&mutex) && !unlock(&mutex));
        if(!strcmp(mode,"bounds")) assert(g3_audio_wait.attempts==G3WaitLimit && !g3_audio_wait.incomplete);
        blocked=strcmp(mode,"bounds")!=0;
        if(!strcmp(mode,"timed")) {
            int32_t (*timed)(void **,uint32_t)=(void*)runtime_mutex_resolve("IafI2PxcPnQ#libkernel");
            assert(timed && !timed(&mutex,50000) && !unlock(&mutex));
        } else assert(!lock(&mutex) && !unlock(&mutex));
        if(!strcmp(mode,"epoch")) epoch=3;
        if(!strcmp(mode,"bounds")) virtualWall+=28380000;
    } else if(!strcmp(mode,"invalid")) {
        assert(batch(NULL,1)<0);
        assert(!lock(&mutex) && !unlock(&mutex));
        virtualWall+=28380000;
    } else virtualWall+=28380000;
    assert(batch(&slot,1)==512 && writes==2);
    if(!strcmp(mode,"known") || !strcmp(mode,"timed")) {
        G3GapEvent e=event(G3GapGuestMutex);
        assert(e.kind && e.epoch==1 && e.port==0 && e.batch>0 && e.a+e.b<=e.uptime && e.b==28380000 && e.c==1851875);
        assert(!event(G3GapGuestWaitUnknown).kind && !event(G3GapGuestCond).kind);
        puts("matched one outermost real mutex export: 28.380ms wall / 1.852ms CPU");
    } else if(!strcmp(mode,"unknown") || !strcmp(mode,"bounds")) {
        G3GapEvent e=event(G3GapGuestWaitUnknown);
        assert(e.kind && e.a==0 && e.b==28380000 && !event(G3GapGuestMutex).kind);
        assert(!!event(G3GapGuestWaitIncomplete).kind==!strcmp(mode,"bounds"));
        puts("unmatched late input correctly unknown");
    } else {
        assert(!event(G3GapGuestMutex).kind && !event(G3GapGuestWaitUnknown).kind);
        if(!enabled) assert(!clocks && !n);
        puts("no stale/off diagnostic wait");
    }
    assert(!destroy(&mutex) && !audio_close(handle));
    return 0;
}
// Forward the host compatibility primitive to the fixture clock wrapper.
int pthread_mutex_timedlock(pthread_mutex_t *mutex,const struct timespec *time) {
    assert(time);return fake_pthread_mutex_lock(mutex);
}
