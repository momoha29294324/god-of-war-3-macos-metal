// SPDX-License-Identifier: GPL-2.0-or-later
// Run the guest batch API through the iOS backend on a virtual 5 ms device.
#include <assert.h>
#include <time.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../packaging/ios/MobileLifecycle.h"
static uint64_t tick=1000000000;
static unsigned wakeDelay;
static uint64_t clockNS(int clock) { (void)clock; return tick; }
static int readClock(clockid_t clock,struct timespec *ts) {
    assert(clock==CLOCK_MONOTONIC);
    *ts=(struct timespec){tick/1000000000,tick%1000000000};
    return 0;
}
static void advance(uint64_t elapsed);
static int sleepFor(const struct timespec *ts,struct timespec *rest) {
    assert(!rest);
    advance(ts->tv_sec*1000000000ull+ts->tv_nsec+wakeDelay);
    return 0;
}
#define clock_gettime_nsec_np clockNS
#define clock_gettime readClock
#define nanosleep sleepFor
#define GOW3_IOS 1
#define GOW3_HOST_COMPONENT_TEST 1
#include "../packaging/ios/Audio.c"
#include "../src/runtime_audio.c"

struct Queue {
    OutputCallback callback;
    void *ctx;
    AudioQueueBufferRef slots[SLOTS], ready[SLOTS];
    unsigned allocated, pending, frames, received, underruns, fades;
    uint64_t next;
};
static struct Queue devicesUnderTest[2];
static unsigned opened;
G3MobileState g3_mobile_state(void) { return (G3MobileState){.active=true,.generation=1}; }
bool g3_mobile_env_flag(const char *name) { (void)name; return true; }
void g3_mobile_log(const char *fmt,...) { (void)fmt; }
uintptr_t runtime_lookup(const RuntimeExport *t,size_t count,const char *name) {
    (void)t; (void)count; (void)name; return 0;
}
OSStatus AudioQueueNewOutput(const AudioStreamBasicDescription *pcm,OutputCallback cb,void *ctx,
                             void *loop,void *mode,UInt32 flags,AudioQueueRef *out) {
    assert(opened<2 && !loop && !mode && !flags && pcm->mSampleRate==48000);
    *out=&devicesUnderTest[opened++];
    (*out)->ctx=ctx;
    (*out)->callback=cb;
    return 0;
}
OSStatus AudioQueueAllocateBuffer(AudioQueueRef q,UInt32 bytes,AudioQueueBufferRef *out) {
    assert(q->allocated<SLOTS);
    *out=q->slots[q->allocated++]=calloc(1,sizeof(**out));
    (*out)->mAudioData=malloc(bytes);
    (*out)->mAudioDataBytesCapacity=bytes;
    return 0;
}
OSStatus AudioQueueDispose(AudioQueueRef q,int immediate) {
    assert(immediate);
    for(unsigned i=0;i<q->allocated;i++) {
        free(q->slots[i]->mAudioData);
        free(q->slots[i]);
    }
    return 0;
}
OSStatus AudioQueueStart(AudioQueueRef q,void *when) {
    assert(!when && !q->next && q->pending==8);
    q->next=tick+5000000;
    return 0;
}
OSStatus AudioQueueStop(AudioQueueRef q,int immediate) { (void)q; (void)immediate; abort(); }
OSStatus AudioQueueGetProperty(AudioQueueRef q,UInt32 id,void *value,UInt32 *size) {
    (void)q; (void)id; (void)value; (void)size; abort();
}
OSStatus AudioQueueEnqueueBuffer(AudioQueueRef q,AudioQueueBufferRef b,UInt32 n,void *desc) {
    assert(!n && !desc && q->pending<SLOTS);
    q->ready[q->pending++]=b;
    return 0;
}

static void advance(uint64_t elapsed) {
    tick+=elapsed;
    for(unsigned i=0;i<opened;i++) {
        AudioQueueRef q=&devicesUnderTest[i];
        while(q->next && q->next<=tick) {
            q->next+=5000000;
            q->frames+=240;
            if(!q->pending) { ++q->underruns; q->frames=0; continue; }
            if(q->frames<256) continue;
            q->frames-=256;
            AudioQueueBufferRef b=q->ready[0];
            memmove(q->ready,q->ready+1,--q->pending*sizeof(*q->ready));
            unsigned seq=++q->received;
            // Verify every frame of both channels, including both ramps.
            bool fade=seq==1 || seq==601;
            if(fade) ++q->fades;
            for(int j=0;j<512;j++) {
                int gain=fade && j<192 ? j/2 : 96;
                if(i) assert(((int16_t *)b->mAudioData)[j]==(int)(seq*gain/96));
                else assert(((float *)b->mAudioData)[j]==(seq/1024.0f)*(gain/96.0f));
            }
            q->callback(q->ctx,q,b);
        }
    }
}

int main(int argc,char **argv) {
    (void)argv;
    wakeDelay=argc==1 ? 150000 : 480000;
    assert(!unsetenv("GOW3_AUDIO_DUMP") && !setenv("GOW3_AUDIO_STATS","1",1));
    g3_audio_set_output_ready(true);
    assert(!audio_init());
    float mainPCM[512];
    int16_t padPCM[512];
    OutputParam batch[]={{audio_open(1,0,0,256,48000,4),mainPCM},
                         {audio_open(1,4,0,256,48000,1),padPCM}};
    uint64_t last=0;
    for(int seq=1;seq<=900;seq++) {
        if(seq==601) {
            advance(82160000);
            for(int i=0;i<2;i++) {
                assert(devicesUnderTest[i].received==600 && devicesUnderTest[i].underruns);
                devicesUnderTest[i].underruns=0;
            }
        } else if(seq<600 && seq%100==0) advance(28380000);
        else if(seq%(argc==1 ? 17 : 47)==0) advance(8500000);
        for(int j=0;j<512;j++) { mainPCM[j]=seq/1024.0f; padPCM[j]=seq; }
        assert(audio_outputs(batch,2)==512);
        assert(tick-last>=4533333);
        last=tick;
        for(int i=0;i<2;i++) {
            assert(!ports[batch[i].handle&255].stream->rejectedFull);
            if(seq<=600 || seq>608) assert(!devicesUnderTest[i].underruns);
            else if(seq<608) assert(!devicesUnderTest[i].pending);
            else { assert(devicesUnderTest[i].pending==8); devicesUnderTest[i].underruns=0; }
        }
    }
    // Drain the tail and check its samples before destroying either port.
    while(devicesUnderTest[0].pending) advance(5000000);
    for(int i=0;i<2;i++) {
        AudioQueueRef q=&devicesUnderTest[i];
        assert(q->received==900 && !q->underruns && q->fades==2);
        assert(!audio_close(batch[i].handle));
    }
}
