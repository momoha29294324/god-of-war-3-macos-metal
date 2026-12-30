// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

// Observational only. Screen's dedicated diagnostic lock covers each call.
// A picture is one completed ring copy; a source is one original rendered
// guest-slot generation. Neither implies pixel differences.
enum { G3PaceSources=512, G3PaceInstants=128, G3PaceWindow=300, G3PaceDeltaMax=768 };
typedef struct { uint64_t picture, source; } G3PacePicture;
typedef struct {
    uint64_t copies, attributedCopies, generated, cap, offered, unavailable, submits, callbacks;
    uint64_t confirmed, interpolated, zeroTime, duplicateTime, newPicture, repeatPicture, unknownPicture;
    uint64_t newSource, repeatSource, unknownSource;
    double first, last, previous, actualTimes[G3PaceDeltaMax];
    unsigned actualCount;
    bool actualOverflow;
} G3PaceWindowStats;
typedef struct {
    uint64_t scene, render;
    uint64_t copied[G3PaceSources], seen[G3PaceSources], shownPictures[G3PaceSources];
    G3PacePicture pictures[G3PaceSources];
    double times[G3PaceInstants];
    unsigned timeIndex;
    G3PaceWindowStats window;
} G3PaceObservation;

static inline bool g3PaceScene(G3PaceObservation *p,uint64_t scene) {
    if (!scene || scene<p->scene) return false;
    if (scene!=p->scene) {
        memset(p,0,sizeof(*p));
        p->scene=scene;
    }
    return true;
}

typedef enum { G3PaceCap,G3PaceOpportunity,G3PaceNoDrawable,G3PaceSubmit } G3PaceEvent;
static inline void g3PaceObserveEvent(G3PaceObservation *p,G3PaceEvent event,uint64_t scene) {
    if (!g3PaceScene(p,scene)) return;
    switch(event) {
        case G3PaceCap: ++p->window.cap; break;
        case G3PaceOpportunity: ++p->window.offered; break;
        case G3PaceNoDrawable: ++p->window.unavailable; break;
        case G3PaceSubmit: ++p->window.submits; break;
    }
}

// A successful copy may only be attributed if the source writer stamp
// stayed stable across the actual GPU copy. Zero marks running/replaced
// writers, clears, or a source that has not been proven.
static inline uint64_t g3PaceStableSource(uint64_t before,uint64_t after) {
    // An odd stamp is still being recorded. The caller also checks enqueue.
    return before==after && !(before&1) ? before>>1 : 0;
}

static inline bool g3PaceWindowActive(const G3PaceObservation *p) {
    return p->window.copies || p->window.cap || p->window.offered ||
           p->window.unavailable || p->window.submits || p->window.callbacks;
}
static inline bool g3PaceTake(G3PaceObservation *p,G3PaceWindowStats *summary) {
    if (!g3PaceWindowActive(p)) return false;
    *summary=p->window;
    // Include the interval across reports once, without counting an extra
    // callback or carrying feedback across a scene reset.
    const double last=fmax(summary->last,summary->previous);
    p->window=(G3PaceWindowStats){.previous=summary->actualOverflow ? 0 : last};
    return true;
}

static inline bool g3PaceTimedTake(G3PaceObservation *p,uint64_t scene,uint64_t start,
                                  uint64_t now,G3PaceWindowStats *summary) {
    return scene && p->scene==scene && start && now>=start && now-start>=5000000000ull &&
           g3PaceTake(p,summary);
}

static inline bool g3PaceCopy(G3PaceObservation *p,uint64_t scene,uint64_t picture,
                              uint64_t source,G3PaceWindowStats *summary) {
    if (!g3PaceScene(p,scene) || !picture) return false;
    if (source>p->render) p->render=source;
    if (source && p->render-source<G3PaceSources) {
        ++p->window.attributedCopies;
        uint64_t *copied=&p->copied[source%G3PaceSources];
        if (*copied!=source) { *copied=source; ++p->window.generated; }
    }
    p->pictures[picture%G3PaceSources]=(G3PacePicture){picture,source};
    if (++p->window.copies!=G3PaceWindow) return false;
    return g3PaceTake(p,summary);
}

typedef struct {
    unsigned count, lowCount;
    double p95Ms, p99Ms, maxMs, lowFPS;
} G3PaceIntervals;

static inline G3PaceIntervals g3PaceActualIntervals(const G3PaceWindowStats *w) {
    G3PaceIntervals r={.p95Ms=-1,.p99Ms=-1,.maxMs=-1,.lowFPS=-1};
    if (w->actualOverflow) return r;
    double deltas[G3PaceDeltaMax];
    double previous=w->previous;
    for (unsigned i=0;i<w->actualCount;++i) {
        const double when=w->actualTimes[i];
        if (when<=previous) continue; // late callback from a closed window
        if (previous>0) {
            const double d=when-previous;
            unsigned j=r.count++;
            while (j && deltas[j-1]>d) { deltas[j]=deltas[j-1]; --j; }
            deltas[j]=d;
        }
        previous=when;
    }
    if (!r.count) return r;
    r.p95Ms=deltas[(95*r.count+99)/100-1]*1000;
    r.p99Ms=deltas[(99*r.count+99)/100-1]*1000;
    r.maxMs=deltas[r.count-1]*1000;
    // Reciprocal of the mean duration of the slowest ceil(N / 100) intervals.
    r.lowCount=(r.count+99)/100;
    double seconds=0;
    for (unsigned i=0;i<r.lowCount;++i) seconds+=deltas[r.count-1-i];
    r.lowFPS=r.lowCount/seconds;
    return r;
}

static inline void g3PacePresented(G3PaceObservation *p,uint64_t scene,uint64_t picture,double when) {
    if (!g3PaceScene(p,scene)) return;
    ++p->window.callbacks;
    if (!(when>0) || !isfinite(when)) { ++p->window.zeroTime; return; }
    for (unsigned i=0;i<G3PaceInstants;++i)
        if (p->times[i]==when) { ++p->window.duplicateTime; return; }
    p->times[p->timeIndex++%G3PaceInstants]=when;
    if (!p->window.first || when<p->window.first) p->window.first=when;
    if (when>p->window.last) p->window.last=when;
    ++p->window.confirmed;
    if (p->window.actualCount<G3PaceDeltaMax) {
        unsigned i=p->window.actualCount++;
        while (i && p->window.actualTimes[i-1]>when) {
            p->window.actualTimes[i]=p->window.actualTimes[i-1]; --i;
        }
        p->window.actualTimes[i]=when;
    } else p->window.actualOverflow=true;
    // Framegen uses no guest picture ticket. Include its presentation
    // interval but never credit it to an original or a guest draw.
    if (!picture) { ++p->window.interpolated; return; }
    const G3PacePicture item=p->pictures[picture%G3PaceSources];
    if (item.picture!=picture) {
        ++p->window.unknownPicture;
        ++p->window.unknownSource;
        return;
    }
    uint64_t *shown=&p->shownPictures[picture%G3PaceSources];
    if (*shown==picture) ++p->window.repeatPicture;
    else { *shown=picture; ++p->window.newPicture; }
    if (!item.source || p->render-item.source>=G3PaceSources) {
        ++p->window.unknownSource;
        return;
    }
    uint64_t *seen=&p->seen[item.source%G3PaceSources];
    if (*seen==item.source) ++p->window.repeatSource;
    else { *seen=item.source; ++p->window.newSource; }
}
