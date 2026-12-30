// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>
#include <string.h>
#include "../packaging/ios/MobileLifecycle.h"
static uint64_t tick;
static uint64_t silenceClock(int unused) { (void)unused;return tick; }
#define clock_gettime_nsec_np silenceClock
#include "../packaging/ios/Audio.c"
#undef clock_gettime_nsec_np

struct Queue {
    OutputCallback callback; void *ctx;
    AudioQueueBufferRef buffers[SLOTS], ready[SLOTS];
    unsigned count,pending;
};
static struct Queue *last;
static unsigned creates,disposes,starts,stops;
static bool allowCreate=true;
static bool invalidatedDispose, invalidatedEnqueue, failedStop;
static struct Queue *zombie;
static G3MobileState scene={.active=true,.generation=1};
G3MobileState g3_mobile_state(void) {return scene;}
static unsigned gatedWrites;
void g3_mobile_log(const char *fmt,...) { if(!strncmp(fmt,"audio-write-gated ",18)) ++gatedWrites; }
bool g3_mobile_env_flag(const char *name) {(void)name;return true;}
OSStatus AudioQueueNewOutput(const AudioStreamBasicDescription *format,OutputCallback cb,void *ctx,void *loop,void *mode,UInt32 flags,AudioQueueRef *out) {
    (void)loop;(void)mode;(void)flags;
    assert(format->mSampleRate==48000);
    ++creates;
    if(!allowCreate) return -50;
    last=*out=calloc(1,sizeof(*last));last->callback=cb;last->ctx=ctx;
    return 0;
}
OSStatus AudioQueueAllocateBuffer(AudioQueueRef q,UInt32 bytes,AudioQueueBufferRef *out) {
    *out=calloc(1,sizeof(**out));q->buffers[q->count++]=*out;
    (*out)->mAudioData=malloc(bytes);(*out)->mAudioDataBytesCapacity=bytes;
    return 0;
}
OSStatus AudioQueueDispose(AudioQueueRef q,int immediate) {
    assert(immediate);
    ++disposes;
    if(invalidatedDispose) { zombie=q; if(last==q) last=NULL; return kAudioQueueErr_QueueInvalidated; }
    // Simulate the old callback completing while synchronous disposal drains.
    for(unsigned i=0;i<q->pending;i++) q->callback(q->ctx,q,q->ready[i]);
    for(unsigned i=0;i<q->count;i++){free(q->buffers[i]->mAudioData);free(q->buffers[i]);}
    if(last==q) last=NULL;
    free(q);
    return 0;
}
OSStatus AudioQueueEnqueueBuffer(AudioQueueRef q,AudioQueueBufferRef b,UInt32 a,void *p) {
    (void)a;(void)p;
    if(invalidatedEnqueue) return kAudioQueueErr_QueueInvalidated;
    assert(q->pending<SLOTS);
    for(UInt32 i=0;i<b->mAudioDataByteSize;i++) assert(((const unsigned char *)b->mAudioData)[i]==0);
    q->ready[q->pending++]=b;
    return 0;
}
OSStatus AudioQueueStart(AudioQueueRef q,void *p) {(void)q;(void)p;++starts;return 0;}
OSStatus AudioQueueStop(AudioQueueRef q,int immediate) {
    assert(immediate); ++stops;
    if(invalidatedDispose) return kAudioQueueErr_QueueInvalidated;
    if(failedStop) return -50;
    while(q->pending) q->callback(q->ctx,q,q->ready[--q->pending]);
    return 0;
}
static void acknowledgePark(void *unused) {(void)unused;}
static void waitPark(void) { dispatch_barrier_sync_f(parkWorker,NULL,acknowledgePark); }
OSStatus AudioQueueGetProperty(AudioQueueRef q,UInt32 id,void *val,UInt32 *size) {
    (void)q;assert(id==kAudioQueueProperty_IsRunning && *size==sizeof(UInt32));*(UInt32 *)val=1;return 0;
}
int main(void) {
    const unsigned char silent[1024]={0};
    G3Audio *a=g3_audio_open(2,0,256);
    assert(a && !g3_audio_write(a,silent,sizeof silent) && !creates);
    for(unsigned i=0;i<100;i++) assert(!g3_audio_write(a,silent,sizeof silent));
    assert(gatedWrites==1);
    scene.active=false; ++scene.generation;
    assert(!g3_audio_write(a,silent,sizeof silent) && gatedWrites==2);
    scene.active=true;
    g3_audio_set_output_ready(true);
    for(unsigned i=0;i<SLOTS;i++) assert(g3_audio_write(a,silent,sizeof silent));
    assert(g3_audio_queued(a)==SLOTS*sizeof silent && starts==1 && creates==1);
    assert(!g3_audio_write(a,silent,sizeof silent) && a->rejectedFull==1);
    g3_audio_set_output_ready(false);
    waitPark(); // No follow-up guest write: the existing output must stop.
    assert(stops==1 && last->pending==0);
    assert(!g3_audio_queued(a) && !g3_audio_write(a,silent,sizeof silent) && creates==1);
    g3_audio_set_output_ready(true);
    const unsigned reserve=g3AudioReserve(256);
    for(unsigned i=1;i<reserve;i++) {
        assert(g3_audio_write(a,silent,sizeof silent));
        assert(starts==1 && !g3_audio_queued(a));
    }
    assert(g3_audio_write(a,silent,sizeof silent) && starts==2 && disposes==1);
    assert(g3_audio_queued(a)==(int)(reserve*sizeof silent));
    // No callbacks despite a running device: watchdog sets a backoff.
    tick=100000000;assert(g3_audio_write(a,silent,sizeof silent));
    tick=500000000;assert(g3_audio_write(a,silent,sizeof silent));
    tick=1700000000;assert(!g3_audio_write(a,silent,sizeof silent) && a->watchdogFailed);
    // Callback raced the retry. A healthy queue must survive, not be rebuilt.
    AudioQueueBufferRef done=last->ready[--last->pending];
    last->callback(last->ctx,last,done);
    tick=1800000000;assert(g3_audio_write(a,silent,sizeof silent) && starts==2 && disposes==1); // before retryAt
    assert(!a->startFailed);
    // Media reset parks output even if synchronous disposal returns
    // QueueInvalidated. A late callback only touches the old context.
    void *oldContext=last->ctx;
    invalidatedDispose=true;
    g3_audio_set_output_ready(false);
    waitPark();
    assert(!g3_audio_write(a,silent,sizeof silent) && !zombie); // parked return does not dispose on guest thread
    g3_audio_set_output_ready(true);
    assert(g3_audio_write(a,silent,sizeof silent) && last->ctx!=oldContext && zombie);
    invalidatedDispose=false;
    zombie->callback(zombie->ctx,zombie,zombie->ready[--zombie->pending]);
    assert(!g3_audio_queued(a) && a->device->count==1);
    assert(!AudioQueueDispose(zombie,true)); // mock drops the old buffers afterwards
    zombie=NULL;
    // QueueInvalidated cannot trap us attempting to reuse a stale handle.
    for(unsigned i=1;i<reserve;i++) assert(g3_audio_write(a,silent,sizeof silent));
    invalidatedDispose=invalidatedEnqueue=true;
    tick=1900000000;assert(!g3_audio_write(a,silent,sizeof silent) && !a->device && zombie);
    invalidatedDispose=invalidatedEnqueue=false;
    tick=5100000000;assert(g3_audio_write(a,silent,sizeof silent) && last->ctx!=zombie->ctx);
    assert(!AudioQueueDispose(zombie,true));
    // Temporary route failure uses a slow half-open even without a UI re-entry.
    g3_audio_set_output_ready(false);g3_audio_set_output_ready(true);allowCreate=false;
    tick=6000000000;assert(!g3_audio_write(a,silent,sizeof silent));
    tick=7100000000;assert(!g3_audio_write(a,silent,sizeof silent));
    tick=8200000000;assert(!g3_audio_write(a,silent,sizeof silent));
    const unsigned attempts=creates;
    tick=9000000000;assert(!g3_audio_write(a,silent,sizeof silent) && creates==attempts);
    allowCreate=true;
    tick=39000000000;assert(g3_audio_write(a,silent,sizeof silent) && creates==attempts+1);
    g3_audio_set_output_ready(false);waitPark();g3_audio_set_output_ready(true);allowCreate=false;
    tick=40000000000;assert(!g3_audio_write(a,silent,sizeof silent));
    tick=41000000000;assert(!g3_audio_write(a,silent,sizeof silent));
    tick=42000000000;assert(!g3_audio_write(a,silent,sizeof silent));
    allowCreate=true;g3_audio_wake_recovery(); // confirmed new hardware, before 30s
    tick=43000000000;assert(g3_audio_write(a,silent,sizeof silent));
    failedStop=true;
    unsigned disposedBefore=disposes;
    g3_audio_set_output_ready(false);waitPark(); // Stop failed, Dispose frees queued buffers.
    assert(disposes==disposedBefore+1 && !g3_audio_write(a,silent,sizeof silent));
    failedStop=false;
    g3_audio_set_output_ready(true);
    assert(g3_audio_write(a,silent,sizeof silent) && last && last->pending==0 && a->device->count==1);
    g3_audio_set_output_ready(false);waitPark();
    g3_audio_close(a);
}
