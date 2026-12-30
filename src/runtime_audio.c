/* libSceAudioOut on SDL3 audio streams. sceAudioOutOutput returns once per
 * buffer period on a steady clock, like PS4 hardware: FMOD's output thread
 * reads 256-frame slots out of its mixer's 512-frame ring, and returning in
 * bursts (whenever the device pulls a quantum) lets it overtake the mixer and
 * play stale halves - a click every 10.7 ms. Play keeps an ordered reserve
 * of real PCM in AudioQueue. The lowest SDL queue level of
 * each window is steered to two buffers (silence prefill on underrun, ±3%
 * cadence corrections), which also absorbs device clock drift. Without an audio device (headless runs, GOW3_AUDIO=none)
 * ports only follow the clock. */
#define _GNU_SOURCE
#include "runtime.h"
#include "runtime_audio_wait.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <pthread.h>
#include <time.h>
#ifdef GOW3_IOS
#include "packaging/ios/Audio.h"
#include "packaging/ios/AudioPacePolicy.h"
#ifdef GOW3_IOS_PLAY
#include "packaging/ios/AudioDeadline.h"
#endif
#if TARGET_OS_IOS
#include "packaging/ios/MobileLog.h"
#include <stdatomic.h>
static atomic_uint tracing_ports;
#define G3_AUDIO_GAP_RUNTIME 1
#include "packaging/ios/AudioGapDiag.h"
static _Atomic uint64_t gapSerial;
_Thread_local G3AudioWaitWindow g3_audio_wait;
static _Thread_local uint64_t gapWaitNext;
static _Thread_local uint64_t gapBatch, gapReturnUptime, gapNextEntry;
static _Thread_local uint64_t previous_end,previous_cpu,entry_cpu,previous_epoch;
#endif
typedef G3Audio OutputStream;
#define stream_queued g3_audio_queued
#define stream_write g3_audio_write
#define stream_close g3_audio_close
#else
#include <SDL3/SDL.h>
typedef SDL_AudioStream OutputStream;
#define stream_queued SDL_GetAudioStreamQueued
#define stream_write SDL_PutAudioStreamData
#define stream_close SDL_DestroyAudioStream
#endif

#define PORTS 25
#define ERR_NOT_OPENED ((int32_t)0x80260001)
#define ERR_INVALID_PORT ((int32_t)0x80260003)
#define ERR_INVALID_POINTER ((int32_t)0x80260004)
#define ERR_PORT_FULL ((int32_t)0x80260005)
#define ERR_INVALID_SIZE ((int32_t)0x80260006)
#define ERR_INVALID_FORMAT ((int32_t)0x80260007)
#define ERR_INVALID_FREQ ((int32_t)0x80260008)
#define ERR_INVALID_VOLUME ((int32_t)0x80260009)
#define ERR_INVALID_TYPE ((int32_t)0x8026000A)
#define ERR_ALREADY_INIT ((int32_t)0x8026000E)
#define ERR_NOT_INIT ((int32_t)0x8026000F)
#define VOLUME_0DB 32768

typedef struct {
    int used, type, channels, is_float, frames, sample_bytes, std_layout, downmix;
    int32_t volume[8];
    OutputStream *stream;
    uint64_t next_deadline_ns; /* next return of sceAudioOutOutput */
#ifdef GOW3_IOS
    uint64_t last_wake_ns;
#else
    int64_t adjust_ns; int window_min, window_count; /* SDL queue level control */
#endif
    uint64_t last_output_us;
    pthread_mutex_t lock;
    FILE *dump;                     /* GOW3_AUDIO_DUMP: raw converted PCM per port */
    int stats;
    uint64_t stat_start_ns, stat_last_ns, stat_max_gap_ns; /* GOW3_AUDIO_STATS */
#if defined(GOW3_IOS) && TARGET_OS_IOS
    struct { uint64_t epoch,start,idle,cpu,table,lock,pack,pace,wake,submit; unsigned real,null,sent,single,batch,matched; } ledger;
    uint64_t gapNextPace[3],gapNextLow,gapEpoch;
#endif
    unsigned stat_starved, stat_buffers; int stat_min_queued;
} Port;
typedef struct { uint16_t output; uint8_t channel, reserved; int16_t volume; uint16_t reroute; uint64_t flag, reserved64[2]; } PortState;
_Static_assert(sizeof(PortState)==32,"AudioOut port state layout");

static pthread_mutex_t table_lock=PTHREAD_MUTEX_INITIALIZER;
static Port ports[PORTS];
static int initialized;
#ifndef GOW3_IOS
static int sdl_ready=-1;
#endif
static size_t buffers_out, ports_opened;

static uint64_t now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC,&t); return (uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec; }
static void sleep_until(uint64_t deadline) {
#ifdef _WIN32
    /* winpthreads' clock_nanosleep only takes CLOCK_REALTIME (EINVAL otherwise). */
    for (uint64_t now=now_ns(); now<deadline; now=now_ns()) compat_sleep_ns(deadline-now);
#elif defined(GOW3_IOS)
    for (uint64_t now=now_ns(); now<deadline; now=now_ns()) {
        uint64_t delta=deadline-now;
        struct timespec delay={delta/1000000000,delta%1000000000};
        nanosleep(&delay,NULL);
    }
#elif defined(__APPLE__)
    /* Darwin has no clock_nanosleep. Recheck the monotonic deadline after each
     * relative SDL sleep, including an early wakeup. */
    for (uint64_t now=now_ns(); now<deadline; now=now_ns()) SDL_DelayNS(deadline-now);
#else
    struct timespec t={(time_t)(deadline/1000000000u),(long)(deadline%1000000000u)};
    while (clock_nanosleep(CLOCK_MONOTONIC,TIMER_ABSTIME,&t,NULL)) {}
#endif
}
#ifndef GOW3_IOS
static int sdl_audio(void) {
    if (sdl_ready<0) {
        const char *mode=getenv("GOW3_AUDIO");
        sdl_ready = (!mode || strcmp(mode,"none")) && SDL_InitSubSystem(SDL_INIT_AUDIO);
        printf("Runtime: audio backend %s\n", sdl_ready ? SDL_GetCurrentAudioDriver() : "timer (silent)");
    }
    return sdl_ready;
}
#endif
static int port_range(int type, int *first, int *last) {
    switch (type) {
    case 0: *first=0; *last=7; return 1;      /* main */
    case 1: *first=8; *last=8; return 1;      /* bgm */
    case 2: *first=9; *last=12; return 1;     /* voice */
    case 3: *first=13; *last=16; return 1;    /* personal */
    case 4: *first=17; *last=20; return 1;    /* pad speaker */
    case 126: *first=21; *last=22; return 1;  /* audio3d */
    case 127: *first=23; *last=24; return 1;  /* aux */
    default: return 0;
    }
}
/* SDL's 7.1-to-stereo matrix keeps only ~0.21 of the front channels (-13.5 dB), so the game
   was far too quiet on stereo outputs. Folds SDL-ordered FL FR C LFE BL BR SL SR frames to
   stereo in place: fronts at full level, center and surrounds at -3 dB, LFE dropped, clamped.
   Returns the stereo byte count. */
static size_t downmix_stereo(unsigned char *buf, size_t frames, int is_float) {
    const float k=0.70710678f;
    for (size_t f=0;f<frames;++f) {
        float s[8], lr[2];
        for (int c=0;c<8;++c) {
            if (is_float) memcpy(&s[c],buf+(f*8+(size_t)c)*4,4);
            else { int16_t v; memcpy(&v,buf+(f*8+(size_t)c)*2,2); s[c]=(float)v/32768.0f; }
        }
        lr[0]=s[0]+k*(s[2]+s[4]+s[6]); lr[1]=s[1]+k*(s[2]+s[5]+s[7]);
        for (int c=0;c<2;++c) {
            float v=lr[c]<-1.0f ? -1.0f : lr[c]>1.0f ? 1.0f : lr[c];
            if (is_float) memcpy(buf+(f*2+(size_t)c)*4,&v,4);
            else { int16_t o=(int16_t)(v*32767.0f); memcpy(buf+(f*2+(size_t)c)*2,&o,2); }
        }
    }
    return frames*2*(is_float ? 4u : 2u);
}
static Port *port_of(int32_t handle, int32_t *error) {
    int id=handle & 0xff;
    if ((handle & 0x3f000000)!=0x20000000 || id>=PORTS) { *error=ERR_INVALID_PORT; return NULL; }
    if (!ports[id].used) { *error=ERR_NOT_OPENED; return NULL; }
    return &ports[id];
}

static ABI int32_t audio_init(void) {
    pthread_mutex_lock(&table_lock);
    int32_t r=initialized ? ERR_ALREADY_INIT : 0;
    initialized=1;
    pthread_mutex_unlock(&table_lock);
    return r;
}
static ABI int32_t audio_open(int32_t user, int32_t type, int32_t index, uint32_t length, uint32_t freq, uint32_t param) {
    (void)user; (void)index;
    if (!initialized) return ERR_NOT_INIT;
    if (!length || length>2048 || (length & 0xff)) return ERR_INVALID_SIZE;
    if (freq!=48000) return ERR_INVALID_FREQ;
    uint32_t format=param & 0xff;
    if (format>7) return ERR_INVALID_FORMAT;
    int first, last;
    if (!port_range(type,&first,&last)) return ERR_INVALID_TYPE;
    static const int channels[8]={1,2,8,1,2,8,8,8};
    pthread_mutex_lock(&table_lock);
    int id=-1;
    for (int i=first;i<=last;++i) if (!ports[i].used) { id=i; break; }
    if (id<0) { pthread_mutex_unlock(&table_lock); return ERR_PORT_FULL; }
    Port *p=&ports[id];
    memset(p,0,sizeof(*p));
    pthread_mutex_init(&p->lock,NULL);
    p->used=1; p->type=type; p->channels=channels[format]; p->is_float=format>=3 && format!=6;
    p->sample_bytes=p->is_float ? 4 : 2; p->frames=(int)length; p->std_layout=format>=6;
    for (int c=0;c<8;++c) p->volume[c]=VOLUME_0DB;
#ifdef GOW3_IOS
    p->downmix=p->channels==8;
    p->stream=g3_audio_open(p->downmix ? 2 : p->channels,p->is_float,p->frames);
    if (!p->stream) {
        p->used=0;
        pthread_mutex_destroy(&p->lock);
        pthread_mutex_unlock(&table_lock);
        return ERR_NOT_OPENED;
    }
#else
    if (sdl_audio()) {
        SDL_AudioSpec device; int device_frames;
        p->downmix=p->channels==8 && SDL_GetAudioDeviceFormat(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK,&device,&device_frames)
                   && device.channels==2;
        SDL_AudioSpec spec={p->is_float ? SDL_AUDIO_F32 : SDL_AUDIO_S16, p->downmix ? 2 : p->channels, 48000};
        p->stream=SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK,&spec,NULL,NULL);
        if (p->stream) SDL_ResumeAudioStreamDevice(p->stream);
        else fprintf(stderr,"Runtime: SDL audio stream failed (%s); port %d uses the timer sink\n",SDL_GetError(),id);
    }
#endif
#if defined(GOW3_IOS) && TARGET_OS_IOS
    const char *stats=getenv("GOW3_AUDIO_STATS");
    p->stats=stats && !strcmp(stats,"1");
    if(p->stats) { g3_audio_diag_port(p->stream,id); atomic_fetch_add(&tracing_ports,1); }
#else
    p->stats=getenv("GOW3_AUDIO_STATS")!=NULL;
#endif
#if G3_AIR_WIDE_FIRST_RECT
    const char *dump=NULL;
#else
    const char *dump=getenv("GOW3_AUDIO_DUMP");
#endif
    if (dump) {
        char path[4096];
        snprintf(path,sizeof(path),"%s.port%d.%dch.%s",dump,id,p->downmix ? 2 : p->channels,p->is_float ? "f32" : "s16");
        p->dump=fopen(path,"wb");
    }
    ++ports_opened;
    pthread_mutex_unlock(&table_lock);
    printf("Runtime: audio port %d opened (type %d, %d ch, %s, %u frames%s)\n",id,type,p->channels,p->is_float ? "float" : "s16",length,
           p->downmix ? ", downmixed to stereo" : "");
    return (type<<16) | id | 0x20000000;
}
static ABI int32_t audio_close(int32_t handle) {
    pthread_mutex_lock(&table_lock);
    int32_t error=0;
    Port *p=port_of(handle,&error);
    if (p) {
        pthread_mutex_lock(&p->lock);
#if defined(GOW3_IOS) && TARGET_OS_IOS
        if(p->stats) atomic_fetch_sub(&tracing_ports,1);
#endif
        if (p->stream) stream_close(p->stream);
        if (p->dump) fclose(p->dump);
        p->dump=NULL;
        p->stream=NULL; p->used=0;
        pthread_mutex_unlock(&p->lock);
    }
    pthread_mutex_unlock(&table_lock);
    return p ? 0 : error;
}
static inline uint64_t entry_stamp(void) {
#if defined(GOW3_IOS) && TARGET_OS_IOS
    if (atomic_load_explicit(&tracing_ports,memory_order_relaxed)) {
        uint64_t ns=now_ns(); entry_cpu=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID); return ns;
    }
#endif
    return 0;
}
static inline void api_finished(uint64_t stamp,bool fedBatch) {
#if defined(GOW3_IOS) && TARGET_OS_IOS
    if(stamp) {
        previous_epoch=g3_audio_diag_epoch();
        previous_cpu=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
        previous_end=now_ns();
        gapReturnUptime=g3_audio_gap_enabled() ? clock_gettime_nsec_np(CLOCK_UPTIME_RAW) : 0;
        const uint64_t generation=g3_audio_wait.generation+1;
        g3_audio_wait=(G3AudioWaitWindow){.generation=generation,.epoch=previous_epoch,
            .opened=fedBatch && previous_epoch ? gapReturnUptime : 0};
        gapBatch=0;
    }
#else
    (void)stamp; (void)fedBatch;
#endif
}
#if defined(GOW3_IOS) && defined(GOW3_IOS_PLAY)
// Guest threads already inherit interactive QoS on iPhone. Request a
// preemptible budget once the dedicated driver's first output has returned.
// Its pthread exits with the driver and is never reused for other work.
static void schedule_driver(uint64_t period) {
    static _Thread_local bool configured;
    if(configured) return;
    configured=true;
    if(!g3AudioDriverThread()) return;
    uint64_t budget=0;
    kern_return_t status=g3AudioDeadline(period,&budget);
#if TARGET_OS_IOS
    g3_mobile_log("audio-deadline status=%d periodNs=%llu budgetNs=%llu",status,
                  (unsigned long long)period,(unsigned long long)budget);
#else
    if(status || getenv("GOW3_AUDIO_STATS"))
        fprintf(stderr,"Mac audio deadline status=%d periodNs=%llu budgetNs=%llu\n",status,
                (unsigned long long)period,(unsigned long long)budget);
#endif
}
#endif
/* `pace`: wait for this port's next period. sceAudioOutOutputs waits once for all its ports. */
static int32_t output_port(int32_t handle, const void *data, int pace, uint64_t entry,int batch) {
#if defined(GOW3_IOS) && TARGET_OS_IOS
    uint64_t pre=entry ? now_ns() : 0;
#else
    (void)entry; (void)batch;
#endif
    int32_t error=0;
    pthread_mutex_lock(&table_lock);
    Port *p=port_of(handle,&error);
    pthread_mutex_unlock(&table_lock);
    if (!p) return error;
#if defined(GOW3_IOS) && TARGET_OS_IOS
    uint64_t table=entry ? now_ns() : 0;
#endif
    pthread_mutex_lock(&p->lock);
#if defined(GOW3_IOS) && TARGET_OS_IOS
    uint64_t locked=entry && p->stats ? now_ns() : 0;
    uint64_t ep=locked ? g3_audio_diag_epoch() : 0;
    if(gapBatch && ep && ep!=p->gapEpoch) {
        memset(p->gapNextPace,0,sizeof(p->gapNextPace));p->gapNextLow=0;p->gapEpoch=ep;
    }
    if(ep!=p->ledger.epoch) {
        memset(&p->ledger,0,sizeof(p->ledger));
        p->ledger.epoch=ep;
        p->stat_start_ns=p->stat_max_gap_ns=p->stat_starved=p->stat_buffers=0;
    }
    if(ep) {
        if(!p->ledger.start) p->ledger.start=entry;
        if(data) ++p->ledger.real; else ++p->ledger.null;
        if(batch) ++p->ledger.batch; else ++p->ledger.single;
        p->ledger.table+=table-pre; p->ledger.lock+=locked-table;
        if(previous_end>=p->ledger.start && previous_end<=entry && previous_epoch==ep && previous_cpu && previous_cpu<=entry_cpu) {
            ++p->ledger.matched; p->ledger.idle+=entry-previous_end; p->ledger.cpu+=entry_cpu-previous_cpu;
        }
    }
#endif
    size_t samples=(size_t)p->frames*(size_t)p->channels, bytes=samples*(size_t)p->sample_bytes;
    uint64_t period=(uint64_t)p->frames*1000000000u/48000u;
    if (data) {
#if G3_AIR_WIDE_FIRST_RECT
        /* Metadata only. Keep the stock ABI and cadence, never read or create PCM. */
        static const unsigned char converted[2048*8*4]={0};
        if (p->downmix) bytes=(size_t)p->frames*2u*(size_t)p->sample_bytes;
#else
        /* Apply per-channel volume and map PS4 8ch (L R C LFE SL SR BL BR) to SDL 7.1 order. */
        unsigned char converted[2048*8*4];
        static const int remap[8]={0,1,2,3,6,7,4,5};
        for (size_t f=0;f<(size_t)p->frames;++f) for (int c=0;c<p->channels;++c) {
            int target=p->channels==8 && !p->std_layout ? remap[c] : c;
            size_t from=f*(size_t)p->channels+(size_t)c, to=f*(size_t)p->channels+(size_t)target;
            float gain=(float)p->volume[c]/VOLUME_0DB;
            if (p->is_float) { float v; memcpy(&v,(const char *)data+from*4,4); v*=gain; memcpy(converted+to*4,&v,4); }
            else { int16_t v; memcpy(&v,(const char *)data+from*2,2); v=(int16_t)((float)v*gain); memcpy(converted+to*2,&v,2); }
        }
        if (p->downmix) bytes=downmix_stereo(converted,(size_t)p->frames,p->is_float);
        if (p->dump) fwrite(converted,1,bytes,p->dump);
#endif
#if defined(GOW3_IOS) && TARGET_OS_IOS
        if (ep) {
            uint64_t now=now_ns();
            p->ledger.pack+=now-locked;
#else
        if (p->stats) {
            uint64_t now=now_ns();
#endif
            if (!p->stat_start_ns) { p->stat_start_ns=now; p->stat_min_queued=1<<30; }
            else if (now-p->stat_last_ns>p->stat_max_gap_ns) p->stat_max_gap_ns=now-p->stat_last_ns;
            p->stat_last_ns=now; ++p->stat_buffers;
            if (p->stream) {
                int queued=stream_queued(p->stream);
                if (queued<p->stat_min_queued) p->stat_min_queued=queued;
                if (queued==0) ++p->stat_starved;
            }
            if (now-p->stat_start_ns>=5000000000u) {
#if defined(GOW3_IOS) && TARGET_OS_IOS
                /* Host-owned numeric diagnostics; never accept guest stdout as an audio record. */
                g3_mobile_log("audio-guest-stats port=%d buffers=%u expected=%u maxGapMs=%.2f minQueuedBytes=%d starved=%u",
                              (int)(p-ports),p->stat_buffers,(unsigned)(5u*48000u/(unsigned)p->frames),p->stat_max_gap_ns/1e6,
                              p->stream ? p->stat_min_queued : -1,p->stat_starved);
#else
                printf("Audio stats port %d: %u buffers/5s (expected %u), max gap %.2f ms, min queued %d bytes, starved %u\n",
                       (int)(p-ports),p->stat_buffers,(unsigned)(5u*48000u/(unsigned)p->frames),p->stat_max_gap_ns/1e6,
                       p->stat_min_queued,p->stat_starved);
#endif
                p->stat_start_ns=now; p->stat_max_gap_ns=0; p->stat_starved=0; p->stat_buffers=0; p->stat_min_queued=1<<30;
            }
        }
        if (pace) {
            uint64_t now=now_ns();
#if defined(GOW3_IOS) && TARGET_OS_IOS
            if(gapBatch && ep) {
                unsigned kind=g3GapPaceBefore(now,p->next_deadline_ns,period);
                if(kind && g3GapSample(now,&p->gapNextPace[kind-G3GapAlreadyLate],250000000u))
                    g3_audio_gap_record((G3GapEvent){clock_gettime_nsec_np(CLOCK_UPTIME_RAW),ep,gapBatch,
                        now-p->next_deadline_ns,period,0,kind,(int)(p-ports)});
            }
#endif
            if (!p->next_deadline_ns || now>p->next_deadline_ns+8*period) p->next_deadline_ns=now; /* start or stall: restart cadence */
            else {
                uint64_t wake=p->next_deadline_ns;
#ifdef GOW3_IOS
                wake=g3AudioWake(wake,p->last_wake_ns,period);
#endif
                sleep_until(wake);
#if defined(GOW3_IOS) && TARGET_OS_IOS
                if(ep) {
                    uint64_t woke=now_ns(); p->ledger.pace+=woke-now;
                    if(now<wake && woke>wake) p->ledger.wake+=woke-wake;
                    if(gapBatch && g3GapOverslept(now,wake,woke) &&
                       g3GapSample(woke,&p->gapNextPace[G3GapOversleep-G3GapAlreadyLate],250000000u))
                        g3_audio_gap_record((G3GapEvent){clock_gettime_nsec_np(CLOCK_UPTIME_RAW),ep,gapBatch,
                            woke-wake,period,woke-now,G3GapOversleep,(int)(p-ports)});
                }
#endif
            }
#ifdef GOW3_IOS
            p->last_wake_ns=now_ns();
#endif
            p->next_deadline_ns+=period;
        }
        if (p->stream) {
            int queued=stream_queued(p->stream);
#if defined(GOW3_IOS) && TARGET_OS_IOS
            if(gapBatch && ep && queued>=0 && queued<(int)bytes) {
                uint64_t up=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
                if(g3GapSample(up,&p->gapNextLow,250000000u))
                    g3_audio_gap_record((G3GapEvent){up,ep,gapBatch,(uint64_t)queued,bytes,0,G3GapLow,(int)(p-ports)});
            }
#endif
#ifdef GOW3_IOS
            // Do not speed up twice for the same late wake. First repay
            // missed deadlines, then correct persistent device-clock drift.
            if(pace) {
                int level=queued/(int)bytes;
                int target=g3AudioReserve(p->frames);
                uint64_t next=p->last_wake_ns+period;
                if(!level) {
                    if(p->next_deadline_ns<p->last_wake_ns) p->next_deadline_ns=next;
                } else if(level>target) p->next_deadline_ns=next+period/32;
                else if(level<target-1 && p->next_deadline_ns+period/4>=next)
                    p->next_deadline_ns-=period/32;
            }
#else
            int low=2*(int)bytes;
            if (queued<(int)bytes) {
                static const unsigned char silence[2048*8*4];
                stream_write(p->stream,silence,low-queued<(int)bytes ? low-queued : (int)bytes);
                queued=low;
            }
            // SDL devices may drain several blocks at once. Control the
            // minimum over a window to account for the sawtooth.
            if (!p->window_count || queued<p->window_min) p->window_min=queued;
            if (++p->window_count==32) {
                p->adjust_ns=p->window_min>low+2*(int)bytes ? (int64_t)(period/32) : p->window_min<low ? -(int64_t)(period/32) : 0;
                p->window_count=0;
            }
            p->next_deadline_ns+=(uint64_t)p->adjust_ns;
#endif
#if defined(GOW3_IOS) && TARGET_OS_IOS
            uint64_t submitted=ep ? now_ns() : 0;
            int sent=stream_write(p->stream,converted,(int)bytes);
            if(ep) { if(sent) ++p->ledger.sent; p->ledger.submit+=now_ns()-submitted; }
#else
            stream_write(p->stream,converted,(int)bytes);
#endif
        }
        ++buffers_out;
    }
    uint64_t returned=now_ns();
    p->last_output_us=returned/1000;
#if defined(GOW3_IOS) && TARGET_OS_IOS
    if(ep && returned-p->ledger.start>=5000000000ull && ep==g3_audio_diag_epoch()) {
        uint64_t lo=now_ns(), up=clock_gettime_nsec_np(CLOCK_UPTIME_RAW), hi=now_ns();
        g3_mobile_log("audio-source-window port=%d epoch=%llu startNs=%llu endNs=%llu real=%u null=%u realAccepted=%u monoLo=%llu uptime=%llu monoHi=%llu",
            (int)(p-ports),(unsigned long long)ep,(unsigned long long)p->ledger.start,(unsigned long long)returned,
            p->ledger.real,p->ledger.null,p->ledger.sent,
            (unsigned long long)lo,(unsigned long long)up,(unsigned long long)hi);
        g3_mobile_log("audio-source-sums port=%d endNs=%llu single=%u batch=%u sameThreadCalls=%u outsideWallNs=%llu outsideCpuNs=%llu tableNs=%llu lockNs=%llu packNs=%llu paceNs=%llu wakeLateNs=%llu realSubmitNs=%llu",
            (int)(p-ports),(unsigned long long)returned,p->ledger.single,p->ledger.batch,p->ledger.matched,
            (unsigned long long)p->ledger.idle,(unsigned long long)p->ledger.cpu,(unsigned long long)p->ledger.table,
            (unsigned long long)p->ledger.lock,(unsigned long long)p->ledger.pack,(unsigned long long)p->ledger.pace,
            (unsigned long long)p->ledger.wake,(unsigned long long)p->ledger.submit);
        memset(&p->ledger,0,sizeof(p->ledger)); p->ledger.epoch=ep; p->ledger.start=returned;
    }
#endif
    pthread_mutex_unlock(&p->lock);
#if defined(GOW3_IOS) && defined(GOW3_IOS_PLAY)
    if(pace && data) schedule_driver(period);
#endif
    return data ? (int32_t)samples : 0;
}
static ABI int32_t audio_output(int32_t handle, const void *data) { uint64_t e=entry_stamp(); int32_t r=output_port(handle,data,1,e,0); api_finished(e,false); return r; }
typedef struct { int32_t handle; const void *data; } OutputParam;
static ABI int32_t audio_outputs(const OutputParam *params, uint32_t count) {
    uint64_t e=entry_stamp();
#if defined(GOW3_IOS) && TARGET_OS_IOS
    const G3AudioWaitWindow wait=g3_audio_wait;
    g3_audio_wait.opened=0;
#endif
    if (!params) return ERR_INVALID_POINTER;
    if (!count || count>PORTS) return ERR_PORT_FULL;
    int32_t result=0;
#if defined(GOW3_IOS) && TARGET_OS_IOS
    if(e && g3_audio_gap_enabled()) {
        gapBatch=atomic_fetch_add_explicit(&gapSerial,1,memory_order_relaxed)+1;
        uint64_t ep=g3_audio_diag_epoch();
        if(ep && gapReturnUptime && previous_end<=e && previous_epoch==ep && previous_cpu && previous_cpu<=entry_cpu) {
            uint64_t up=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
            // Only classify a long return-to-entry gap from the same live batch thread/epoch.
            if(wait.opened && wait.epoch==ep && up>wait.opened && up-wait.opened>10000000u &&
               g3GapSample(up,&gapWaitNext,250000000u)) {
                const bool matched=!wait.busy && wait.kind && wait.bestWall-wait.bestCpu>=1000000u &&
                    wait.bestStart>=wait.opened &&
                    wait.bestStart<=up && wait.bestWall<=up-wait.bestStart;
                const unsigned kind=matched ? G3GapGuestMutex+wait.kind-G3WaitMutex : G3GapGuestWaitUnknown;
                g3_audio_gap_record((G3GapEvent){up,ep,gapBatch,matched ? wait.bestStart : 0,
                    matched ? wait.bestWall : up-wait.opened,matched ? wait.bestCpu : entry_cpu-previous_cpu,
                    kind,params[0].handle&0xff});
                if(wait.incomplete || wait.busy)
                    g3_audio_gap_record((G3GapEvent){up,ep,gapBatch,0,0,0,
                        G3GapGuestWaitIncomplete,params[0].handle&0xff});
            }
            if(g3GapSample(up,&gapNextEntry,250000000u))
                g3_audio_gap_record((G3GapEvent){up,ep,gapBatch,gapReturnUptime,e-previous_end,
                    entry_cpu-previous_cpu,G3GapBatch,params[0].handle&0xff});
        }
    }
#endif
    /* One period per call for all ports (FMOD feeds main and BGM together): pacing every
       port would halve the rate and starve both. */
    for (uint32_t i=0;i<count;++i) { result=output_port(params[i].handle,params[i].data,i==0,e,1); if(result<0) break; }
    api_finished(e,result>0); return result;
}
static ABI int32_t audio_volume(int32_t handle, int32_t flags, const int32_t *volume) {
    int32_t error=0;
    pthread_mutex_lock(&table_lock);
    Port *p=port_of(handle,&error);
    pthread_mutex_unlock(&table_lock);
    if (!p) return error;
    if (!volume) return ERR_INVALID_POINTER;
    pthread_mutex_lock(&p->lock);
    for (int c=0;c<8;++c) if (flags & (1<<c)) {
        if (volume[c]<0 || volume[c]>VOLUME_0DB) { pthread_mutex_unlock(&p->lock); return ERR_INVALID_VOLUME; }
        p->volume[c]=volume[c];
    }
    pthread_mutex_unlock(&p->lock);
    return 0;
}
static ABI int32_t audio_state(int32_t handle, PortState *state) {
    int32_t error=0;
    pthread_mutex_lock(&table_lock);
    Port *p=port_of(handle,&error);
    pthread_mutex_unlock(&table_lock);
    if (!p) return error;
    if (!state) return ERR_INVALID_POINTER;
    memset(state,0,sizeof(*state));
    switch (p->type) {
    case 2: case 3: state->output=0x40; state->channel=1; break;          /* headphone */
    case 4: state->output=0x04; state->channel=1; state->volume=127; break; /* pad speaker */
    default: state->output=0x01; state->channel=(uint8_t)(p->channels>2 ? 2 : p->channels); break;
    }
    return 0;
}
static ABI int32_t audio_last_time(int32_t handle, uint64_t *time) {
    int32_t error=0;
    pthread_mutex_lock(&table_lock);
    Port *p=port_of(handle,&error);
    pthread_mutex_unlock(&table_lock);
    if (!p) return error;
    if (!time) return ERR_INVALID_POINTER;
    *time=p->last_output_us; return 0;
}

static const RuntimeExport exports[]={
    {"sceAudioOutInit",audio_init}, {"sceAudioOutOpen",audio_open}, {"sceAudioOutClose",audio_close},
    {"sceAudioOutOutput",audio_output}, {"sceAudioOutOutputs",audio_outputs},
    {"sceAudioOutSetVolume",audio_volume}, {"sceAudioOutGetPortState",audio_state},
    {"sceAudioOutGetLastOutputTime",audio_last_time},
};
uintptr_t runtime_audio_resolve(const char *name) { return RUNTIME_LOOKUP(exports,name); }
void runtime_audio_report(void) { printf("Runtime: audio ports opened=%zu, buffers output=%zu\n",ports_opened,buffers_out); }
