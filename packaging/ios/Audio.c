// SPDX-License-Identifier: GPL-2.0-or-later
#include "Audio.h"
#include "AudioPacePolicy.h"
#include "MobileLifecycle.h"
#include "MobileLog.h"
#include "MobileEnv.h"
#include <time.h>
#include <AudioToolbox/AudioToolbox.h>
#include <dispatch/dispatch.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#if TARGET_OS_IOS
#include <pthread.h>
#define G3_AUDIO_GAP_RUNTIME 1
#include "AudioGapDiag.h"
#else
#include <stdio.h>
#endif

enum { SLOTS=G3AudioReserveFrames/256+4 };
typedef struct {
    AudioQueueBufferRef buffer;
    atomic_bool busy;
#if !TARGET_OS_IOS
    G3Audio *owner;
    uint64_t expires;
#endif
} Slot;
typedef struct {
    AudioQueueRef queue;
    Slot slots[SLOTS];
    atomic_int queued;
    // Only the serial submitter touches the prefill list. Callback-owned
    // slots are never edited, even when the device returns a burst.
    Slot *pending[SLOTS];
    unsigned count, reserve;
    uint64_t lastSubmit, period;
    int channels;
    bool floating, priming;
#if TARGET_OS_IOS
    int started;
    atomic_uint callbacks;
    bool stats;
    int gapPort;
    _Atomic uint64_t gapLastReturn;
    atomic_bool claimed;
    pthread_mutex_t lifetime; // serialize start/enqueue/stop/dispose, never held by the callback
    uint64_t epoch;
    bool parked;
#else
    atomic_bool started;
#endif
} G3AudioDevice;
struct G3Audio {
    G3AudioDevice *device;
#if TARGET_OS_IOS
    AudioStreamBasicDescription pcm;
    UInt32 bufferBytes;
    int diagPort;
    uint64_t gatedGeneration,gatedEpoch;
    bool loggedGate;
    uint64_t generation, outputEpoch, retryAt, nextHealth, lastProgress, nextStats, retryWakeSeen, nextRecoveryCheck;
    uint32_t lastReturn, failures, rejectedFull, emptyBeforeWrite, accepted;
    bool startFailed, watchdogFailed, invalidated, stats, retryLogged;
#else
    G3AudioDevice macDevice;
    dispatch_queue_t output;
    uint64_t bufferWindow;
    _Atomic uint64_t retryAt;
    atomic_bool closing;
#endif
};

#if TARGET_OS_IOS
static _Atomic uint64_t outputEpoch,retryWake;
static atomic_bool gapEnabled;
static G3GapRing gapRing;
static dispatch_source_t gapDrain;
bool g3_audio_gap_enabled(void) { return atomic_load_explicit(&gapEnabled,memory_order_relaxed); }
void g3_audio_gap_record(G3GapEvent e) { g3GapPut(&gapRing,e); }
static void drainGap(void *unused) {
    (void)unused;
    const bool enabled=g3_audio_gap_enabled();
    for(unsigned i=0;i<G3GapSlots;++i) {
        G3GapEvent e;
        if(!g3GapTake(&gapRing,i,&e) || !enabled) continue;
        const char *const labels[]={NULL,"first-batch","already-late","deadline-rebase","oversleep","low-water","callback-gap"};
        if(e.kind>=G3GapGuestMutex && e.kind<=G3GapGuestWaitIncomplete) {
            const char *const waits[]={"mutex","cond","semaphore","sleep","equeue","unknown","incomplete"};
            g3_mobile_log("audio-gap kind=guest-wait uptime=%llu epoch=%llu batch=%llu port=%d wait=%s caller=unknown start=%llu wallNs=%llu cpuNs=%llu",
                (unsigned long long)e.uptime,(unsigned long long)e.epoch,(unsigned long long)e.batch,
                e.port,waits[e.kind-G3GapGuestMutex],(unsigned long long)e.a,
                (unsigned long long)e.b,(unsigned long long)e.c);
            continue;
        }
        if(!e.kind || e.kind>=sizeof(labels)/sizeof(*labels)) continue;
        g3_mobile_log("audio-gap kind=%s uptime=%llu epoch=%llu batch=%llu port=%d a=%llu b=%llu c=%llu",
            labels[e.kind],(unsigned long long)e.uptime,(unsigned long long)e.epoch,(unsigned long long)e.batch,
            e.port,(unsigned long long)e.a,(unsigned long long)e.b,(unsigned long long)e.c);
    }
    unsigned drops=atomic_exchange_explicit(&gapRing.dropped,0,memory_order_relaxed);
    if(enabled && drops) g3_mobile_log("audio-gap dropped=%u",drops);
}
void g3_audio_gap_configure(bool enabled) {
    if(enabled && !gapDrain) {
        gapDrain=dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER,0,0,dispatch_get_global_queue(QOS_CLASS_UTILITY,0));
        if(gapDrain) {
            dispatch_source_set_event_handler_f(gapDrain,drainGap);
            dispatch_source_set_timer(gapDrain,dispatch_time(DISPATCH_TIME_NOW,NSEC_PER_SEC),NSEC_PER_SEC,200*NSEC_PER_MSEC);
            dispatch_resume(gapDrain);
        }
    }
    atomic_store_explicit(&gapEnabled,enabled && gapDrain,memory_order_release);
}
static void parkOlderDevices(uint64_t closedEpoch);
void g3_audio_wake_recovery(void) { atomic_fetch_add_explicit(&retryWake,1,memory_order_relaxed); }
// Even epochs park the device. Scene state is independent from audio session
// interruptions (an interruption need not interrupt Metal or the guest timer).
void g3_audio_set_output_ready(bool ready) {
    uint64_t old=atomic_load_explicit(&outputEpoch,memory_order_relaxed);
    if((old&1)==ready) return;
    atomic_store_explicit(&outputEpoch,old+1,memory_order_release);
    if(!ready) parkOlderDevices(old+1);
}
static uint64_t audioEpoch(void) {
    return atomic_load_explicit(&outputEpoch,memory_order_acquire);
}
#endif

static void returned(void *context, AudioQueueRef queue, AudioQueueBufferRef buffer) {
    (void)queue;
    G3AudioDevice *device=context;
    Slot *slot=buffer->mUserData;
    const int returnedBytes=(int)buffer->mAudioDataByteSize;
    int queuedBefore=atomic_fetch_sub(&device->queued,returnedBytes);
    atomic_store(&slot->busy,0);
#if TARGET_OS_IOS
    atomic_fetch_add_explicit(&device->callbacks,1,memory_order_release);
    if(device->stats && g3_audio_gap_enabled() && device->epoch==audioEpoch()) {
        uint64_t now=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        uint64_t last;
        if(g3GapAdvanceCallback(&device->gapLastReturn,now,&last) && g3GapLongCallback(last,now,device->period))
            g3_audio_gap_record((G3GapEvent){now,device->epoch,0,now-last,device->period,
                (uint64_t)(queuedBefore>returnedBytes ? queuedBefore-returnedBytes : 0),
                G3GapCallback,device->gapPort});
    }
#else
    (void)queuedBefore;
#endif
}

static void configurePCM(G3AudioDevice *device,const AudioStreamBasicDescription *pcm,int frames) {
    device->priming=true;
    device->reserve=g3AudioReserve(frames);
    device->period=(uint64_t)frames*NSEC_PER_SEC/48000;
    device->channels=pcm->mChannelsPerFrame;
    device->floating=(pcm->mFormatFlags & kAudioFormatFlagIsFloat)!=0;
}

static void fadeIn(G3AudioDevice *device,AudioQueueBufferRef buffer) {
    const int channels=device->channels;
    int frames=buffer->mAudioDataByteSize/(channels*(device->floating ? 4 : 2));
    if(frames>G3AudioFadeFrames) frames=G3AudioFadeFrames;
    for(int f=0;f<frames;f++) for(int c=0;c<channels;c++) {
        int i=f*channels+c;
        if(device->floating) ((float *)buffer->mAudioData)[i]*=(float)f/G3AudioFadeFrames;
        else {
            int16_t *pcm=buffer->mAudioData;
            pcm[i]=(int16_t)(pcm[i]*f/G3AudioFadeFrames);
        }
    }
}

// AudioQueue returns buffers once copied, potentially before playback.
// Only re-prime after both a drain and a missed period. Never splice a
// silent block into contiguous PCM just because a callback ran early.
static OSStatus enqueuePCM(G3AudioDevice *device,Slot *slot) {
    uint64_t now=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    if(now-device->lastSubmit>=2*device->period && !atomic_load(&device->queued))
        device->priming=true;
    device->lastSubmit=now;
    device->pending[device->count++]=slot;
    if(device->priming) {
        if(device->count<device->reserve) return 0;
        fadeIn(device,device->pending[0]->buffer);
        device->priming=false;
    }
    unsigned count=device->count;
    device->count=0;
    for(unsigned i=0;i<count;i++) {
        AudioQueueBufferRef buffer=device->pending[i]->buffer;
        // GOW3_AUDIO=none: same timing, silent samples whatever the queue volume.
        static int mute=-1;
        if(mute<0) { const char *mode=getenv("GOW3_AUDIO"); mute=mode && !strcmp(mode,"none"); }
        if(mute) memset(buffer->mAudioData,0,buffer->mAudioDataByteSize);
        int bytes=(int)buffer->mAudioDataByteSize;
        atomic_fetch_add(&device->queued,bytes);
        OSStatus status=AudioQueueEnqueueBuffer(device->queue,buffer,0,NULL);
        if(status) {
            atomic_fetch_sub(&device->queued,bytes);
            for(;i<count;i++) atomic_store(&device->pending[i]->busy,false);
            return status;
        }
    }
    return 0;
}

#if TARGET_OS_IOS
// The guest has at most 25 simultaneous ports. An iOS server invalidation
// can leave us unable to prove an old callback has quiesced; those contexts
// remain in a bounded static quarantine and are never attached to a new
// queue. No callback has a pointer to a guest port's lifetime or its successor.
enum { DeviceContexts=128 };
static G3AudioDevice devices[DeviceContexts];
static pthread_once_t devicePoolOnce=PTHREAD_ONCE_INIT;
static dispatch_queue_t parkWorker;
static void initializeDevicePool(void) {
    for(unsigned i=0;i<DeviceContexts;++i) pthread_mutex_init(&devices[i].lifetime,NULL);
    parkWorker=dispatch_queue_create("org.gow3apple.audio.park",DISPATCH_QUEUE_CONCURRENT);
}
static void parkDevice(void *arg) {
    const uint64_t token=(uint64_t)(uintptr_t)arg;
    const uint64_t closedEpoch=token/DeviceContexts;
    G3AudioDevice *device=&devices[token%DeviceContexts];
    pthread_mutex_lock(&device->lifetime);
    if(device->queue && device->epoch<closedEpoch && !device->parked) {
        OSStatus status=AudioQueueStop(device->queue,true);
        if(status && status!=kAudioQueueErr_QueueInvalidated) {
            g3_mobile_log("audio-queue-park-stop-error code=%d",(int)status);
            status=AudioQueueDispose(device->queue,true);
            if(!status) device->queue=NULL;
            else g3_mobile_log("audio-queue-park-dispose-error code=%d",(int)status);
        }
        device->parked=true;
    }
    pthread_mutex_unlock(&device->lifetime);
}
static void parkOlderDevices(uint64_t closedEpoch) {
    pthread_once(&devicePoolOnce,initializeDevicePool);
    // Take no device locks on UIKit; one slow route/port cannot delay
    // dispatcher submission for the other live contexts.
    for(unsigned i=0;i<DeviceContexts;++i)
        if(atomic_load_explicit(&devices[i].claimed,memory_order_acquire))
            dispatch_async_f(parkWorker,(void *)(uintptr_t)(closedEpoch*DeviceContexts+i),parkDevice);
}
static G3AudioDevice *acquireDevice(uint64_t epoch) {
    pthread_once(&devicePoolOnce,initializeDevicePool);
    for(unsigned i=0;i<DeviceContexts;++i) {
        G3AudioDevice *device=&devices[i];
        bool available=false;
        if(!atomic_compare_exchange_strong(&device->claimed,&available,true)) continue;
        pthread_mutex_lock(&device->lifetime);
        device->queue=NULL;
        device->started=0;
        device->parked=false;
        device->epoch=epoch;
        atomic_store(&device->queued,0);
        atomic_store(&device->callbacks,0);
        device->count=0;
        device->lastSubmit=0;
        for(unsigned j=0;j<SLOTS;++j) {
            device->slots[j].buffer=NULL;
            atomic_store(&device->slots[j].busy,0);
        }
        pthread_mutex_unlock(&device->lifetime);
        return device;
    }
    return NULL;
}
static void disposeLockedDevice(G3AudioDevice *device) {
    OSStatus status=device->queue ? AudioQueueDispose(device->queue,true) : 0;
    device->parked=true;
    if(!status) device->queue=NULL;
    pthread_mutex_unlock(&device->lifetime);
    if(status) {
        g3_mobile_log("audio-queue-retired-quarantined code=%d invalidated=%d",(int)status,
                      status==kAudioQueueErr_QueueInvalidated);
        return; // Even an already-dispatched callback retains valid state.
    }
    atomic_store_explicit(&device->claimed,false,memory_order_release);
}
static void disposeDeviceWorker(void *context) {
    G3AudioDevice *device=context;
    pthread_mutex_lock(&device->lifetime);
    disposeLockedDevice(device);
}
static void retireDevice(G3Audio *audio) {
    G3AudioDevice *device=audio->device;
    audio->device=NULL;
    if(!device) return;
    if(!pthread_mutex_trylock(&device->lifetime)) disposeLockedDevice(device);
    else dispatch_async_f(parkWorker,device,disposeDeviceWorker);
}
#else
// AudioQueueStart can wait 15 seconds for an I/O cycle. brbDriver must keep
// ticking during that wait or the guest tears down its live voice table.
// The port lock orders submissions and close. A slot stays busy from the
// producer copy through the device callback, bounding all work to SLOTS.
static void submitMacBuffer(void *context) {
    Slot *slot=context;
    G3Audio *audio=slot->owner;
    G3AudioDevice *device=audio->device;
    uint64_t now=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    uint64_t retry=atomic_load(&audio->retryAt);
    if(atomic_load(&audio->closing) || now<retry || now>=slot->expires) {
        atomic_store(&slot->busy,false);
        return;
    }
    // A stall can also split a prefill. Discard expired copies before
    // joining new PCM to them, just as for work behind a blocked start.
    unsigned expired=0;
    while(expired<device->count && now>=device->pending[expired]->expires) {
        atomic_store(&device->pending[expired]->busy,false);
        ++expired;
    }
    if(expired) {
        device->count-=expired;
        memmove(device->pending,device->pending+expired,device->count*sizeof(*device->pending));
    }
    OSStatus status=enqueuePCM(device,slot);
    if(status) {
        fprintf(stderr,"Mac AudioQueue enqueue failed (%d)\n",(int)status);
    } else if(!device->count && !atomic_load(&device->started) && !atomic_load(&audio->closing)) {
        status=AudioQueueStart(device->queue,NULL);
        if(!status) {
            atomic_store(&device->started,true);
            if(retry || getenv("GOW3_AUDIO_STATS")) fprintf(stderr,"Mac AudioQueue started\n");
        } else {
            fprintf(stderr,"Mac AudioQueue start failed (%d)\n",(int)status);
            // Reset returns flushed buffers via returned(), including when
            // the first buffer wasn't consumed during a failed start.
            OSStatus reset=AudioQueueReset(device->queue);
            if(reset) {
                fprintf(stderr,"Mac AudioQueue reset failed (%d), closing output until reopen\n",(int)reset);
                atomic_store(&audio->retryAt,UINT64_MAX);
                return;
            }
        }
    }
    if(status) {
        device->priming=true;
        atomic_store(&audio->retryAt,clock_gettime_nsec_np(CLOCK_UPTIME_RAW)+NSEC_PER_SEC);
    } else if(retry) atomic_store(&audio->retryAt,0);
}

static void disposeMacAudio(void *context) {
    G3Audio *audio=context;
    if(audio->device->queue) {
        OSStatus status=AudioQueueDispose(audio->device->queue,true);
        if(status) {
            // A callback might still reference this context.
            fprintf(stderr,"Mac AudioQueue dispose failed (%d), retaining callback storage\n",(int)status);
            return;
        }
    }
    free(audio);
}
#endif

void g3_audio_close(G3Audio *audio) {
    if (!audio) return;
#if TARGET_OS_IOS
    retireDevice(audio);
    free(audio);
#else
    dispatch_queue_t output=audio->output;
    atomic_store(&audio->closing,true);
    dispatch_async_f(output,audio,disposeMacAudio);
    dispatch_release(output);
#endif
}

#if TARGET_OS_IOS
static OSStatus resetQueue(G3Audio *audio, uint64_t generation, uint64_t epoch) {
    retireDevice(audio);
    G3AudioDevice *device=audio->device=acquireDevice(epoch);
    if(!device) return -108; // no context can safely be reused
    pthread_mutex_lock(&device->lifetime);
    if(audioEpoch()!=epoch) { pthread_mutex_unlock(&device->lifetime); return -50; }
    device->stats=audio->stats;
    device->gapPort=audio->diagPort;
    configurePCM(device,&audio->pcm,audio->bufferBytes/audio->pcm.mBytesPerFrame);
    atomic_store_explicit(&device->gapLastReturn,0,memory_order_relaxed);
    OSStatus status=AudioQueueNewOutput(&audio->pcm,returned,device,NULL,NULL,0,&device->queue);
    if(status) { pthread_mutex_unlock(&device->lifetime); return status; }
    { const char *audio=getenv("GOW3_AUDIO"); // GOW3_AUDIO=none : meme cadence, volume a zero
      if(audio && !strcmp(audio,"none")) AudioQueueSetParameter(device->queue,kAudioQueueParam_Volume,0); }
    for (int i=0;i<SLOTS;++i) {
        Slot *slot=&device->slots[i];
        status=AudioQueueAllocateBuffer(device->queue,audio->bufferBytes,&slot->buffer);
        if(status) { pthread_mutex_unlock(&device->lifetime); return status; }
        slot->buffer->mUserData=slot;
    }
    pthread_mutex_unlock(&device->lifetime);
    audio->generation=generation;
    audio->outputEpoch=epoch;
    audio->lastReturn=0;
    audio->lastProgress=audio->nextHealth=audio->nextRecoveryCheck=0;
    audio->startFailed=audio->watchdogFailed=audio->invalidated=false;
    return 0;
}

enum { G3AudioRetries=3 };
static void retryQueue(G3Audio *audio,OSStatus status,const char *stage,uint64_t now,bool watchdog) {
    audio->startFailed=true;
    audio->invalidated=status==kAudioQueueErr_QueueInvalidated;
    audio->watchdogFailed=watchdog && !audio->invalidated;
    if(audio->failures<G3AudioRetries) ++audio->failures;
    // Short initial retries; if a route remains bad, probe at most twice a
    // minute, only while session/scene/user intent permit output.
    audio->retryAt=now+(audio->failures<G3AudioRetries ? 1000000000ull : 30000000000ull);
    if(audio->invalidated) retireDevice(audio);
    audio->retryLogged=true;
    g3_mobile_log("audio-queue-error stage=%s code=%d mode=%s invalidated=%d",stage,(int)status,
                  audio->failures<G3AudioRetries ? "retry" : "half-open",audio->invalidated);
}
static bool cancelRecoveredWatchdog(G3Audio *audio,uint64_t now) {
    G3AudioDevice *device=audio->device;
    if(!audio->watchdogFailed || !device || !device->started) return false;
    UInt32 running=0,size=sizeof running;
    pthread_mutex_lock(&device->lifetime);
    OSStatus status=device->queue && !device->parked ?
        AudioQueueGetProperty(device->queue,kAudioQueueProperty_IsRunning,&running,&size) : kAudioQueueErr_QueueInvalidated;
    pthread_mutex_unlock(&device->lifetime);
    if(status || !running) return false;
    // Completion may have arrived during the check itself.
    uint32_t completion=atomic_load_explicit(&device->callbacks,memory_order_acquire);
    if(completion==audio->lastReturn) return false;
    audio->lastReturn=completion;
    audio->lastProgress=now;
    audio->failures=0;
    audio->startFailed=audio->watchdogFailed=audio->retryLogged=false;
    g3_mobile_log("audio-queue-recovered-during-backoff");
    return true;
}
static void observeQueue(G3Audio *audio,uint64_t now) {
    G3AudioDevice *device=audio->device;
    if(now<audio->nextHealth) return;
    audio->nextHealth=now+250000000;
    uint32_t completion=atomic_load_explicit(&device->callbacks,memory_order_acquire);
    bool progressed=completion!=audio->lastReturn;
    if(progressed || !audio->lastProgress || atomic_load(&device->queued)==0) {
        audio->lastReturn=completion;
        audio->lastProgress=now;
        if(audio->failures && progressed) {
            audio->failures=0;
            if(audio->retryLogged) g3_mobile_log("audio-queue-recovered callbacks=%u",completion);
            audio->retryLogged=false;
        }
    } else if(device->started && atomic_load(&device->queued)>0 && now-audio->lastProgress>=1000000000) {
        UInt32 running=0,size=sizeof running;
        pthread_mutex_lock(&device->lifetime);
        OSStatus status=device->queue && !device->parked ?
            AudioQueueGetProperty(device->queue,kAudioQueueProperty_IsRunning,&running,&size) : kAudioQueueErr_QueueInvalidated;
        pthread_mutex_unlock(&device->lifetime);
        retryQueue(audio,status,status ? "watchdog-property" : running ? "watchdog-no-callback" : "watchdog-not-running",now,true);
    }
    if(audio->device && audio->stats && now>=audio->nextStats) {
        audio->nextStats=now+5000000000;
        g3_mobile_log("audio-queue-stats frames=%u accepted=%u empty=%u full=%u queuedBytes=%d callbacksTotal=%u priming=%u epoch=%llu port=%d",
            audio->bufferBytes/audio->pcm.mBytesPerFrame,audio->accepted,audio->emptyBeforeWrite,
            audio->rejectedFull,atomic_load(&device->queued),completion,device->count,(unsigned long long)device->epoch,audio->diagPort);
        audio->accepted=audio->emptyBeforeWrite=audio->rejectedFull=0;
    }
}
#endif

G3Audio *g3_audio_open(int channels, int floating, int frames) {
    if(frames<256 || frames>2048 || frames%256 || channels<1 || channels>2) return NULL;
    G3Audio *audio=calloc(1,sizeof(*audio));
    if (!audio) return NULL;
    UInt32 width=floating ? 4 : 2;
    AudioStreamBasicDescription pcm={
        .mSampleRate=48000,.mFormatID=kAudioFormatLinearPCM,
        .mFormatFlags=kAudioFormatFlagIsPacked | (floating ? kAudioFormatFlagIsFloat : kAudioFormatFlagIsSignedInteger),
        .mBytesPerPacket=width*channels,.mFramesPerPacket=1,
        .mBytesPerFrame=width*channels,.mChannelsPerFrame=channels,.mBitsPerChannel=width*8
    };
#if TARGET_OS_IOS
    audio->pcm=pcm;
    audio->bufferBytes=frames*pcm.mBytesPerFrame;
    audio->stats=g3_mobile_env_flag("GOW3_AUDIO_STATS");
    // Initial setup/recovery is lazy; don't open a new queue while inactive.
    return audio;
#else
    G3AudioDevice *device=audio->device=&audio->macDevice;
    configurePCM(device,&pcm,frames);
    audio->output=dispatch_queue_create("org.gow3apple.audio.output",DISPATCH_QUEUE_SERIAL);
    if(!audio->output) { free(audio); return NULL; }
    audio->bufferWindow=(uint64_t)SLOTS*frames*NSEC_PER_SEC/48000;
    if (AudioQueueNewOutput(&pcm,returned,device,NULL,NULL,0,&device->queue)) goto fail;
    for (int i=0;i<SLOTS;i++) {
        Slot *slot=&device->slots[i];
        slot->owner=audio;
        if (AudioQueueAllocateBuffer(device->queue,frames*pcm.mBytesPerFrame,&slot->buffer)) goto fail;
        slot->buffer->mUserData=slot;
    }
    return audio;
fail:
    g3_audio_close(audio);
    return NULL;
#endif
}

int g3_audio_queued(G3Audio *audio) {
#if TARGET_OS_IOS
    G3MobileState scene=g3_mobile_state();
    uint64_t epoch=audioEpoch();
    if (!scene.active || !(epoch&1) || audio->startFailed || audio->generation!=scene.generation ||
        audio->outputEpoch!=epoch) return 0;
#else
    // Pending work behind a stalled start is not playback.
    if(!atomic_load(&audio->device->started)) return 0;
#endif
    return audio->device ? atomic_load(&audio->device->queued) : 0;
}

int g3_audio_write(G3Audio *audio,const void *samples,int bytes) {
#if TARGET_OS_IOS
    G3MobileState scene=g3_mobile_state();
    uint64_t epoch=audioEpoch();
    // The independent stopper handles pending audio without producer
    // traffic. A parked guest call has no device lock or API to wait for.
    if(!scene.active || !(epoch&1)) {
        if(audio->stats && (!audio->loggedGate || audio->gatedGeneration!=scene.generation || audio->gatedEpoch!=epoch)) {
            audio->loggedGate=true;
            audio->gatedGeneration=scene.generation; audio->gatedEpoch=epoch;
            g3_mobile_log("audio-write-gated port=%d generation=%llu epoch=%llu sceneActive=%d outputReady=%d",
                audio->diagPort,(unsigned long long)scene.generation,(unsigned long long)epoch,scene.active,(int)(epoch&1));
        }
        return 0;
    }
    bool replaced=audio->generation!=scene.generation || audio->outputEpoch!=epoch;
    if(replaced) {
        retireDevice(audio);
        audio->failures=0;
        audio->accepted=audio->emptyBeforeWrite=audio->rejectedFull=0;
        audio->nextStats=0;
        audio->retryLogged=audio->watchdogFailed=audio->invalidated=false;
        audio->generation=scene.generation;
        audio->outputEpoch=epoch;
        audio->startFailed=true;
        audio->retryAt=0;
    }
    uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    uint64_t wake=atomic_load_explicit(&retryWake,memory_order_relaxed);
    if(wake!=audio->retryWakeSeen) {
        audio->retryWakeSeen=wake;
        if(audio->startFailed) { audio->retryAt=0; audio->failures=0; }
    }
    if(audio->startFailed && audio->watchdogFailed && audio->device && now>=audio->nextRecoveryCheck &&
       atomic_load_explicit(&audio->device->callbacks,memory_order_acquire)!=audio->lastReturn) {
        audio->nextRecoveryCheck=now+250000000;
        (void)cancelRecoveredWatchdog(audio,now);
    }
    if(audio->startFailed) {
        if(now<audio->retryAt) return 0;
        if(!cancelRecoveredWatchdog(audio,now)) {
            OSStatus status=resetQueue(audio,scene.generation,epoch);
            if(status) { retryQueue(audio,status,"create",now,false); return 0; }
        }
    }
    G3MobileState current=g3_mobile_state();
    if(!current.active || current.generation!=scene.generation || audioEpoch()!=epoch) return 0;
    observeQueue(audio,now);
    if(audio->startFailed) return 0;
    if(audio->stats && audio->device->started && !audio->device->count && !atomic_load(&audio->device->queued)) ++audio->emptyBeforeWrite;
#endif
    G3AudioDevice *device=audio->device;
#if TARGET_OS_IOS
    // The park worker may dispose AudioQueue's buffer objects after the
    // previous epoch read; validation uses immutable port metadata.
    if(!samples || bytes<=0 || (unsigned)bytes>audio->bufferBytes) return 0;
#else
    if (!samples || bytes<=0 || (unsigned)bytes>device->slots[0].buffer->mAudioDataBytesCapacity) return 0;
    uint64_t now=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    if(now<atomic_load(&audio->retryAt)) return 0;
#endif
    for (int i=0;i<SLOTS;++i) {
        Slot *slot=device->slots+i;
        if (atomic_exchange(&slot->busy,1)) continue;
#if TARGET_OS_IOS
        pthread_mutex_lock(&device->lifetime);
        if(audioEpoch()!=epoch || device->parked || !device->queue) {
            pthread_mutex_unlock(&device->lifetime); atomic_store(&slot->busy,0); return 0;
        }
#endif
        memcpy(slot->buffer->mAudioData,samples,bytes);
        slot->buffer->mAudioDataByteSize=bytes;
#if !TARGET_OS_IOS
        slot->expires=now+audio->bufferWindow;
        dispatch_async_f(audio->output,slot,submitMacBuffer);
        return 1;
#else
        OSStatus enqueue=enqueuePCM(device,slot);
        if (enqueue) {
            pthread_mutex_unlock(&device->lifetime);
            retryQueue(audio,enqueue,"enqueue",now,false);
            return 0;
        }
        if (!device->started && !device->count) {
            if(audioEpoch()!=epoch || !g3_mobile_state().active) {
                pthread_mutex_unlock(&device->lifetime); return 0;
            }
            OSStatus start=AudioQueueStart(device->queue,NULL);
            device->started=!start;
            if(start) { pthread_mutex_unlock(&device->lifetime); retryQueue(audio,start,"start",now,false); return 0; }
            g3_mobile_log("audio-queue-start frames=%u epoch=%llu",
                audio->bufferBytes/audio->pcm.mBytesPerFrame,(unsigned long long)epoch);
        }
        pthread_mutex_unlock(&device->lifetime);
        if(audio->stats) ++audio->accepted;
        return 1;
#endif
    }
#if TARGET_OS_IOS
    if(audio->stats) ++audio->rejectedFull;
#endif
    return 0;
}

#if TARGET_OS_IOS
void g3_audio_diag_port(G3Audio *a,int port) { if(a) a->diagPort=port; }
uint64_t g3_audio_diag_epoch(void) { uint64_t e=audioEpoch(); return (e&1) && g3_mobile_state().active ? e : 0; }
#endif
