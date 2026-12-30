// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

// Game-slot ledger only. Serialize all operations under one short lock; never
// wait for a GPU/guest/queue while holding it. Storage is a retained canonical
// allocation identity, not a guest address or texture-view identity.
typedef struct { uint64_t generation, write; unsigned slot; } G3VideoVersion;
typedef struct { uint64_t queue, event, value; } G3VideoDependency;
typedef struct {
    uint64_t storage, generation, write, sealed;
    G3VideoDependency submitted;
} G3VideoStorage;
typedef struct { uint64_t id; G3VideoVersion version; } G3VideoRead;
typedef struct {
    G3VideoStorage slots[16];
    G3VideoRead reads[16]; // same hard upper bound as VideoOut pending flips
    uint64_t nextGeneration, nextRead;
} G3VideoOrder;
static inline bool g3VideoSame(G3VideoVersion a,G3VideoVersion b) {
    return a.slot==b.slot && a.generation==b.generation && a.write==b.write;
}
static inline bool g3VideoReading(const G3VideoOrder *o,unsigned s) {
    for (unsigned i=0;i<16;++i) if (o->reads[i].id && o->reads[i].version.slot==s) return true;
    return false;
}
// Rebinding requires external prior GPU retirement and a new generation.
// Aliased live storage cannot safely be represented as independent slots.
static inline bool g3VideoRegister(G3VideoOrder *o,unsigned s,uint64_t storage) {
    if (s>=16 || !storage || o->nextGeneration==UINT64_MAX || g3VideoReading(o,s)) return false;
    for (unsigned i=0;i<16;++i) if (i!=s && o->slots[i].storage==storage) return false;
    o->slots[s]=(G3VideoStorage){.storage=storage,.generation=++o->nextGeneration}; return true;
}
// Called by the producer before encoding any content change, including clears.
static inline bool g3VideoWrite(G3VideoOrder *o,unsigned s,uint64_t gen,G3VideoVersion *out) {
    if (s>=16 || !out || !gen || gen!=o->slots[s].generation || g3VideoReading(o,s)) return false;
    G3VideoStorage *p=o->slots+s;
    if (p->write==UINT64_MAX) return false;
    p->submitted=(G3VideoDependency){0};
    *out=(G3VideoVersion){gen,++p->write,s}; return true;
}
static inline bool g3VideoCurrent(const G3VideoOrder *o,G3VideoVersion v) {
    return v.slot<16 && v.generation && v.write && o->slots[v.slot].generation==v.generation &&
           o->slots[v.slot].write==v.write;
}
// Producer closes its pass, not the scanout thread. Closing is not enqueue.
static inline bool g3VideoSeal(G3VideoOrder *o,G3VideoVersion v) {
    if (!g3VideoCurrent(o,v)) return false;
    o->slots[v.slot].sealed=v.write; return true;
}
// Only after actual producer command enqueue. An explicit shared-event signal
// encoded on that submission is required for a different consumer queue.
static inline bool g3VideoEnqueued(G3VideoOrder *o,G3VideoVersion v,G3VideoDependency d) {
    if (!g3VideoCurrent(o,v) || o->slots[v.slot].sealed!=v.write || !d.queue ||
        (!!d.event != !!d.value) || o->slots[v.slot].submitted.queue) return false;
    o->slots[v.slot].submitted=d; return true;
}
// Caller must independently know *which* version its guest flip expects. Do
// not snapshot the last completed version in lieu of a guest-order relation.
// Nonzero wait must be encoded before copy (failure cancels ticket, no event).
static inline bool g3VideoAcquire(G3VideoOrder *o,G3VideoVersion v,uint64_t queue,
                                  G3VideoDependency *wait,G3VideoRead *read) {
    if (!g3VideoCurrent(o,v) || !queue || !wait || !read || o->nextRead==UINT64_MAX) return false;
    G3VideoDependency d=o->slots[v.slot].submitted;
    if (!d.queue || (d.queue!=queue && !d.event)) return false;
    for (unsigned i=0;i<16;++i) if (!o->reads[i].id) {
        *read=o->reads[i]=(G3VideoRead){++o->nextRead,v};
        *wait=d.queue==queue?(G3VideoDependency){0}:d; return true;
    }
    return false;
}
// Called after copy reader completes (or if none was enqueued). No guest event
// or display-ring publication occurs here; failed copies must stay failed.
static inline bool g3VideoRelease(G3VideoOrder *o,G3VideoRead r) {
    for (unsigned i=0;r.id && i<16;++i)
        if(o->reads[i].id==r.id && g3VideoSame(o->reads[i].version,r.version)) {
            o->reads[i]=(G3VideoRead){0}; return true;
        }
    return false;
}
