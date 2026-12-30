// SPDX-License-Identifier: GPL-2.0-or-later
#include "NxTiming.h"
#include "MobileLog.h"
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <stdio.h>
#include <stdlib.h>
#include <pthread.h>
#include <string.h>

#if TARGET_OS_IOS || defined(G3_NX_TIMING_TEST)
#define LOG(...) g3_mobile_log("[dm] " __VA_ARGS__)
#define MLOG(...) g3_mobile_log("[dm] [nvn-mtl] " __VA_ARGS__)
#else
#define LOG(format,...) fprintf(stderr,"[dm] " format "\n", ##__VA_ARGS__)
#define MLOG(format,...) fprintf(stderr,"[dm] [nvn-mtl] " format "\n", ##__VA_ARGS__)
#endif
// nxnative timing_state.inc uses independent windows for several NVN
// quantities. Here only genuine GOW3 guest Flip intervals are equivalent.
#define TWIN 300
static double intervalsWindow[TWIN];
static unsigned intervalsCount;
static int dcmp(const void *a, const void *b) {
    double x=*(const double *)a, y=*(const double *)b;
    return (x>y)-(x<y);
}

_Atomic(uint64_t) g3NxTotals[NxCount];

// Use the nxnative 600-pulse sampler. GOW3 has a single Metal view path.
#include "third_party/nxnative/dm/gfx/nvn/present_gpu_note.inc"
// nxnative serializes writers with its present-queue mutex. G3 uses a
// dedicated feedback-only lock; guest and UI threads never take it.
void g3NxPresentGPU(double seconds) {
    static pthread_mutex_t mutex=PTHREAD_MUTEX_INITIALIZER;
    pthread_mutex_lock(&mutex); present_gpu_note(seconds,0); pthread_mutex_unlock(&mutex);
}
static pthread_mutex_t waitGuard=PTHREAD_MUTEX_INITIALIZER;
static uint64_t waitCount,waitElapsed;
void g3NxResultWait(uint64_t elapsed) {
    pthread_mutex_lock(&waitGuard);
    ++waitCount; waitElapsed+=elapsed;
    pthread_mutex_unlock(&waitGuard);
}
static uint64_t prevPSO[NxCount];
// Source: nvn_mtl.m::mtl_pso_line. Report the corresponding clauses only.
// The GNM renderer has neither NVN specializations nor predictive stand-ins.
static void mtl_pso_line(char *o,size_t n) {
    uint64_t d[NxCount];
    for (int i=0;i<NxCount;i++) {
        uint64_t v=atomic_load_explicit(&g3NxTotals[i],memory_order_relaxed);
        d[i]=v-prevPSO[i]; prevPSO[i]=v;
    }
    snprintf(o,n,"on the submit thread pipelines %.1f ms; all threads: nonempty archive lookups found %llu / %.1f ms, found none %llu / %.1f ms",
             d[NxSubmitPsoNs]/1e6,d[NxHit],d[NxHitNs]/1e6,d[NxMiss],d[NxMissNs]/1e6);
    if (d[NxComputeHit] || d[NxComputeBuilt]) {
        size_t end=strlen(o);
        snprintf(o+end,n-end,"; compute pipelines from this device's archive %llu, built %llu (%.1f ms looking up, %.1f ms building)",
                 d[NxComputeHit],d[NxComputeBuilt],d[NxComputeLookNs]/1e6,d[NxComputeBuildNs]/1e6);
    }
}
static double target;
static double mtl_fps_target(void) { return target; }
static void tsummary(uint64_t frame) {
    // Same nxnative window and target/p99 method, but GOW3 timestamps guest
    // Flip requests, not rendered source frames or confirmed display callbacks.
    unsigned n=intervalsCount<TWIN ? intervalsCount : TWIN;
    if (n) {
        double intervals[TWIN];
        memcpy(intervals,intervalsWindow,n*sizeof *intervals);
        qsort(intervals,n,sizeof *intervals,dcmp);
        const double budget=1000.0/mtl_fps_target();
        unsigned over=0;
        for (unsigned i=0;i<n;i++) over+=intervals[i]>budget;
        LOG("[gnm] guest Flip interval through flip %llu: p50 %.2f / p95 %.2f / p99 %.2f / max %.2f ms; >%.1f ms %u/%u",
           (unsigned long long)frame,intervals[n/2],intervals[(n*95)/100],intervals[(n*99)/100],intervals[n-1],budget,over,n);
    }
    char pipeline[1024]; mtl_pso_line(pipeline,sizeof pipeline);
    LOG("[gnm] pipelines through flip %llu: %s",(unsigned long long)frame,pipeline);
    pthread_mutex_lock(&waitGuard);
    uint64_t waited=waitCount, ns=waitElapsed;
    waitCount=waitElapsed=0;
    pthread_mutex_unlock(&waitGuard);
    if (waited) LOG("[gnm] completed CPU result-fence waits up to flip %llu: %llu waits / %.1f ms",
               (unsigned long long)frame,(unsigned long long)waited,ns/1e6);
}

#if TARGET_OS_IOS || defined(G3_NX_TIMING_TEST)
extern int dm_thermal_now(void);
#endif
#define now_ns g3NxNow
static void power_line(uint64_t frame,uint64_t generation) {
    static uint64_t pt,pe,pcpu,pp,piw,ppw,pg,pf,previousGen;
    static mach_timebase_info_data_t tb;
    if (!tb.denom) mach_timebase_info(&tb);
#include "third_party/nxnative/dm/gfx/nvn/power_snapshot.inc"
    if (pt && t>pt && frame>pf && generation==previousGen) {
        double s=(t-pt)/1e9, nf=(double)(frame-pf);
        // No Switch-priority guest yield accounting exists on this renderer.
        if (cpu>=pcpu && p>=pp && iw>=piw && idw>=ppw)
            LOG("[gnm] task activity through flip %llu: %.1f flips/s; CPU %.0f%% (one core=100%%); wakeups %.0f/s (platform idle %.0f/s)",
                (unsigned long long)frame,nf/s,(cpu-pcpu)/1e7/s,(iw-piw)/s,(idw-ppw)/s);
        // A missing/inert host counter is not a measurement of zero GPU work.
        if (g>pg) LOG("[gnm] task GPU activity through flip %llu: %.1f ms/s",
                      (unsigned long long)frame,(g-pg)/1e6/s);
        if (e>pe) LOG("[gnm] task energy through flip %llu: %.2f W, %.1f mJ/flip",
                      (unsigned long long)frame,(e-pe)/1e9/s,(e-pe)/1e6/nf);
#if TARGET_OS_IOS || defined(G3_NX_TIMING_TEST)
        LOG("[nvn] thermal state at flip %llu: %d", (unsigned long long)frame,dm_thermal_now());
#endif
    }
    pt=t; pe=e; pcpu=cpu; pp=p; piw=iw; ppw=idw; pg=g; pf=frame; previousGen=generation;
}
#if TARGET_OS_IOS || defined(G3_NX_TIMING_TEST)
static atomic_bool hitchEnabled;
static atomic_uint hitchUsed[2], longHitchUsed[2], gapUsed;
void g3HitchEnable(bool enabled) { atomic_store_explicit(&hitchEnabled,enabled,memory_order_relaxed); }
uint64_t g3HitchStart(void) {
    return atomic_load_explicit(&hitchEnabled,memory_order_relaxed) ? g3NxNow() : 0;
}
static unsigned hitchAdmit(atomic_uint *used,unsigned limit) {
    unsigned n=atomic_load_explicit(used,memory_order_relaxed);
    while (n<=limit) {
        if (atomic_compare_exchange_weak_explicit(used,&n,n+1,memory_order_relaxed,memory_order_relaxed))
            return n==limit ? 2 : 1;
    }
    return 0;
}
void g3HitchStage(uint64_t start,const char *stage,bool warm,bool ok) {
    if (!start) return;
    uint64_t end=g3NxNow();
    if (end<start || end-start<2000000) return;
    const char *owner=warm ? "warm" : "demand";
    unsigned a=hitchAdmit(&hitchUsed[warm],warm ? 20 : 40);
    if (a==2) g3_mobile_log("pso-hitch-limit owner=%s",owner);
    // Short startup lookups can exhaust the normal trace before gameplay.
    // Keep a bounded reserve for later stages costing a whole 30 FPS frame.
    if (a!=1 && end-start>=33333334) {
        a=hitchAdmit(&longHitchUsed[warm],warm ? 6 : 12);
        if (a==2) g3_mobile_log("pso-hitch-limit owner=%s reserve=long",owner);
    }
    if (a==1) g3_mobile_log("pso-hitch kind=%s owner=%s ok=%d start_ns=%llu end_ns=%llu key=none",
               stage,owner,ok,(unsigned long long)start,(unsigned long long)end);
}
#endif
// Only the existing serial VideoOut queue calls this after releasing its
// flip lock. The timestamps were taken at guest SubmitFlip, before enqueue;
// replay speed, MTKView redraws and callbacks cannot create extra samples.
void g3NxFrame(uint64_t acceptedNs,uint64_t frame,uint64_t generation,unsigned hold) {
    static uint64_t prev_in,prev_frame,session,epoch;
    if (!frame || !hold) return;
    if (generation!=session || frame<=prev_frame) {
        intervalsCount=0;
        prev_in=0; session=generation; ++epoch;
    }
    target=60.0/hold;
    if (prev_in && acceptedNs>=prev_in) {
        intervalsWindow[intervalsCount++%TWIN]=(acceptedNs-prev_in)/1e6;
#if TARGET_OS_IOS || defined(G3_NX_TIMING_TEST)
        if (acceptedNs-prev_in>=100000000 && atomic_load_explicit(&hitchEnabled,memory_order_relaxed)) {
            unsigned a=hitchAdmit(&gapUsed,12);
            if (a==2) g3_mobile_log("guest-flip-gap-limit");
            if (a==1) g3_mobile_log("guest-flip-gap scene=%llu prev=%llu next=%llu start_ns=%llu end_ns=%llu",
                (unsigned long long)generation,(unsigned long long)prev_frame,(unsigned long long)frame,
                (unsigned long long)prev_in,(unsigned long long)acceptedNs);
        }
#endif
    }
    prev_in=acceptedNs; prev_frame=frame;
    if (frame % TWIN == 0) { tsummary(frame); power_line(frame,epoch); }
}
