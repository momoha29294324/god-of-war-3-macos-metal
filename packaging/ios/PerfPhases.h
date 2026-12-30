// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <TargetConditionals.h>
#include <stdbool.h>
#include <stdint.h>
#if (TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)) || defined(G3_PHASE_TEST)
#include <stdatomic.h>
#include <time.h>
#include <string.h>

typedef enum {
    GPJobs,GPDcbBytes,GPJobCpu,GPJobWall,GPDraws,
    GPLayout,GPLayoutRead,GPLayoutBytes,GPBind,
    GPUniformProbe,GPUniformProbeBytes,GPUniformHit,GPUniformMiss,GPUniformCopy,GPUniformCopyBytes,
    GPMatHit,GPMatMiss,GPMatInvalid,GPMatNoObjectSeen,GPMatTrackFailed,GPMatUpload,GPMatUploadBytes,GPMatRepeat,GPMatRepeatBytes,
    GPArenaAlloc,GPArenaAsked,GPArenaAligned,GPArenaPages,GPArenaPageBytes,GPSnapshotRead,GPSnapshotBytes,GPZeroBytes,
    GPPsoLocalHit,GPPsoSharedHit,GPPsoArchiveHit,GPPsoMiss,GPPsoCreated,GPPsoWait,
    GPCounterCount
} G3PhaseMetric;

typedef enum { GTLayout,GTLayoutRead,GTBind,GTUniformCompare,GTUniformCopy,GTDetile,GTUpload,
               GTArenaAlloc,GTPsoCompile,GTPsoWait,GPTimerCount } G3PhaseTimer;

enum { G3PhaseStride=16, G3PhaseTimersPerKind=24, G3PhaseHistorySlots=512 };
typedef struct {
    uint64_t metrics[GPCounterCount], cpu[GPTimerCount];
    unsigned seen[GPTimerCount], timed[GPTimerCount];
    bool active,sampled;
} G3PhaseJob;

typedef struct { uint32_t words[8]; uint64_t generation; bool set,tracked; } G3PhaseMaterial;

static inline unsigned g3PhaseMaterialIndex(const uint32_t *key,uint64_t generation) {
    uint32_t hash=2166136261u;
    for (unsigned i=0;i<8;++i) hash=(hash^key[i])*16777619u;
    hash=(hash^(uint32_t)generation)*16777619u;
    return hash&(G3PhaseHistorySlots-1);
}
static inline bool g3PhaseMaterialExact(const G3PhaseMaterial *entry,const uint32_t *key,uint64_t generation) {
    return generation && !(generation&1) && entry->set && entry->generation==generation &&
        memcmp(entry->words,key,sizeof(entry->words))==0;
}
static inline unsigned g3PhaseFreshWindow(unsigned total) { return total && total%60==0 ? total : 0; }
static inline bool g3PhaseSampleSlot(G3PhaseJob *p,G3PhaseTimer kind) {
    if (!p->sampled || p->timed[kind]>=G3PhaseTimersPerKind) return false;
    if (p->seen[kind]++%G3PhaseStride) return false;
    p->timed[kind]++;
    return true;
}

extern _Atomic bool g3PhaseEnabled;
extern _Thread_local G3PhaseJob g3PhaseJob;
void g3PhaseStartJob(void);
void g3PhaseFinishJob(uint64_t bytes);
void g3PhaseRendered(void);
void g3PhaseEvicted(void);
void g3PhaseMaterialMiss(const uint32_t *key,uint64_t generation,bool hasObject,bool valid);
void g3PhaseMaterialUpload(const uint32_t *key,uint64_t generation,uint64_t bytes,bool tracked);

static inline bool g3PhaseActive(void) {
    return atomic_load_explicit(&g3PhaseEnabled,memory_order_relaxed) && g3PhaseJob.active;
}
static inline void g3PhaseCount(G3PhaseMetric metric,uint64_t by) {
    if (g3PhaseActive()) g3PhaseJob.metrics[metric]+=by;
}
typedef struct { G3PhaseTimer kind; uint64_t start; } G3PhaseScope;
static inline G3PhaseScope g3PhaseBegin(G3PhaseTimer kind) {
    return (G3PhaseScope){kind,g3PhaseActive() && g3PhaseSampleSlot(&g3PhaseJob,kind) ?
        clock_gettime_nsec_np(kind==GTPsoWait ? CLOCK_MONOTONIC_RAW : CLOCK_THREAD_CPUTIME_ID) : 0};
}
static inline void g3PhaseEnd(G3PhaseScope *scope) {
    if (scope->start) g3PhaseJob.cpu[scope->kind]+=clock_gettime_nsec_np(scope->kind==GTPsoWait ? CLOCK_MONOTONIC_RAW : CLOCK_THREAD_CPUTIME_ID)-scope->start;
}
#define G3_PHASE_SCOPE(id,kind) __attribute__((cleanup(g3PhaseEnd))) G3PhaseScope id=g3PhaseBegin(kind)
#define G3_PHASE_COUNT(metric,by) g3PhaseCount(metric,by)
#else
#define G3_PHASE_SCOPE(id,kind) ((void)0)
#define G3_PHASE_COUNT(metric,by) ((void)0)
#endif
