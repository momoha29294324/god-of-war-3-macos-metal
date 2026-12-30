// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>
#include <time.h>
#include <dispatch/dispatch.h>

static _Atomic uint64_t fakeTime;
#define clock_gettime_nsec_np(clock) atomic_load(&fakeTime)
#include "../packaging/ios/Audio.c"
#undef clock_gettime_nsec_np

struct Queue {
    OutputCallback callback;
    void *context;
    AudioQueueBufferRef buffers[SLOTS], pending[SLOTS];
    unsigned count, queued;
};
static dispatch_semaphore_t entered, resume, disposed;
static unsigned starts, enqueues, resets, disposals;
static bool blockStart, failStart, failEnqueue;
static int16_t samples[512];

static void waitSignal(dispatch_semaphore_t signal) {
    assert(!dispatch_semaphore_wait(signal,dispatch_time(DISPATCH_TIME_NOW,2*NSEC_PER_SEC)));
}
OSStatus AudioQueueNewOutput(const AudioStreamBasicDescription *pcm,OutputCallback callback,
                             void *context,void *loop,void *mode,UInt32 flags,AudioQueueRef *out) {
    assert(pcm->mSampleRate==48000 && !loop && !mode && !flags);
    *out=calloc(1,sizeof(**out));
    (*out)->callback=callback;
    (*out)->context=context;
    return 0;
}
OSStatus AudioQueueAllocateBuffer(AudioQueueRef q,UInt32 bytes,AudioQueueBufferRef *out) {
    assert(bytes==sizeof(samples) && q->count<SLOTS);
    q->buffers[q->count++]=*out=calloc(1,sizeof(**out));
    (*out)->mAudioDataBytesCapacity=bytes;
    (*out)->mAudioData=malloc(bytes);
    return 0;
}
OSStatus AudioQueueEnqueueBuffer(AudioQueueRef q,AudioQueueBufferRef b,UInt32 packets,void *info) {
    assert(!packets && !info && b->mAudioDataByteSize==sizeof(samples) && q->queued<SLOTS);
    if(failEnqueue) return -50;
    ++enqueues;
    q->pending[q->queued++]=b;
    return 0;
}
OSStatus AudioQueueStart(AudioQueueRef q,void *when) {
    assert(q->queued && !when);
    ++starts;
    if(blockStart) {
        dispatch_semaphore_signal(entered);
        waitSignal(resume);
    }
    return failStart ? -66681 : 0;
}
static void returnBuffers(AudioQueueRef q) {
    for(unsigned i=0;i<q->queued;++i) q->callback(q->context,q,q->pending[i]);
    q->queued=0;
}
OSStatus AudioQueueReset(AudioQueueRef q) {
    ++resets;
    returnBuffers(q);
    return 0;
}
OSStatus AudioQueueDispose(AudioQueueRef q,int immediate) {
    assert(immediate);
    returnBuffers(q);
    for(unsigned i=0;i<q->count;++i) {
        free(q->buffers[i]->mAudioData);
        free(q->buffers[i]);
    }
    free(q);
    ++disposals;
    dispatch_semaphore_signal(disposed);
    return 0;
}
static void barrier(void *unused) { (void)unused; }
static void drain(G3Audio *a) { dispatch_sync_f(a->output,NULL,barrier); }
static int writeBuffer(G3Audio *a,int16_t value) {
    for(unsigned i=0;i<512;i++) samples[i]=value;
    return g3_audio_write(a,samples,sizeof(samples));
}
static void prime(G3Audio *a,int16_t first) {
    for(int i=0;i<g3AudioReserve(256);i++) assert(writeBuffer(a,first+i));
}
int main(void) {
    const unsigned reserve=g3AudioReserve(256);
    entered=dispatch_semaphore_create(0);
    resume=dispatch_semaphore_create(0);
    disposed=dispatch_semaphore_create(0);

    // Reproduce the host timeout without sleeping for 15 seconds.
    G3Audio *a=g3_audio_open(2,0,256);
    assert(a);
    blockStart=failStart=true;
    prime(a,1);
    waitSignal(entered);
    for(unsigned i=reserve;i<SLOTS;++i) assert(writeBuffer(a,i+1));
    assert(!writeBuffer(a,9) && !g3_audio_queued(a));
    fakeTime+=15*NSEC_PER_SEC;
    dispatch_semaphore_signal(resume);
    drain(a);
    assert(starts==1 && resets==1 && enqueues==reserve && !atomic_load(&a->device->queued));
    assert(!writeBuffer(a,10));

    // Recovery uses new PCM only. Return every slot, then test enqueue rejection.
    fakeTime+=NSEC_PER_SEC;
    blockStart=failStart=false;
    assert(writeBuffer(a,99));
    drain(a);
    assert(!g3_audio_queued(a) && !a->device->queue->queued);
    fakeTime+=NSEC_PER_SEC;
    prime(a,10);
    drain(a);
    for(int i=reserve;i<SLOTS;++i) assert(writeBuffer(a,i+10));
    drain(a);
    AudioQueueRef q=a->device->queue;
    assert(starts==2 && q->queued==SLOTS && g3_audio_queued(a)==SLOTS*sizeof(samples));
    for(int i=0;i<SLOTS;++i) {
        int16_t *pcm=q->pending[i]->mAudioData;
        assert(pcm[0]==(i ? i+10 : 0) && pcm[2*G3AudioFadeFrames]==i+10);
    }
    returnBuffers(q);
    assert(!g3_audio_queued(a));
    failEnqueue=true;
    assert(writeBuffer(a,20));
    drain(a);
    assert(!g3_audio_queued(a) && !writeBuffer(a,21));
    failEnqueue=false;
    fakeTime+=NSEC_PER_SEC;
    prime(a,22);
    drain(a);
    assert(g3_audio_queued(a)==(int)(reserve*sizeof(samples)) && starts==2);
    g3_audio_close(a);
    waitSignal(disposed);

    // A late successful start must not play a burst of old pending samples.
    // The first callback can arrive before AudioQueueStart returns.
    blockStart=true;
    a=g3_audio_open(2,0,256);
    assert(a); prime(a,23);
    waitSignal(entered);
    returnBuffers(a->device->queue);
    assert(writeBuffer(a,24));
    fakeTime+=NSEC_PER_SEC;
    prime(a,25);
    dispatch_semaphore_signal(resume);
    drain(a);
    assert(g3_audio_queued(a)==(int)(reserve*sizeof(samples)));
    assert(((int16_t *)a->device->queue->pending[0]->mAudioData)[200]==25);
    g3_audio_close(a);
    waitSignal(disposed);

    // Close returns while start is in flight. Disposal owns the last callback.
    a=g3_audio_open(2,0,256);
    assert(a); prime(a,30);
    waitSignal(entered);
    assert(writeBuffer(a,31));
    g3_audio_close(a);
    assert(disposals==2);
    dispatch_semaphore_signal(resume);
    waitSignal(disposed);
    assert(disposals==3 && starts==4 && enqueues==SLOTS+5*reserve);
    dispatch_release(entered);
    dispatch_release(resume);
    dispatch_release(disposed);
}
