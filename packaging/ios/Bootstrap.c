// SPDX-License-Identifier: GPL-2.0-or-later
#include "EopReceipt.h"
#include <dispatch/dispatch.h>
#include <TargetConditionals.h>
#include <time.h>
#include "Bootstrap.h"
#include "Exposure.h"
#include "OutputPass.h"
#include "MobileLifecycle.h"
#include "MobileLog.h"
#include "RenderDiagnostic.h"
#if G3_AIR_WIDE_REGISTRATION
#if !TARGET_OS_OSX || defined(G3_IOS_FIRST_BATTLE)
#error Registration is exclusive to the Air host diagnostic
#endif
#ifndef G3_AIR_WIDE_HEIGHT
#define G3_AIR_WIDE_HEIGHT 720
#endif
#if !((G3_AIR_WIDE_HEIGHT==720 && (G3_AIR_WIDE_WIDTH==1440 || G3_AIR_WIDE_WIDTH==1560 || G3_AIR_WIDE_WIDTH==1680)) ||       (G3_AIR_WIDE_HEIGHT==960 && G3_AIR_WIDE_WIDTH==1280))
#error Registration must bind one separately verified AOT profile
#endif
#include "AirWideRegistration.h"
#include "AirNativeMetadataProfile.h"
#if G3_AIR_NATIVE_STOCK_FLOW
#if G3_AIR_NATIVE_METADATA || G3_AIR_WIDE_FIRST_RECT || !G3_AIR_GAIA_HEADLESS
#error stock world flow is isolated from packet observers and needs the real headless Gaia path
#endif
#include "AirNativeWorldProfile.h"
#endif
#if G3_AIR_NATIVE_METADATA || G3_AIR_NATIVE_STOCK_FLOW
extern uint64_t runtime_memory_metal_generation(void);
#endif
#if G3_AIR_WIDE_FIRST_RECT
#if G3_AIR_WIDE_WIDTH!=1560
#error First rectangle limited to the exact 1560 build
#endif
#include "AirWideRectangle.h"
#include "WideRecoveryDrain.h"
#if G3_AIR_WIDE_NEXT_BOUNDARY
#include "AirWideEopAudit.h"
static _Atomic uint64_t airWideDrainedEpoch;
#endif
static G3RecoveryDrain airWideDrain=G3_RECOVERY_DRAIN_INIT;
#endif
#endif

#include "NxTiming.h"
#if G3_MAC_PLAY_CLOCK
#include "MacPlayTiming.h"
#endif
#include "third_party/nxnative/dm/gfx/nvn/nvn_pace.h"
#include "cpu/trace.h"
#include <limits.h>
#include <setjmp.h>
#include <stdatomic.h>
#include <stdio.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>
#include "runtime.h"

static _Thread_local jmp_buf stop;
static _Thread_local G3BootReport *report;
static G3Display display;
#if G3_PLAY_ASPECT
#include "PlayCheats.h"
_Atomic unsigned g3PlayCheats;

G3PlayExtent g3PlayBoundExtent(void) {
    return (G3PlayExtent){display.width,display.height};
}
#endif
static atomic_int output_active;
static struct { void *address; G3BufferAttribute attr; unsigned group; } buffers[16];
static unsigned groups;
#if G3_AIR_NATIVE_METADATA
static pthread_mutex_t air1680LeaseLock=PTHREAD_MUTEX_INITIALIZER;
static uintptr_t air1680Slots[3];
static bool air1680Live;
#if G3_AIR_NATIVE_FIRST_DRAW
static uint64_t air1680ClaimedEpoch;
#if G3_AIR_NATIVE_AFTER_RECT
#include "AirWideEopAudit.h"
static uint64_t air1680CompletedEpoch;
static bool air1680BoundaryTaken;
#if G3_AIR_NATIVE_REGISTERED_FLIP
static atomic_bool airNativeFlipDone;
static bool airNativeFlipClaimed;
extern bool g3AirNativeStockRecipient(void);
void g3AirNativeWaitForFlip(void) {
    // Do not cancel the real guest waiter while the admitted flip is draining.
    // The later draw stays unexecuted, and an absent flip remains a typed stop.
    for (unsigned i=0;i<1250 && !gow3_ios_stopping();++i) {
        if (atomic_load_explicit(&airNativeFlipDone,memory_order_acquire)) return;
        usleep(1000);
    }
}
#endif
#if G3_AIR_NATIVE_STOCK_SIGNAL
static _Thread_local uint64_t air1680SignalEpoch;
static _Thread_local uintptr_t air1680SignalAddress;
#endif
extern G3AirLabelProof g3AirNativeLabelProof(uintptr_t,const uintptr_t[3],uint64_t,G3AirLabelOwner *);
extern void g3Air1680GraphicsWaitCounts(unsigned *,unsigned *);
#endif
#endif
#endif
static atomic_uint_fast64_t draw_count;
static dispatch_queue_t scanout;
static atomic_int interval;
static _Atomic(float) output_gamma=1.0f;

#if G3_MAC_PLAY_CLOCK
// Main writes the selected rate. The simulation, VideoOut and HUD read it
// independently without draining the guest's pending flips.
static atomic_uint sourceLimit;
static atomic_bool macUnlocked;
static _Atomic uint64_t lastPicture;
extern uint64_t runtime_tsc_frequency(void);

void gow3gpu_movie_picture(void) {
    atomic_store(&lastPicture,clock_gettime_nsec_np(CLOCK_UPTIME_RAW));
    atomic_store(&macUnlocked,false);
}

// Called once per simulation step by the qualified Play AOT unit.
float g3MacStep(float original,uint64_t ticks,int variable) {
    static _Thread_local G3MacClock clock;
    bool active=g3MacCanUnlock(atomic_load(&sourceLimit),atomic_load(&interval),variable,
                               clock_gettime_nsec_np(CLOCK_UPTIME_RAW),atomic_load(&lastPicture));
    atomic_store(&macUnlocked,active);
    return g3MacVariableStep(&clock,original,(int64_t)ticks/(double)runtime_tsc_frequency(),active);
}
#endif

unsigned gow3_ios_video_rate(void) {
    unsigned hold=atomic_load(&interval);
    return hold ? 60/hold : 60;
}

int gow3_ios_set_source_fps(unsigned rate) {
#if G3_MAC_PLAY_CLOCK
    if (rate && !g3PrePlayCap(rate)) return 0;
    // Auto keeps the stock mobile clock. Mac replay's 0 is unlocked.
    atomic_store(&sourceLimit,g3PlayClockLimit(rate,TARGET_OS_IOS));
    return 1;
#else
    (void)rate;
    return 0;
#endif
}

// Stock movies and fixed steps can still run below the selected cap.
unsigned gow3_ios_hud_target(void) {
#if G3_MAC_PLAY_CLOCK
    uint64_t ns=g3SourcePeriod(atomic_load(&sourceLimit),atomic_load(&interval),atomic_load(&macUnlocked));
    return ns ? (unsigned)((1000000000ull+ns/2)/ns) : 0;
#else
    return gow3_ios_video_rate();
#endif
}

float gow3_ios_gamma(void) { return atomic_load(&output_gamma); }

static ABI int32_t set_gamma(float *settings,float gamma) {
    if (!settings) return (int32_t)0x80290002;
    if (!(gamma>=0.1f && gamma<=2.0f)) return (int32_t)0x80290001;
    *settings=gamma;
    return 0;
}

static ABI int32_t adjust_color(int32_t handle,const float *settings) {
    if (handle!=1 || !atomic_load(&output_active)) return (int32_t)0x8029000b;
    if (!settings) return (int32_t)0x80290002;
    float gamma=*settings;
    if (!(gamma>=0.1f && gamma<=2.0f)) return (int32_t)0x80290001;
    atomic_store(&output_gamma,gamma);
    return 0;
}
static pthread_mutex_t flip_guard=PTHREAD_MUTEX_INITIALIZER;
static atomic_int worker_state, ended, preview_ready;
static char worker_stop[128];
static uint64_t worker_indexed_depth_receipt;

typedef struct {
    uint64_t count, usec, tsc;
    int64_t arg;
    uint64_t submitted, reserved;
    int32_t queued, pending, current, padding;
} FlipStatus;
_Static_assert(sizeof(FlipStatus)==64,"VideoOut flip layout");
static FlipStatus latest={.arg=-1,.current=-1};
extern uint64_t runtime_process_time_us(void);
extern uint64_t runtime_read_tsc(void);

/* A worker must unwind only to its own guest thread entry. Deliver the
 * first unsupported call to the main guest at its next import boundary. */
void gow3_ios_checkpoint(void) {
    static _Thread_local int leaving;
    if (!report && !leaving && atomic_load_explicit(&ended,memory_order_acquire)) {
        leaving=1;
        gow3_ios_end_worker();
    }
    if (atomic_load_explicit(&worker_state,memory_order_acquire)==2 && report) {
#if G3_AIR_WIDE_FIRST_RECT
        if(!strncmp(worker_stop,"Air wide ",9)) gow3_ios_stop(worker_stop);
#endif
        report->indexedDepthReceipt=worker_indexed_depth_receipt;
        gow3_ios_missing(worker_stop);
    }
    // Only the guest main thread owns this jump target. Wait for the first
    // textured VideoOut copy, not a UI draw or an initial clear.
    if (report && display.preview && atomic_load(&preview_ready)) {
        report->preview_complete=1;
        longjmp(stop,1);
    }
}


int gow3_ios_video_active(void) {
    return atomic_load(&output_active);
}

int gow3_ios_stopping(void) {
    return atomic_load_explicit(&worker_state,memory_order_acquire)!=0;
}

void gow3_ios_post_packet_stop(const char *reason,uint64_t job,const G3GnmStop *packet) {
    int state=0;
    if (atomic_compare_exchange_strong(&worker_state,&state,1)) {
        snprintf(worker_stop,sizeof(worker_stop),"%s",reason ? reason : "Unknown import");
        worker_indexed_depth_receipt=g3_render_depth_commit_stop(reason,job,packet);
        atomic_store_explicit(&worker_state,2,memory_order_release);
        gow3_ios_cancel_event_waits(gow3_ios_checkpoint);
#if TARGET_OS_IOS
        g3_mobile_log_guest_stop(reason);
#endif
    }
}

void gow3_ios_post_stop(const char *reason) { gow3_ios_post_packet_stop(reason,0,NULL); }

_Noreturn void gow3_ios_stop(const char *reason) {
    if (!report) {
        fprintf(stderr,"iOS guest worker stopped: %s\n",reason ? reason : "Unknown import");
        gow3_ios_post_stop(reason);
        gow3_ios_end_worker();
    }
#if TARGET_OS_IOS
    g3_mobile_log_guest_stop(reason);
    g3_mobile_log_flush();
#endif
    snprintf(report->error,sizeof(report->error),"%s",reason ? reason : "Unresolved import");
    longjmp(stop,1);
}

_Noreturn void gow3_ios_missing(const char *name) {
    if (!report || !report->entry) gow3_ios_stop(name);
#if TARGET_OS_IOS
    g3_mobile_log("guest-incomplete drawCount=%llu",(unsigned long long)atomic_load(&draw_count));
    g3_mobile_log_guest_stop(name);
    g3_mobile_log_flush();
#endif
    snprintf(report->missing,sizeof(report->missing),"%s",name);
    longjmp(stop,1);
}

/* Single main video output, with the same ABI and error values as
 * gpu/shadps4/core/libraries/videoout. */
#if G3_TRACK_GUEST_EOP
static bool eopVideoVerbose;
#endif
static ABI int32_t open_output(int32_t user,int32_t bus,int32_t index,const void *options) {
    (void)user; (void)options;
    if (bus || index) return (int32_t)0x80290001;
    if (!report || report->video_open) return (int32_t)0x80290009;
    int sized=display.resize(display.context,display.width,display.height);
    if (sized==G3_VIDEO_RING_TEXTURE_FAILED) gow3_ios_stop("Metal 4 VideoOut ring texture allocation failed");
    if (sized==G3_VIDEO_RING_ALLOCATOR_FAILED) gow3_ios_stop("Metal 4 VideoOut ring allocator allocation failed");
    if (sized<=0) gow3_ios_stop("Metal 4 VideoOut allocation failed");
    if (!scanout) {
#if G3_TRACK_GUEST_EOP
        const char *eopTrace=getenv("G3_EOP_TRACE");
        eopVideoVerbose=eopTrace && !strcmp(eopTrace,"1");
#endif
        dispatch_queue_attr_t attr=DISPATCH_QUEUE_SERIAL;
#if defined(__APPLE__) && (TARGET_OS_OSX || (TARGET_OS_IOS && defined(GOW3_IOS_PLAY)))
        // Match the PS4 Native presentation thread without promoting
        // shader warm-up or work outside the frame path.
        const char *qos=getenv("PS4_GNM_CP_QOS");
        if (!qos || *qos!='0') attr=dispatch_queue_attr_make_with_qos_class(attr,QOS_CLASS_USER_INTERACTIVE,0);
#endif
        scanout=dispatch_queue_create("org.gow3pc.ios.video",attr);
    }
    atomic_store(&interval,1);
    report->video_open=1;
    atomic_store(&output_active,1);
    puts("iOS VideoOut: opened Metal 4 main output");
#if TARGET_OS_IOS
    g3_mobile_log("guest-video-out-open");
#endif
    return 1;
}

static ABI int32_t set_rate(int32_t handle,int32_t rate) {
    if (handle!=1 || !report || !report->video_open) return (int32_t)0x8029000b;
    if (rate<0 || rate>2) return (int32_t)0x80290001;
    atomic_store(&interval,rate+1);
    report->flip_rate=rate;
    return 0;
}

static ABI int32_t close_output(int32_t handle) {
    if (handle!=1 || !report || !report->video_open) return (int32_t)0x8029000b;
    pthread_mutex_lock(&flip_guard);
    int busy=latest.pending;
    pthread_mutex_unlock(&flip_guard);
    if (busy) return (int32_t)0x80290009;
#if G3_AIR_NATIVE_METADATA
    pthread_mutex_lock(&air1680LeaseLock);
    air1680Live=false;
#if G3_AIR_NATIVE_FIRST_DRAW
    air1680ClaimedEpoch=0;
#if G3_AIR_NATIVE_AFTER_RECT
    air1680CompletedEpoch=0;
#endif
#endif
    pthread_mutex_unlock(&air1680LeaseLock);
#endif
    display.resize(display.context,0,0);
    memset(buffers,0,sizeof(buffers));
    report->buffers=0;
    groups=0;
    report->video_open=0;
    atomic_store(&output_active,0);
    report->flip_rate=0;
    return 0;
}

typedef struct {
    int32_t full_width, full_height, pane_width, pane_height;
    uint64_t refresh;
    float inches;
    uint16_t flags, reserved;
    uint32_t padding[3];
} Resolution;
_Static_assert(sizeof(Resolution)==48,"VideoOut resolution ABI");

static ABI int32_t resolution(int32_t handle,Resolution *out) {
    if (handle!=1 || !report || !report->video_open) return (int32_t)0x8029000b;
    if (!out) return (int32_t)0x80290002;
    *out=(Resolution){.full_width=display.width,.full_height=display.height,
                      .pane_width=display.width,.pane_height=display.height,.refresh=3};
    return 0;
}

extern uint32_t g3_init_hardware_200(uint32_t *commands, uint32_t capacity);
extern int32_t g3_set_cs(uint32_t *,uint32_t,const uint32_t *);
extern int32_t g3_dispatch(uint32_t *,uint32_t,uint32_t,uint32_t,uint32_t,uint32_t);
extern int32_t g3_set_ps(uint32_t *,uint32_t,const uint32_t *);
extern int32_t g3_set_vs(uint32_t *,uint32_t,const uint32_t *,uint32_t);
extern void g3_pad_restore(void);
extern int32_t g3_submit(uint32_t,const uint32_t **,const uint32_t *,const uint32_t **,const uint32_t *);

/* The retail profile doesn't expose GPU performance analysis. */
static ABI int32_t user_pa_enabled(void) { return 0; }

_Static_assert(sizeof(G3BufferAttribute)==40,"VideoOut buffer layout");

static ABI void set_attribute(G3BufferAttribute *a,uint32_t format,uint32_t tiling,uint32_t aspect,
                              uint32_t width,uint32_t height,uint32_t pitch) {
    if (!a) gow3_ios_stop("Missing VideoOut buffer attributes");
    *a=(G3BufferAttribute){.format=format,.tiling=tiling,.aspect=aspect,
                           .width=width,.height=height,.pitch=pitch};
}

static ABI int32_t register_buffers(int32_t handle,int32_t first,void *const *addresses,
                                    int32_t count,const G3BufferAttribute *a) {
    if (!addresses || !a) return (int32_t)0x80290002;
    if (handle!=1 || !report || !report->video_open) return (int32_t)0x8029000b;
    if (groups>=4) return (int32_t)0x8029000f;
    if (first<0 || count<=0 || count>16 || first>16-count || a->reserved || a->reserved64)
        return (int32_t)0x80290001;
    if (!a->width || !a->height || a->width>4096 || a->height>4096) return (int32_t)0x80290005;
    if (a->aspect) return (int32_t)0x80290008;
    if (a->width>a->pitch) return (int32_t)0x80290004;
#if G3_AIR_WIDE_REGISTRATION
    uint64_t span=g3AirWideBytes(a->width,a->height,a->pitch);
    if (!span || a->width!=G3_AIR_WIDE_WIDTH || a->height!=G3_AIR_WIDE_HEIGHT || first || count!=3 || groups ||
        a->format!=0x80000000 || a->tiling)
        gow3_ios_stop("Air wide registration rejected shape; no dispatch");
    uintptr_t va[3]={(uintptr_t)addresses[0],(uintptr_t)addresses[1],(uintptr_t)addresses[2]};
#if G3_AIR_NATIVE_METADATA
    if (span!=G3_AIR_NATIVE_SCOPE_BYTES)
        gow3_ios_stop("Native metadata registration no longer matches observed backing span");
#endif
#if G3_AIR_NATIVE_STOCK_FLOW
    const G3AirNativeWorldProfile native=g3AirNativeWorldProfile(a->width,a->height);
    const uint64_t vm=runtime_memory_metal_generation();
    if (!native.width || a->pitch!=native.guestPitch || span!=native.slotSpan || !vm || (vm&1))
        gow3_ios_stop("Native Gaia initial VideoOut descriptor rejected");
#endif
    if(!g3AirWideInspect(va,span))
        gow3_ios_stop("Air wide registration rejected ranges; no dispatch");
#if G3_AIR_NATIVE_STOCK_FLOW
    if (runtime_memory_metal_generation()!=vm)
        gow3_ios_stop("Native Gaia initial VideoOut changed VM");
    fprintf(stderr,"AIR_NATIVE_GAIA_REGISTER %ux%u pitch=%u span=%llu generation=%llu\n",
            a->width,a->height,a->pitch,(unsigned long long)span,(unsigned long long)vm);
#else
    fprintf(stderr,"air-wide-registration width=%u height=%u pitch=%u slots=3 span=%llu render=0\n",
            a->width,a->height,a->pitch,(unsigned long long)span);
#endif
#if !G3_AIR_WIDE_FIRST_RECT && !G3_AIR_NATIVE_METADATA && !G3_AIR_NATIVE_STOCK_FLOW
    gow3_ios_stop("Air wide registration accepted; no dispatch");
#endif
#endif

#if G3_PLAY_ASPECT
    if (a->width!=display.width || a->height!=display.height || a->pitch!=g3PlayPitch(display.width))
        return (int32_t)0x80290005;
#endif
    if (a->tiling>1) return (int32_t)0x80290007;
    for (int i=0;i<count;i++) {
        if (buffers[first+i].address) return (int32_t)0x80290010;
        if (!addresses[i]) return (int32_t)0x80290002;
    }
    if (!display.targets(display.context,first,count,a)) gow3_ios_stop("VideoOut format or memory unavailable");
    for (int i=0;i<count;i++) {
        buffers[first+i].address=addresses[i];
        buffers[first+i].attr=*a;
        buffers[first+i].group=groups;
    }
    printf("iOS VideoOut: %d render targets %ux%u, pitch %u, format %#x, tiling %u\n",
           count,a->width,a->height,a->pitch,a->format,a->tiling);
    report->buffers+=count;
#if G3_AIR_NATIVE_METADATA
    // Publish only after the genuine display provider accepted all targets.
    pthread_mutex_lock(&air1680LeaseLock);
    memcpy(air1680Slots,va,sizeof(va));
    air1680Live=true;
    pthread_mutex_unlock(&air1680LeaseLock);
#endif
    return (int32_t)groups++;
}

#if G3_AIR_NATIVE_METADATA
uint64_t g3AirNativeRegistrationEpoch(void) {
    pthread_mutex_lock(&air1680LeaseLock);
    const uint64_t epoch=runtime_memory_metal_generation();
    const bool checked=air1680Live && epoch && !(epoch&1) && g3AirWideInspect(air1680Slots,G3_AIR_NATIVE_SCOPE_BYTES) &&
        runtime_memory_metal_generation()==epoch;
    air1680Live=false;
#if G3_AIR_NATIVE_FIRST_DRAW
    air1680ClaimedEpoch=checked ? epoch : 0;
#endif
    pthread_mutex_unlock(&air1680LeaseLock);
    return checked ? epoch : 0;
}
#if G3_AIR_NATIVE_FIRST_DRAW
bool g3AirWide1680SlotZero(const G3Draw *d,uint64_t epoch) {
    pthread_mutex_lock(&air1680LeaseLock);
    const bool exact=epoch && air1680ClaimedEpoch==epoch && d && d->address==air1680Slots[0] &&
        runtime_memory_metal_generation()==epoch && g3AirWideInspect(air1680Slots,G3_AIR_NATIVE_SCOPE_BYTES) &&
        runtime_memory_metal_generation()==epoch;
    pthread_mutex_unlock(&air1680LeaseLock);
    return exact;
}
bool g3AirWide1680DrawOnce(const G3Draw *d,uint64_t epoch) {
    pthread_mutex_lock(&air1680LeaseLock);
    const bool exact=epoch && air1680ClaimedEpoch==epoch && d && d->address==air1680Slots[0] &&
        runtime_memory_metal_generation()==epoch && g3AirWideInspect(air1680Slots,G3_AIR_NATIVE_SCOPE_BYTES) &&
        runtime_memory_metal_generation()==epoch && display.drawGuest;
    air1680ClaimedEpoch=0;
    const bool done=exact && display.drawGuest(display.context,0,d) &&
        runtime_memory_metal_generation()==epoch;
    if (done) {
        atomic_fetch_add(&draw_count,1);
#if G3_AIR_NATIVE_AFTER_RECT
        air1680CompletedEpoch=epoch;
#endif
    }
    pthread_mutex_unlock(&air1680LeaseLock);
    return done;
}
#if G3_AIR_NATIVE_AFTER_RECT
static uint64_t air1680BoundaryLocked(void) {
    const uint64_t e=runtime_memory_metal_generation();
    const bool observed=!air1680BoundaryTaken && e && !(e&1) && air1680CompletedEpoch==e &&
       atomic_load(&draw_count)==1 && g3AirWideInspect(air1680Slots,G3_AIR_NATIVE_SCOPE_BYTES) &&
       runtime_memory_metal_generation()==e;
    air1680BoundaryTaken=true;
    return observed ? e : 0;
}
uint64_t g3Air1680BoundaryEop(G3AirEopAudit a,uintptr_t label,G3AirWaitProof successor) {
    pthread_mutex_lock(&air1680LeaseLock);
    const uint64_t epoch=air1680BoundaryLocked();
    G3AirLabelOwner owner={0};
    // Record actual shape, don't require or infer the 1560 event/index.
    const G3AirLabelProof proof=g3AirEopMayInspect4(a,epoch)
        ? g3AirNativeLabelProof(label,air1680Slots,epoch,&owner):G3AirLabelUnknown;
    unsigned subscriptions=0,waiting=0;
    g3Air1680GraphicsWaitCounts(&subscriptions,&waiting);
    const char *syncTag=G3_AIR_WIDE_HEIGHT==960 ? "AIR_NATIVE43_SYNC" : "AIR_1680_SYNC";
    fprintf(stderr,"%s kind=eop generation=%llu words=%u valid=%u event=%u index=%u "
        "source=%u interrupt=%u label_class=%u map_kind=%u protection=%u owner_type=%u owners=%u "
        "same_ib_next=%u graphics_subscriptions=%u graphics_waiting=%u consumed=0 ack=0\n",
        syncTag,(unsigned long long)epoch,a.packet_dwords,a.complete,a.event_type,a.event_index,a.source,a.interrupt,
        proof,owner.mapping,owner.protection,owner.owner_type,owner.owner_count,
        (unsigned)successor,subscriptions,waiting);
    pthread_mutex_unlock(&air1680LeaseLock);
#if G3_AIR_NATIVE_STOCK_SIGNAL
    // The normal ABI needs actual writeable backing, not a magic allocation
    // type. The isolated pilot additionally pins the observed stock shape,
    // exact non-overlapping direct owner and actual subscription.
    if (epoch && g3AirEopExactShape(a) && proof==G3AirLabelMappedUnproven &&
        owner.mapping==1 && owner.owner_count==1 && subscriptions) {
        air1680SignalEpoch=epoch;
        air1680SignalAddress=label;
        return epoch;
    }
#endif
    return 0;
}
#if G3_AIR_NATIVE_STOCK_SIGNAL
uint64_t g3Air1680StockSignalEpoch(void) { return air1680SignalEpoch; }
void g3Air1680DisarmStockSignal(void) { air1680SignalEpoch=0;air1680SignalAddress=0; }
#endif
static uint64_t air1680BoundaryFlip(int handle,int index,int mode) {
    pthread_mutex_lock(&air1680LeaseLock);
    const uint64_t epoch=air1680BoundaryLocked();
    const bool slot_present=index>=0 && index<3 && air1680Slots[index]!=0;
#if G3_AIR_NATIVE_REGISTERED_FLIP
    const uint64_t current=runtime_memory_metal_generation();
    const bool admit=!airNativeFlipClaimed && handle==1 && index==0 && mode==1 &&
        slot_present && gow3_ios_video_active() && g3AirNativeStockRecipient() &&
        current && !(current&1) && air1680CompletedEpoch==current &&
        g3AirWideInspect(air1680Slots,G3_AIR_NATIVE_SCOPE_BYTES) &&
        runtime_memory_metal_generation()==current;
    if (admit) airNativeFlipClaimed=true;
#endif
    const char *syncTag=G3_AIR_WIDE_HEIGHT==960 ? "AIR_NATIVE43_SYNC" : "AIR_1680_SYNC";
    fprintf(stderr,"%s kind=flip generation=%llu handle_valid=%u slot=%d "
        "mode=%d target_registered=%u ack=0\n",syncTag,(unsigned long long)epoch,handle==1,index,mode,slot_present);
    pthread_mutex_unlock(&air1680LeaseLock);
#if G3_AIR_NATIVE_REGISTERED_FLIP
    return admit ? current : 0;
#else
    return 0;
#endif
}
#endif
#endif
#endif

#if G3_AIR_WIDE_FIRST_RECT
extern uint64_t runtime_memory_metal_generation(void);
bool g3AirWideDrawOnce(const G3Draw *draw,uint64_t epoch) {
    if(!g3RecoveryBegin(&airWideDrain))return false;
    bool ok=false;
    uintptr_t slots[3]={(uintptr_t)buffers[0].address,(uintptr_t)buffers[1].address,(uintptr_t)buffers[2].address};
    if(groups==1 && draw->address==slots[0] && display.drawGuest && epoch && !(epoch&1) &&
        runtime_memory_metal_generation()==epoch && g3AirWideInspect(slots,5111808) &&
        runtime_memory_metal_generation()==epoch && display.drawGuest(display.context,0,draw) &&
        runtime_memory_metal_generation()==epoch) {
#if G3_AIR_WIDE_NEXT_BOUNDARY
        atomic_store_explicit(&airWideDrainedEpoch,epoch,memory_order_release);
#endif
        atomic_fetch_add(&draw_count,1);ok=true;
    }
    g3RecoveryFinish(&airWideDrain);
    return ok;
}
#endif
#if G3_AIR_WIDE_NEXT_BOUNDARY
/* Serialized observations, not a claim that producer and consumer are ordered
 * by the GPU. Saturates without changing guest release/flip semantics. */
static pthread_mutex_t airEopAuditGuard=PTHREAD_MUTEX_INITIALIZER;
static unsigned airEopAuditSequence;
void g3AirEopAuditPacket(G3AirEopAudit a,uint64_t epoch,uintptr_t label,G3AirWaitProof successor) {
    pthread_mutex_lock(&airEopAuditGuard);
    const bool drained=atomic_load(&draw_count)==1;
    const bool active=gow3_ios_video_active();
    const uint64_t writer=atomic_load_explicit(&airWideDrainedEpoch,memory_order_acquire);
    const uintptr_t slots[3]={(uintptr_t)buffers[0].address,(uintptr_t)buffers[1].address,(uintptr_t)buffers[2].address};
    const bool eligible=g3AirEopEligible(a,active,drained,writer,epoch);
    G3AirLabelOwner owner={0};
    const G3AirLabelProof proof=eligible ? g3AirEopLabelProof(label,slots,epoch,&owner):G3AirLabelUnknown;
    if(airEopAuditSequence<8)
        fprintf(stderr,"AIR_WIDE_SYNC seq=%u kind=eop generation=%llu drained=%u dwords=%u complete=%u "
            "event=%u event_index=%u source=%u interrupt=%u shape=%u addr_present=%u addr_aligned8=%u active=%u writer_match=%u label_proof=%u map_kind=%u protect=%u owner_type=%u owners=%u wait_successor=%u ack=0\n",
            ++airEopAuditSequence,(unsigned long long)epoch,(unsigned)(atomic_load(&draw_count)>0),
            a.packet_dwords,(unsigned)a.complete,a.event_type,a.event_index,a.source,a.interrupt,
            (unsigned)a.release_shape,(unsigned)a.address_present,(unsigned)a.address_aligned,
            (unsigned)active,(unsigned)eligible,(unsigned)proof,owner.mapping,owner.protection,owner.owner_type,owner.owner_count,(unsigned)successor);
    pthread_mutex_unlock(&airEopAuditGuard);
}
static void airEopAuditFlip(int handle,int slot,int mode) {
    pthread_mutex_lock(&airEopAuditGuard);
    const uint64_t e=runtime_memory_metal_generation();
    const uint64_t writer=atomic_load_explicit(&airWideDrainedEpoch,memory_order_acquire);
    const bool drained=atomic_load(&draw_count)==1;
    if(airEopAuditSequence<8)
        fprintf(stderr,"AIR_WIDE_SYNC seq=%u kind=flip generation=%llu drained=%u slot=%d mode=%d blank_abi=%u ack=0\n",
            ++airEopAuditSequence,(unsigned long long)e,(unsigned)drained,slot,mode,
            (unsigned)g3AirBlankExact(handle,slot,mode,gow3_ios_video_active(),drained,writer,e));
    pthread_mutex_unlock(&airEopAuditGuard);
}
#endif
unsigned gow3_ios_slot(uintptr_t address) {
    for (unsigned i=0;address && i<16;i++) if (buffers[i].address==(void *)address) return i;
    return 16;
}

int gow3_ios_query(uintptr_t address,int operation) {
    return display.query ? display.query(display.context,address,operation) : 0;
}

int gow3_ios_dma(G3Dma transfer) {
#if G3_AIR_WIDE_FIRST_RECT
    if(transfer.size)gow3_ios_post_stop("Air wide DMA rejected before completion");
#endif
    return display.dma && display.dma(display.context,transfer);
}

int gow3_ios_release(G3Release event) {
#if G3_AIR_NATIVE_STOCK_SIGNAL
    if (!air1680SignalEpoch || runtime_memory_metal_generation()!=air1680SignalEpoch ||
        event.address!=air1680SignalAddress || event.source!=1 || event.interrupt!=2) return 0;
#endif
    return display.release && display.release(display.context,event);
}

int gow3_ios_flush(int wait) {
    return !display.flush || display.flush(display.context,wait);
}

// Immutable for the lifetime of this display. Only non-indexed triangles
// that would otherwise enter one of the fixed fullscreen adapters need it.
int gow3_ios_checked_pair(uint64_t vs,uint64_t ps) {
    for (unsigned i=0;i<display.checkedPairCount;i++) {
        G3EmbeddedPair entry;
        memcpy(&entry,(const uint8_t *)display.checkedPairs+i*sizeof(entry),sizeof(entry));
        if (entry.vs==vs && entry.ps==ps) return 1;
    }
    return 0;
}

static int rejectDraw(const G3Draw *draw,G3IndexedStage stage,unsigned line) {
    g3_render_indexed_failure(draw,stage,G3IxBootstrap,line,NULL);
    return 0;
}

int gow3_ios_draw(const G3Draw *draw) {
    if (!gow3_ios_video_active()) return rejectDraw(draw,G3IxVideoInactive,__LINE__);
    if (!display.drawGuest) return rejectDraw(draw,G3IxDrawCallbackMissing,__LINE__);
    // Register-driven compute dispatches may have only buffer destinations.
    // They own no video slot. Compute.inc verifies each actual guest span.
    if (draw->cs && draw->compute_path==G3CSPrebaked) {
        if (!draw->shader || draw->context || !draw->compute_groups[0] || !draw->compute_groups[1] ||
            !draw->compute_groups[2]) return 0;
        return display.drawGuest(display.context,16,draw);
    }
    if (!draw->address) return rejectDraw(draw,G3IxTargetAddress,__LINE__);
    if (!draw->width || !draw->height || draw->width>4096 || draw->height>4096)
        return rejectDraw(draw,G3IxTargetDimensions,__LINE__);
    for (unsigned i=0;i<16;i++) {
        if (buffers[i].address!=(void *)draw->address) continue;
        if (draw->postPrefix && draw->postPrefix->format!=0x28e28) return rejectDraw(draw,G3IxVideoExtent,__LINE__);
        if (draw->width!=buffers[i].attr.width || draw->height!=buffers[i].attr.height)
            return rejectDraw(draw,G3IxVideoExtent,__LINE__);
        int ok=display.drawGuest(display.context,i,draw);
        if (ok) atomic_fetch_add(&draw_count,draw->postPrefix ? 2 : 1);
        return ok ? ok : rejectDraw(draw,G3IxDrawCallback,__LINE__);
    }
    if (draw->postPrefix) {
        const G3Draw *first=draw->postPrefix;
        if ((!g3ExposurePair(first,draw) && !g3FillPair(first,draw)) || gow3_ios_slot(first->address)!=16 ||
            !runtime_memory_is_mapped(first->address,4u*first->width*first->height))
            return rejectDraw(draw,G3IxTargetUnmapped,__LINE__);
    }
    if (!runtime_memory_is_mapped(draw->address,4u*draw->width*draw->height))
        return rejectDraw(draw,G3IxTargetUnmapped,__LINE__);
    int ok=display.drawGuest(display.context,16,draw);
    if (ok) atomic_fetch_add(&draw_count,draw->postPrefix ? 2 : 1);
    return ok ? ok : rejectDraw(draw,G3IxDrawCallback,__LINE__);
}

typedef struct { int index; int64_t arg; uint64_t first;
#if G3_MAC_PLAY_CLOCK
    bool unlocked;
#endif
#if G3_NX_AGGREGATES
    uint64_t acceptedNs,scene; unsigned hold;
#endif
#if G3_TRACK_GUEST_EOP
    uint64_t ingressPrefix; G3ObservedWriter observed;
#endif
#if G3_AIR_NATIVE_REGISTERED_FLIP
    uint64_t nativeEpoch;
#endif
} Flip;

#if G3_TRACK_GUEST_EOP
extern int g3BorrowEopForCopy(const G3Display *,int) __attribute__((weak_import));
#endif
static void scanout_frame(void *opaque) {
    Flip request=*(Flip *)opaque;
    free(opaque);
#if TARGET_OS_IOS
    g3_mobile_wait_active();
#endif
    // VideoOut queues a flip for the next refresh. Publishing the event inside
    // SubmitFlip can wake a guest waiter before the game records the request.
    static nvn_pacer beat; // Only the serial VideoOut queue advances it.
    // A new video port queues even its first flip for the next refresh.
    // Seed with submission time, so time already spent in the queue counts.
    if (request.first) nvn_pace_follow(&beat,request.first);
    unsigned hold=atomic_load(&interval);
    uint64_t refresh=hold*1000000000ull/60;
#if G3_MAC_PLAY_CLOCK
    // A zero period follows submission. Keep all GPU completion, slot
    // ownership and guest flip signalling on the existing serial queue.
    refresh=g3SourcePeriod(atomic_load(&sourceLimit),hold,request.unlocked);
#endif
    uint64_t ns=nvn_pace(&beat,clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW),refresh);
    // A ring slot can receive the GPU copy before the target refresh.
    // The consumer must not see that slot or a flip event until the beat.
    uint64_t deadline=ns && !display.preview && display.delayedCopyPublication ? beat.target : 0;
#if G3_TRACK_GUEST_EOP
    if (!display.preview && g3EopTraceEnabled && g3BorrowEopForCopy) {
        g3ScanoutWitness(request.observed);
        // -1 means the original sink. With snapshots, overlap only on a
        // successfully claimed immutable texture. Fallback keeps old pacing.
        if (!g3BorrowEopForCopy(&display,request.index)) deadline=0;
    }
#endif
    if (ns && !deadline) {
        struct timespec period={0,(long)ns};
        nanosleep(&period,NULL);
    }
    if (display.preview && atomic_load(&preview_ready)) return;
#if G3_TRACK_GUEST_EOP
    if (g3EopTraceEnabled && eopVideoVerbose) {
        G3ObservedWriter w=request.observed;
        uint64_t retired,open;
        g3ObservedWorkerState(&retired,&open);
#if defined(G3_HOST_EOP_PROBE)
#define G3_EOP_LOG(fmt,...) fprintf(stderr,fmt "\n",__VA_ARGS__)
#else
#define G3_EOP_LOG g3_mobile_log
#endif
        G3_EOP_LOG("VideoOut guest-eop job=%llu accepted=%llu slot=%d writerSlot=%u storage=%llu write=%llu directMatch=%d retired=%llu open=%llu",
            (unsigned long long)w.job,(unsigned long long)request.ingressPrefix,request.index,w.slot,
            (unsigned long long)w.storage,(unsigned long long)w.write,g3MatchObserved(w,request.index),
            (unsigned long long)retired,(unsigned long long)open);
#undef G3_EOP_LOG
    }
#endif
#if G3_AIR_NATIVE_REGISTERED_FLIP
    if (request.nativeEpoch!=runtime_memory_metal_generation() || !g3AirNativeStockRecipient()) {
        gow3_ios_post_stop("Air native registered flip stale before copy");
        return;
    }
#endif
    G3FlipResult frame=display.flip ? display.flip(display.context,request.index,deadline) : G3_FLIP_FAILED;
#if G3_AIR_NATIVE_REGISTERED_FLIP
    if (request.nativeEpoch!=runtime_memory_metal_generation())
        frame=G3_FLIP_FAILED; // Never publish a stale scanout.
#endif
#if G3_TRACK_GUEST_EOP
    if (g3EopTraceEnabled) g3ScanoutWitness((G3ObservedWriter){0});
#endif
    pthread_mutex_lock(&flip_guard);
#if G3_NX_AGGREGATES
    uint64_t completed=0;
#endif
    --latest.pending;
    if (frame!=G3_FLIP_FAILED) {
        ++latest.count;
#if defined(G3_HOST_EOP_PROBE)
        if (eopVideoVerbose && getenv("G3_FRAME_GRAPH"))
            fprintf(stderr,"[graph-flip] %llu %llu %d %llu\n",latest.count,
                    (unsigned long long)request.observed.job,request.index,(unsigned long long)request.observed.write);
#endif
#if G3_NX_AGGREGATES
        completed=latest.count;
#endif
        latest.arg=request.arg;
        latest.current=request.index;
        latest.tsc=runtime_read_tsc();
        latest.usec=runtime_process_time_us();
        if (latest.count<=3) printf("VideoOut flip %llu: slot %d arg=%lld\n",latest.count,request.index,request.arg);
        if (display.preview && frame==G3_FLIP_TEXTURE) atomic_store(&preview_ready,1);
        gow3_ios_flip_event(request.arg);
#if G3_AIR_NATIVE_REGISTERED_FLIP
        fprintf(stderr,"AIR_NATIVE_REGISTERED_FLIP generation=%llu slot=0 stock_completed=1\n",
                (unsigned long long)request.nativeEpoch);
        atomic_store_explicit(&airNativeFlipDone,true,memory_order_release);
#endif
    } else {
#if TARGET_OS_IOS
        g3_mobile_log("metal-scanout-failed");
#endif
        gow3_ios_post_stop("Metal 4 scanout copy failed");
    }
    pthread_mutex_unlock(&flip_guard);
#if G3_NX_AGGREGATES
    if (completed && !display.preview
#if TARGET_OS_IOS
        && g3_mobile_state().generation==request.scene
#endif
    ) g3NxFrame(request.acceptedNs,completed,request.scene,request.hold);
#endif
}

static ABI int32_t submit_flip(int32_t handle,int index,int mode,int64_t arg) {
#if G3_AIR_NATIVE_METADATA
#if G3_AIR_NATIVE_AFTER_RECT
#if G3_AIR_NATIVE_REGISTERED_FLIP
    const uint64_t nativeEpoch=air1680BoundaryFlip(handle,index,mode);
    if (!nativeEpoch)
#else
    (void)air1680BoundaryFlip(handle,index,mode);
#endif
#endif
    gow3_ios_stop(G3_AIR_NATIVE_TAG " flip boundary; no ACK or queue");
#endif
#if G3_AIR_WIDE_FIRST_RECT
#if G3_AIR_WIDE_NEXT_BOUNDARY
    airEopAuditFlip(handle,index,mode);
#endif
    gow3_ios_stop("Air wide flip rejected; no presentation");
#endif
    (void)mode;
#if G3_TRACK_GUEST_EOP
    G3ObservedWriter observed=g3EopTraceEnabled ? g3TakeWaitedEop() : (G3ObservedWriter){0};
#endif
    if (handle!=1 || !gow3_ios_video_active()) return (int32_t)0x8029000b;
    if (index < -1 || index>=16 || (index>=0 && !buffers[index].address)) return (int32_t)0x8029000a;
    pthread_mutex_lock(&flip_guard);
    Flip *request=latest.pending<16 ? malloc(sizeof(*request)) : NULL;
    if (!request) { pthread_mutex_unlock(&flip_guard); return (int32_t)0x80290012; }
    if (getenv("G3_GNM_TRACE")) fprintf(stderr,"GNM flip %llu index=%d arg=%lld\n",latest.count+1,index,arg);
    *request=(Flip){index,arg,(!latest.pending && !latest.count) ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0};
#if G3_MAC_PLAY_CLOCK
    request->unlocked=atomic_load(&macUnlocked) && atomic_load(&interval)==1;
#endif
#if G3_TRACK_GUEST_EOP
    request->observed=observed;
    request->ingressPrefix=g3EopTraceEnabled ? g3CurrentIngress() : 0;
#endif
#if G3_NX_AGGREGATES
    request->acceptedNs=g3NxNow();
#if TARGET_OS_IOS
    request->scene=g3_mobile_state().generation;
#endif
    request->hold=atomic_load(&interval);
#endif
    latest.submitted=runtime_read_tsc();
#if G3_AIR_NATIVE_REGISTERED_FLIP
    request->nativeEpoch=nativeEpoch;
#endif
    ++latest.pending;
    dispatch_async_f(scanout,request,scanout_frame);
    pthread_mutex_unlock(&flip_guard);
    return 0;
}

static ABI int32_t flip_status(int32_t handle,FlipStatus *out) {
    if (handle!=1 || !gow3_ios_video_active()) return (int32_t)0x8029000b;
    if (!out) return (int32_t)0x80290002;
    pthread_mutex_lock(&flip_guard);
    *out=latest;
    pthread_mutex_unlock(&flip_guard);
    return 0;
}

extern int32_t g3_submit_done(void);
extern int32_t g3_push(uint32_t *,uint32_t,const char *);
extern int32_t g3_marker(uint32_t *,uint32_t,const char *);
extern int32_t g3_push_color(uint32_t *,uint32_t,const char *,uint32_t);
extern int32_t g3_pop(uint32_t *,uint32_t);

uintptr_t gow3_ios_video_resolve(const char *name) {
    uintptr_t event=gow3_ios_event_resolve(name);
    if (event) return event;
    if (!strcmp(name,"6kPnj51T62Y#libSceVideoOut")) return (uintptr_t)resolution;
    if (!strcmp(name,"DYhhWbJSeRg#libSceVideoOut")) return (uintptr_t)set_gamma;
    if (!strcmp(name,"pv9CI5VC+R0#libSceVideoOut")) return (uintptr_t)adjust_color;
    static const RuntimeExport services[]={
        {"sceVideoOutColorSettingsSetGamma",set_gamma},{"sceVideoOutAdjustColor",adjust_color},
        {"sceGnmDrawInitDefaultHardwareState200",g3_init_hardware_200},
        {"sceGnmSetCsShader",g3_set_cs},{"sceGnmDispatchDirect",g3_dispatch},
        {"sceGnmSetPsShader",g3_set_ps},{"sceGnmSetVsShader",g3_set_vs},
        {"sceGnmIsUserPaEnabled",user_pa_enabled},
        {"sceGnmInsertPushMarker",g3_push},{"sceGnmInsertPushColorMarker",g3_push_color},
        {"sceGnmInsertPopMarker",g3_pop},{"sceGnmInsertSetMarker",g3_marker},
        {"sceGnmSubmitCommandBuffers",g3_submit},{"sceGnmSubmitDone",g3_submit_done},
        {"sceVideoOutSubmitFlip",submit_flip},{"sceVideoOutGetFlipStatus",flip_status},
        {"sceVideoOutSetBufferAttribute",set_attribute},{"sceVideoOutRegisterBuffers",register_buffers},
        {"sceVideoOutOpen",open_output}, {"sceVideoOutSetFlipRate",set_rate},
        {"sceVideoOutClose",close_output}
    };
    return RUNTIME_LOOKUP(services,name);
}

void gow3_ios_modules_ready(uint64_t modules, uint64_t entry, uint64_t base) {
    if (!bbcpu_recomp_at(base+entry)) gow3_ios_stop("Missing compiled entry point");
    report->modules=modules;
    report->entry=entry;
    report->functions=bbcpu_recomp_count;
}

#if G3_AIR_WIDE_REGISTRATION || G3_PLAY_ASPECT
#include <CommonCrypto/CommonDigest.h>
static int g3ProfileDigest(const char *dir,const char *name,const char *expected) {
    char path[PATH_MAX], hex[65];
    if(!dir || snprintf(path,sizeof(path),"%s/%s",dir,name)>=PATH_MAX) return 0;
    FILE *f=fopen(path,"rb");
    if(!f) return 0;
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    unsigned char buffer[16384], digest[CC_SHA256_DIGEST_LENGTH];
    size_t size, total=0;
    while((size=fread(buffer,1,sizeof(buffer),f))!=0) {
        total+=size;
        if(total>64u*1024*1024) { fclose(f); return 0; }
        CC_SHA256_Update(&ctx,buffer,(CC_LONG)size);
    }
    int ok=!ferror(f);
    fclose(f);
    CC_SHA256_Final(digest,&ctx);
    for(unsigned i=0;i<sizeof(digest);i++) snprintf(hex+2*i,3,"%02x",digest[i]);
    return ok && strcmp(hex,expected)==0;
}
#if G3_PLAY_ASPECT
static int g3PlayProfileValid(const char *dir) {
    // CUSA01740 or CUSA01623. The linked AOT serves only one of them; the
    // runtime function hashes reject the other.
    return ((g3ProfileDigest(dir,"boot-linked.bin","cfe06e28a5822282b2e4b69d1cffc76fde5232339b08fcfcf5965e313b88bbfa")
          && g3ProfileDigest(dir,"patches.bin","ed2ac3d9904f8d8b71ac63d568c0fb1775f77976cc80de773798a9dfd5fd1a16"))
         || (g3ProfileDigest(dir,"boot-linked.bin","b1ed3b9da32d6df60926820f270792d549efa46da14ae5cc7b684ac982c9e283")
          && g3ProfileDigest(dir,"patches.bin","d7e0cc7a06951116aee64f611348bd3d211c45095d6dd5ce9cee8694e9b505c7")))
        && g3ProfileDigest(dir,"content.bin","60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d");
}
#endif
#endif

int gow3_ios_boot(const char *bundle, const char *app0, const char *user, G3Display screen, G3BootReport *result) {
    static atomic_flag started=ATOMIC_FLAG_INIT;
    char boot[PATH_MAX], patches[PATH_MAX], content[PATH_MAX];
    if (!result || !bundle || !app0 || !user || !screen.resize || !screen.targets || !screen.width || !screen.height) return -1;
    memset(result,0,sizeof(*result));
#if G3_AIR_WIDE_REGISTRATION
#if G3_AIR_NATIVE_METADATA
#if G3_AIR_NATIVE_43_METADATA
    const char *metadata=getenv("G3_AIR_NATIVE_43_METADATA");
#else
    const char *metadata=getenv("G3_AIR_WIDE_1680_METADATA");
#endif
#if G3_AIR_NATIVE_FIRST_DRAW
#if G3_AIR_NATIVE_STOCK_SIGNAL
    if(!metadata || strcmp(metadata,"exclusive-first-proven-stock-eop-signal")) {
#elif G3_AIR_NATIVE_AFTER_RECT
    if(!metadata || strcmp(metadata,"exclusive-first-original-rect-readonly-after")) {
#else
    if(!metadata || strcmp(metadata,"exclusive-first-original-rect-no-ack")) {
#endif
#else
    if(!metadata || strcmp(metadata,"read-only-first-stock-packet")) {
#endif
        snprintf(result->error,sizeof(result->error),"Air 1680 metadata requires explicit isolated opt-in");
        return -1;
    }
#endif
#if G3_AIR_NATIVE_STOCK_FLOW
    const char *mode=getenv("G3_AIR_GAIA_HEADLESS");
    if (!mode || strcmp(mode,"exact-isolated-autosave-dialog-once") ||
        getenv("G3_MAC_WINDOW") || !getenv("G3_BENCH_NO_AUTO_CAPTURE") ||
        !g3AirNativeWorldProfile(screen.width,screen.height).width) return -1;
#endif
    if(screen.width!=G3_AIR_WIDE_WIDTH || screen.height!=G3_AIR_WIDE_HEIGHT || screen.preview ||
#if G3_AIR_NATIVE_STOCK_FLOW
       !screen.context || !screen.drawGuest || !screen.flip || !screen.release ||
       !screen.dma || !screen.flush || !screen.query || screen.delayedCopyPublication ||
#else
#if G3_AIR_WIDE_FIRST_RECT || G3_AIR_NATIVE_FIRST_DRAW
       !screen.drawGuest || !screen.context ||
#else
       screen.drawGuest ||
#endif
#if G3_AIR_NATIVE_REGISTERED_FLIP
       !screen.flip ||
#else
       screen.flip ||
#endif
       screen.dma || screen.flush || screen.query ||
#if G3_AIR_NATIVE_STOCK_SIGNAL
       !screen.release ||
#else
       screen.release ||
#endif
#endif
       !g3ProfileDigest(bundle,"boot-linked.bin",G3_AIR_WIDE_BOOT_PIN) ||
       !g3ProfileDigest(bundle,"patches.bin",G3_AIR_WIDE_PATCH_PIN) ||
       !g3ProfileDigest(bundle,"content.bin","60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d")) {
        snprintf(result->error,sizeof(result->error),"Air wide registration rejected unsealed input");
        return -1;
    }
#endif

#if G3_PLAY_ASPECT
    if (!g3PlayBaseHeight(screen.width,screen.height) || !g3PlayProfileValid(bundle)) {
        snprintf(result->error,sizeof(result->error),"Invalid Play viewport or loader image");
        return -1;
    }
#endif
    if (atomic_flag_test_and_set(&started)) {
        snprintf(result->error,sizeof(result->error),"Runtime already started");
        return -1;
    }
#if G3_MAC_PLAY_CLOCK
    if (!gow3_ios_set_source_fps(screen.sourceFPS)) {
        atomic_flag_clear(&started);
        snprintf(result->error,sizeof(result->error),"Invalid Play source FPS");
        return -1;
    }
#if TARGET_OS_OSX
    printf("Mac Play variable step: fps_limit=%u\n",screen.sourceFPS);
#endif
#endif
    g3_render_shader_reset();
    report=result;
    display=screen;
    if (setjmp(stop)) {
#if G3_AIR_WIDE_FIRST_RECT
        if(!g3RecoveryStop(&airWideDrain,8))fprintf(stderr,"air-wide ordered drain timed out\n");
#endif
        atomic_store(&ended,1);
        result->draws=atomic_load(&draw_count);
        pthread_mutex_lock(&flip_guard);
        result->flips=latest.count;
        pthread_mutex_unlock(&flip_guard);
        report=NULL;
        g3_pad_restore();
        return result->preview_complete ? 0 : result->missing[0] ? 1 : -1;
    }
    if (snprintf(boot,sizeof(boot),"%s/boot-linked.bin",bundle)>=PATH_MAX ||
        snprintf(patches,sizeof(patches),"%s/patches.bin",bundle)>=PATH_MAX ||
        snprintf(content,sizeof(content),"%s/content.bin",bundle)>=PATH_MAX)
        gow3_ios_stop("Guest data path too long");
    /* Mac local : G3_GAME_DIR lit le dossier du jeu directement, sans image de 48 Go. */
    const char *folder=getenv("G3_GAME_DIR");
    if (!folder && runtime_file_attach_romfs(app0)) gow3_ios_stop("Unable to mount romfs.img");
    runtime_file_configure(folder ?: app0,user);
#if TARGET_OS_IOS
    g3_mobile_log("guest-romfs-ready");
#endif
    int fd=(int)runtime_file_open("/app0/EXEC/WAD/PS4_LE/SHELL.WAD",0,0);
    unsigned char prefix[16];
    if (fd<0 || runtime_file_pread(fd,prefix,sizeof(prefix),0)!=sizeof(prefix))
        gow3_ios_stop("Unable to read SHELL.WAD through /app0");
    runtime_file_close(fd);
    runtime_savedata_configure(getenv("G3_TITLE_ID") ?: "CUSA01740");
    char *args[]={"gow3-ios",boot,"--cpu-only","--timeout","0",
                  "--content-profile",content,"--patches",patches,
                  "--user",(char *)user,NULL};
#if TARGET_OS_IOS
    g3_mobile_log("guest-shell-readable entering-arm64");
#endif
    int code=gow3_ios_probe((int)(sizeof(args)/sizeof(*args))-1,args);
    report=NULL;
    return code;
}

#ifdef GOW3_IOS_PLAY
// UIKit takes a copy of the request before returning to the guest.
extern void g3_show_dialog(const char *,const char *,const char *const *,unsigned,int);
static pthread_mutex_t dialog_lock=PTHREAD_MUTEX_INITIALIZER;
static atomic_int dialog_state=-2;
static char *dialog_text;

void g3_dialog_finish(int choice,const char *text) {
    pthread_mutex_lock(&dialog_lock);
    free(dialog_text);
    dialog_text=text ? strdup(text) : NULL;
    atomic_store(&dialog_state,choice);
    pthread_mutex_unlock(&dialog_lock);
}

int gow3gpu_text_input_begin(const char *initial,const char *prompt) {
    atomic_store(&dialog_state,-1);
    g3_show_dialog(prompt ?: "Text",initial ?: "",NULL,0,0);
    return 1;
}

int gow3gpu_text_input_poll(char *out,uint64_t size) {
    pthread_mutex_lock(&dialog_lock);
    int result=atomic_load(&dialog_state);
    if (!result && out && size) strlcpy(out,dialog_text ?: "",size);
    pthread_mutex_unlock(&dialog_lock);
    return result==-1 ? 0 : result<0 ? 2 : 1;
}

#if TARGET_OS_IOS
int g3_save_choice_begin(uint32_t type,int32_t user,const char dirs[][32],int count,int has_new) {
    atomic_store(&dialog_state,-1);
    g3_show_save_dialog(type,user,dirs,count,has_new);
    return 1;
}
#else
int gow3gpu_choice_begin(const char *title,const char *const *items,const char *const *images,int count,int focus) {
    (void)images;
    if (!items || count<=0) return 0;
    atomic_store(&dialog_state,-1);
    g3_show_dialog(title ?: "",NULL,items,count,focus);
    return 1;
}
#endif

int gow3gpu_choice_poll(void) { return atomic_load(&dialog_state); }
int gow3gpu_overlay_captures_input(void) { return atomic_load(&dialog_state)==-1; }
#else
/* These backends have no iOS implementation yet. Leave their imports
 * unresolved, so an attempted guest call hits the loader's diagnostic. */
uintptr_t runtime_videodec_resolve(const char *name) { (void)name; return 0; }
#endif
void bbcpu_jit_stats(uint64_t *blocks, uint64_t *fallbacks) { *blocks=*fallbacks=0; }
