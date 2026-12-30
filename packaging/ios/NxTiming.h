// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <TargetConditionals.h>
#if TARGET_OS_IOS || defined(G3_NATIVE_NX_TIMING) || defined(G3_NX_TIMING_TEST)
#define G3_NX_AGGREGATES 1
#include <stdint.h>
#include <time.h>
#include <stdatomic.h>
static inline uint64_t g3NxNow(void) { return clock_gettime_nsec_np(CLOCK_UPTIME_RAW); }
// Same quantities as nxnative's synchronous submit pipeline time, binary
// render lookup hits/misses (only nonempty archives), and compute build costs.
typedef enum { NxSubmitPsoNs,NxHit,NxHitNs,NxMiss,NxMissNs,
               NxComputeHit,NxComputeBuilt,NxComputeLookNs,NxComputeBuildNs,NxCount } G3NxMetric;
extern _Atomic(uint64_t) g3NxTotals[NxCount];
static inline void g3NxAdd(G3NxMetric metric,uint64_t by) {
    atomic_fetch_add_explicit(&g3NxTotals[metric],by,memory_order_relaxed);
}
void g3NxPresentGPU(double seconds);
void g3NxResultWait(uint64_t elapsed);
void g3NxFrame(uint64_t acceptedNs,uint64_t frame,uint64_t generation,unsigned hold);
#endif

#if TARGET_OS_IOS || defined(G3_NX_TIMING_TEST)
void g3HitchEnable(bool enabled);
uint64_t g3HitchStart(void);
void g3HitchStage(uint64_t start,const char *stage,bool warm,bool ok);
#endif
