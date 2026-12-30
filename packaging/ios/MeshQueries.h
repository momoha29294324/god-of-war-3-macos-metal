// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>

// GOW3rehooked 1b226a9 vk_gpu.cpp MeshQuery / CopyRange: use a closed
// mesh query on the GPU. Keep CPU counter publication entirely independent.
// The two backend-0 snapshots differ by exactly one visibility slot only
// for an uninterrupted pair. Split intervals still use the ordered CPU sum.
enum { G3MeshSlots=2048 };
@interface G3MeshQueries : NSObject {
@public
    struct { uint64_t physical; unsigned slotPlusOne; } entries[G3MeshSlots];
    uint64_t begin, generation;
    unsigned phase;
    BOOL started, open, invalid;
    id<MTLBuffer> source;
}
@end
@implementation G3MeshQueries
@end

static inline unsigned g3MeshIndex(uint64_t physical) {
    return (physical>>7)&(G3MeshSlots-1);
}

static inline void g3MeshEvent(G3MeshQueries *m,BOOL event,uint64_t lo,uint64_t gen,
                               id<MTLBuffer> slots,unsigned first,unsigned count) {
    if (!event) {
        if (count) m->open=NO;
        return;
    }
    if (!m->started) {
        m->started=YES;
        m->phase=lo&0x70;
        m->generation=gen;
    }
    // A mixture of overlapping layouts or a mapping transition makes a
    // direct slot lookup unsafe. The guest writeback path is unchanged.
    if ((gen&1) || gen!=m->generation || (lo&0x77)!=m->phase) m->invalid=YES;
    if (m->invalid) return;
    unsigned i=g3MeshIndex(lo);
    m->entries[i].slotPlusOne=0;
    if (!(lo&8)) {
        m->begin=lo;
        m->open=YES;
        return;
    }
    if (m->open && lo==m->begin+8 && count==1 && slots && (!m->source || m->source==slots)) {
        m->source=slots;
        m->entries[i].physical=m->begin;
        m->entries[i].slotPlusOne=first+1;
    }
    m->open=NO;
}
