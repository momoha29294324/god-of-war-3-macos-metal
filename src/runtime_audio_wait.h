// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#if defined(GOW3_IOS)
#include <TargetConditionals.h>
#endif
#if defined(GOW3_IOS) && TARGET_OS_IOS
#include <stdbool.h>
#include <time.h>

enum { G3WaitMutex=1, G3WaitCond, G3WaitSema, G3WaitSleep, G3WaitEqueue, G3WaitLimit=16 };
typedef struct {
    uint64_t generation, epoch, opened, begin, cpu, bestStart, bestWall, bestCpu;
    unsigned attempts, kind;
    bool busy, incomplete;
} G3AudioWaitWindow;
extern _Thread_local G3AudioWaitWindow g3_audio_wait;
bool g3_audio_gap_enabled(void);
static inline uint64_t g3WaitBegin(void) {
    G3AudioWaitWindow *w=&g3_audio_wait;
    if(!w->opened || w->busy || !g3_audio_gap_enabled()) return 0;
    if(w->attempts>=G3WaitLimit) { w->incomplete=true; return 0; }
    ++w->attempts;
    w->busy=true;
    w->begin=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    w->cpu=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
    return w->generation;
}
static inline void g3WaitEnd(uint64_t token,unsigned kind) {
    if(!token) return;
    G3AudioWaitWindow *w=&g3_audio_wait;
    if(w->generation!=token || !w->busy) return;
    w->busy=false;
    if(!g3_audio_gap_enabled()) { w->opened=0; return; }
    const uint64_t cpu=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);
    const uint64_t end=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    if(w->begin<w->opened || end<w->begin || cpu<w->cpu || cpu-w->cpu>end-w->begin) {
        w->incomplete=true;
        return;
    }
    // Prefer time spent off CPU, not a longer call dominated by host CPU.
    if((end-w->begin)-(cpu-w->cpu)>w->bestWall-w->bestCpu) {
        w->bestStart=w->begin; w->bestWall=end-w->begin; w->bestCpu=cpu-w->cpu; w->kind=kind;
    }
}
#else
enum { G3WaitMutex=1, G3WaitCond, G3WaitSema, G3WaitSleep, G3WaitEqueue };
static inline uint64_t g3WaitBegin(void) {return 0;}
static inline void g3WaitEnd(uint64_t token,unsigned kind) {(void)token;(void)kind;}
#endif
