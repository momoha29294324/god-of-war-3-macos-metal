// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
typedef struct {
    uint64_t queued,wall,cpu,nonCPU,maxQueued,maxWall,bytes;
    unsigned count,clockDropped;
} G3GnmProvenance;

static inline void g3GnmSample(G3GnmProvenance *p,uint64_t bytes,
                                uint64_t enqueue,uint64_t start,uint64_t end,uint64_t cpu) {
    if (!enqueue || start<enqueue || end<start || cpu>end-start) {
        p->clockDropped++;
        return;
    }
    uint64_t wall=end-start, queued=start-enqueue;
    p->wall+=wall; p->cpu+=cpu; p->queued+=queued; p->nonCPU+=wall-cpu;
    p->bytes+=bytes; p->count++;
    if (queued>p->maxQueued) p->maxQueued=queued;
    if (wall>p->maxWall) p->maxWall=wall;
}
