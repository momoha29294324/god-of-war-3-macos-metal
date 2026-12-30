// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

// One game queue, one 60-output reporting window. Feedback can arrive out
// of order and commit times can overlap. Keep the disjoint intervals, not
// an inferred idle time from subtracting summed durations from wall time.
enum { G3ReplaySpanLimit=1024 };
// Seconds on the Metal feedback clock. A terminal WAIT_REG_MEM can
// outlive the last GPU submission of its job.
typedef struct {
    double enter,drained,posted,started;
    double flipStart,flipEnd;
    double priorFlipStart,priorFlipEnd;
} G3ProducerTimes;
#if G3_PLAY_ASPECT
// The serial executor can migrate between threads. Set only inside process()
// and snapshot at seal time, before passing work to the recording thread.
extern _Thread_local G3ProducerTimes g3ProducerTimes;
#endif
typedef struct {
    double ready,encoded,submit;
    G3ProducerTimes job;
} G3ReplayStages;
// The left edge owns the physical commit's host timestamps. The right
// edge identifies the last seal before a gap. These may be different
// commits when GPU work overlaps or feedback arrives out of order.
typedef struct {
    double start,end;
    bool query,present;
    G3ReplayStages stages;
} G3ReplaySpan;
typedef struct {
    uint64_t totalNS;
    double covered,gaps,longestGap,afterQuery,afterPresent;
    double producer,recorder,preCommit,queued,unknown;
    double beforeJob,boundary,snapshot,dispatch,worker,flipWait,noJob;
    double pacedProducer,postPresentProducer,priorFlip;
    unsigned samples,invalid,overflow;
} G3ReplayStats;
typedef struct {
    G3ReplayStats stats;
    unsigned count;
    G3ReplaySpan spans[G3ReplaySpanLimit];
    // At most one delayed publication per output. Keep two windows as
    // GPU feedback for a previous output can arrive after the report.
    unsigned sleeps;
    struct { double start,end; } sleep[120];
} G3ReplayTiming;

static inline void g3ReplaySleep(G3ReplayTiming *t,double start,double end) {
    if (!(start>0 && end>start && isfinite(end))) return;
    if (t->sleeps && start<t->sleep[t->sleeps-1].end) return;
    if (t->sleeps==sizeof(t->sleep)/sizeof(*t->sleep)) {
        --t->sleeps;
        memmove(t->sleep,t->sleep+1,t->sleeps*sizeof(*t->sleep));
    }
    t->sleep[t->sleeps].start=start;
    t->sleep[t->sleeps++].end=end;
}

static inline void g3ProducerGap(G3ReplayStats *r,double prev,G3ReplayStages s) {
    const G3ProducerTimes j=s.job;
    if (!(j.enter>0 && j.enter<=j.drained && j.drained<=j.posted &&
          j.posted<=j.started && j.started<=s.ready)) {
        r->noJob+=s.ready-prev;
        return;
    }
    // A prior job can still be running when the guest enters submit.
    // Only count the parts of these intervals exposed on the game queue.
    r->beforeJob+=fmax(prev,j.enter)-prev;
    r->boundary+=fmax(prev,j.drained)-fmax(prev,j.enter);
    r->snapshot+=fmax(prev,j.posted)-fmax(prev,j.drained);
    r->dispatch+=fmax(prev,j.started)-fmax(prev,j.posted);
    if (j.priorFlipStart>0 && j.priorFlipEnd>=j.priorFlipStart && j.priorFlipEnd<=j.started)
        r->priorFlip+=fmax(prev,j.priorFlipEnd)-fmax(prev,j.priorFlipStart);
    double flip=0;
    if (j.flipStart>=j.started && j.flipStart<=j.flipEnd && j.flipEnd<=s.ready)
        flip=fmax(prev,j.flipEnd)-fmax(prev,j.flipStart);
    r->flipWait+=flip;
    r->worker+=s.ready-fmax(prev,j.started)-flip;
}

// Usually appends or extends the last interval. If the bounded list fills,
// retain the full duration sum and mark coverage unavailable for this window.
static inline void g3ReplayCommit(G3ReplayTiming *t,double start,double end,bool query,
                                  bool present,G3ReplayStages stages) {
    if (!(start>0 && end>=start && isfinite(end))) { ++t->stats.invalid; return; }
    t->stats.totalNS+=(uint64_t)((end-start)*1e9);
    ++t->stats.samples;
    if (t->stats.overflow || start==end) return;
    unsigned last=t->count;
    while (last && t->spans[last-1].start>end) --last;
    unsigned first=last;
    while (first && t->spans[first-1].end>=start) --first;
    if (first<last) {
        G3ReplaySpan left=t->spans[first];
        if (start>left.start) { start=left.start; stages=left.stages; }
        else if (start==left.start) stages=(G3ReplayStages){0};
        // Attribute a following gap to the right edge of the union, not
        // to whichever command buffer happened to call back last.
        G3ReplaySpan right=t->spans[last-1];
        if (end<right.end) { end=right.end; query=right.query; present=right.present; }
        else if (end==right.end) { query=query && right.query; present=present && right.present; }
    } else if (t->count==G3ReplaySpanLimit) {
        t->stats.overflow=1;
        return;
    }
    if (last<t->count && last!=first+1)
        memmove(t->spans+first+1,t->spans+last,(t->count-last)*sizeof(*t->spans));
    t->spans[first]=(G3ReplaySpan){start,end,query,present,stages};
    t->count=first+1+(t->count-last);
}

static inline void g3ReplayInterval(G3ReplayTiming *t,double start,double end,bool query) {
    g3ReplayCommit(t,start,end,query,false,(G3ReplayStages){0});
}

static inline G3ReplayStats g3TakeReplayTiming(G3ReplayTiming *t) {
    G3ReplayStats result=t->stats;
    unsigned sleep=0;
    if (!t->count || result.invalid || result.overflow) {
        result.covered=result.gaps=result.longestGap=result.afterQuery=-1;
    } else for (unsigned i=0;i<t->count;++i) {
        result.covered+=t->spans[i].end-t->spans[i].start;
        if (i) {
            double gap=t->spans[i].start-t->spans[i-1].end;
            result.gaps+=gap;
            if (t->spans[i-1].query) result.afterQuery+=gap;
            if (t->spans[i-1].present) result.afterPresent+=gap;
            // Clip each host phase to the uncovered part of this queue.
            // Queued includes time inside the Metal commit call.
            double prev=t->spans[i-1].end;
            G3ReplayStages s=t->spans[i].stages;
            if (s.ready>0 && s.ready<=s.encoded && s.encoded<=s.submit && s.submit<=t->spans[i].start) {
                result.producer+=fmax(prev,s.ready)-prev;
                if (s.ready>prev) {
                    g3ProducerGap(&result,prev,s);
                    if (t->spans[i-1].present) result.postPresentProducer+=s.ready-prev;
                    // Pacing is concurrent with the CPU stages above.
                    while (sleep<t->sleeps && t->sleep[sleep].end<=prev) ++sleep;
                    for (unsigned k=sleep;k<t->sleeps && t->sleep[k].start<s.ready;++k)
                        result.pacedProducer+=fmin(s.ready,t->sleep[k].end)-fmax(prev,t->sleep[k].start);
                }
                result.recorder+=fmax(prev,s.encoded)-fmax(prev,s.ready);
                result.preCommit+=fmax(prev,s.submit)-fmax(prev,s.encoded);
                result.queued+=t->spans[i].start-fmax(prev,s.submit);
            } else result.unknown+=gap;
            if (gap>result.longestGap) result.longestGap=gap;
        }
    }
    t->count=0;
    t->stats=(G3ReplayStats){0};
    return result;
}
