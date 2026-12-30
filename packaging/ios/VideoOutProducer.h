// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include "VideoOutOrder.h"

// Keep the producer prefix and existing storage/read ledger under the same
// external lock. This adapter never waits, executes commands or guesses which
// render job a separately submitted guest flip refers to.
typedef struct {
    G3VideoOrder order;
    uint64_t accepted, submitted, open, writer[16];
} G3VideoProducer;

typedef struct {
    uint64_t job, prefix, generation;
    unsigned slot;
} G3VideoExpectation;

// The serial GNM ingress stamps jobs only when queue admission will succeed.
static inline uint64_t g3VideoJobAccept(G3VideoProducer *p) {
    return p->accepted<UINT64_MAX ? ++p->accepted : 0;
}

static inline bool g3VideoJobBegin(G3VideoProducer *p,uint64_t job) {
    if (p->open || !job || job>p->accepted || job-1!=p->submitted) return false;
    p->open=job;
    return true;
}

static inline bool g3VideoProducerWrite(G3VideoProducer *p,uint64_t job,
                                        unsigned slot,uint64_t generation,G3VideoVersion *out) {
    if (!job || p->open!=job || !g3VideoWrite(&p->order,slot,generation,out)) return false;
    p->writer[slot]=job;
    return true;
}

static inline bool g3VideoProducerSeal(G3VideoProducer *p,uint64_t job,G3VideoVersion v) {
    return job && p->open==job && v.slot<16 && p->writer[v.slot]==job &&
           g3VideoSeal(&p->order,v);
}

// This receipt must come from the physical enqueue path, after the command
// buffer (and any specified shared-event signal) really entered Metal.
static inline bool g3VideoProducerEnqueued(G3VideoProducer *p,uint64_t job,G3VideoVersion v,
                                           G3VideoDependency submitted) {
    return job && p->open==job && v.slot<16 && p->writer[v.slot]==job &&
           g3VideoEnqueued(&p->order,v,submitted);
}

// Call only after processing actually ends successfully. Even if a writer is
// recorded or sealed, this prefix does not advance until its final physical
// submit gets its receipt. A failed job leaves the speculative path closed.
static inline bool g3VideoJobEnd(G3VideoProducer *p,uint64_t job) {
    if (!job || p->open!=job) return false;
    for (unsigned s=0;s<16;++s)
        if (p->writer[s]==job && !p->order.slots[s].submitted.queue) return false;
    p->open=0;
    p->submitted=job;
    return true;
}

// 'job' is an independently proved guest reference, NOT the last accepted,
// submitted or completed job, and not a value inferred from the slot or arg.
static inline bool g3VideoExpect(G3VideoProducer *p,uint64_t job,unsigned slot,
                                 uint64_t generation,G3VideoExpectation *out) {
    if (!out || slot>=16 || !job || job>p->accepted || !generation ||
        p->order.slots[slot].generation!=generation) return false;
    *out=(G3VideoExpectation){.job=job,.prefix=p->accepted,.generation=generation,.slot=slot};
    return true;
}

// No CPU GPU-completion wait is needed here. Require the whole ingress
// prefix captured by the request so an earlier pending job cannot secretly
// replace the requested storage version. Later writes before acquire fail
// the job comparison; later writes after acquire are rejected by the pin.
static inline bool g3VideoAcquireExpected(G3VideoProducer *p,G3VideoExpectation x,
                                           uint64_t queue,G3VideoDependency *wait,G3VideoRead *read) {
    if (x.slot>=16 || !x.job || x.job>x.prefix || x.prefix>p->submitted ||
        p->writer[x.slot]!=x.job) return false;
    const G3VideoStorage *slot=p->order.slots+x.slot;
    return g3VideoAcquire(&p->order,(G3VideoVersion){x.generation,slot->write,x.slot},queue,wait,read);
}
