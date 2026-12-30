// SPDX-License-Identifier: GPL-2.0-or-later
#include "TextureTrace.h"
#include <pthread.h>
#include <time.h>
#include <mach/mach.h>

// Keep ranges, never copies of an entire WAD or a rolling stream of pixels.
enum { FileCount=4096, TileCount=16384, WriteCount=8192 };
typedef struct { uintptr_t lo,hi; uint64_t offset; const void *entry; } Read;
typedef struct { uintptr_t lo,hi; G3TextureOrigin origin; } Tile;
typedef struct { uintptr_t lo,hi; uint64_t serial; G3TraceWriter kind; } Write;
static Read files[FileCount];
static Tile tiles[TileCount];
static Write writes[WriteCount];
static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
static G3TraceCounts counts;
static G3TraceState state;
static uint64_t deadline,serial;
_Atomic bool g3TraceActive;

static bool active(void) {
    if (!atomic_load_explicit(&g3TraceActive,memory_order_relaxed)) return false;
    if (state!=G3TraceCapturing && clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)>=deadline) {
        state=G3TraceExpired;
        atomic_store(&g3TraceActive,false);
        return false;
    }
    return true;
}
G3TraceState g3TraceState(void) {
    pthread_mutex_lock(&lock);
    active();
    G3TraceState result=state;
    pthread_mutex_unlock(&lock);
    return result;
}
static bool start(G3TraceState next) {
    pthread_mutex_lock(&lock);
    bool ok=!active();
    if (ok) {
        counts=(G3TraceCounts){0};
        serial=0;
        deadline=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)+120000000000ull;
        state=next;
        atomic_store(&g3TraceActive,true);
    } else if (state==G3TraceRecording && next==G3TraceRequested) {
        // Keep the history accumulated before loading the scene.
        state=next;
        ok=true;
    }
    pthread_mutex_unlock(&lock);
    return ok;
}
bool g3TraceStart(void) { return start(G3TraceRecording); }
bool g3TraceCaptureNow(void) { return start(G3TraceRequested); }
static bool advance(G3TraceState before,G3TraceState after) {
    pthread_mutex_lock(&lock);
    bool ok=active() && state==before;
    if (ok) state=after;
    pthread_mutex_unlock(&lock);
    return ok;
}
bool g3TraceRequest(void) { return advance(G3TraceRecording,G3TraceRequested); }
bool g3TraceClaim(void) { return advance(G3TraceRequested,G3TraceCapturing); }
void g3TraceStop(void) {
    pthread_mutex_lock(&lock);
    if (state!=G3TraceCapturing) {
        state=G3TraceOff;
        atomic_store(&g3TraceActive,false);
    }
    pthread_mutex_unlock(&lock);
}
void g3TraceFinish(G3TraceState status) {
    pthread_mutex_lock(&lock);
    if (state==G3TraceCapturing) {
        state=status;
        atomic_store(&g3TraceActive,false);
    }
    pthread_mutex_unlock(&lock);
}
G3TraceCounts g3TraceCounts(void) {
    pthread_mutex_lock(&lock);
    G3TraceCounts result=counts;
    pthread_mutex_unlock(&lock);
    return result;
}
void g3TraceRead(const void *entry,uintptr_t dst,uint64_t size,uint64_t offset) {
    if (!dst || !size || size>UINTPTR_MAX-dst || size>UINT64_MAX-offset) return;
    pthread_mutex_lock(&lock);
    if (active()) {
        Read *last=counts.reads ? &files[(counts.reads-1)%FileCount] : NULL;
        if (entry) ++counts.wadReads;
        if (last && entry && last->entry==entry && last->hi==dst && last->offset+(dst-last->lo)==offset)
            last->hi+=size;
        else files[counts.reads++%FileCount]=(Read){dst,dst+size,offset,entry};
    }
    pthread_mutex_unlock(&lock);
}
void g3TraceWrite(uintptr_t dst,uint64_t size,G3TraceWriter writer) {
    if (!dst || !size || size>UINTPTR_MAX-dst) return;
    pthread_mutex_lock(&lock);
    if (active()) writes[counts.writes++%WriteCount]=(Write){dst,dst+size,++serial,writer};
    pthread_mutex_unlock(&lock);
}

// The tiler can use a guest stack outside the Metal allocation map. Inspect
// only these two small arguments, without faulting on an invalid guest call.
static bool arguments(uintptr_t from,void *out,size_t size) {
    vm_size_t copied=0;
    return vm_read_overwrite(mach_task_self(),from,size,(vm_address_t)out,&copied)==KERN_SUCCESS &&
           copied==size;
}
// CUSA01740 Tiler1d::tileSurfaceRegion, at the authenticated call entry.
void g3TraceTiler(const uint64_t *r) {
    if (!atomic_load_explicit(&g3TraceActive,memory_order_relaxed)) return;
    uintptr_t dst=r[6],src=r[2];
    if (!dst || !src || !r[7] || !r[1]) return;
    uint32_t t[15],box[6];
    if (!arguments(r[7],t,sizeof(t)) || !arguments(r[1],box,sizeof(box))) return;
    unsigned cols=box[3],rows=box[4],pitch=(uint32_t)r[8],bytes=t[9]/8;
    if (t[1]!=2 || t[2]!=1 || t[12]!=1 || !t[14] || t[14]>2048 ||
        (t[9]!=64 && t[9]!=128) || !cols || !rows || cols>pitch || pitch>16384 ||
        cols>t[3] || rows>t[4] || rows>16384 || t[13]!=64*bytes || cols>8*t[14] ||
        box[5]!=1 || box[0] || box[1] || box[2]) return;
    uint64_t span=((uint64_t)(rows-1)*pitch+cols)*bytes;
    uint64_t tiled=(uint64_t)t[14]*((rows+7)/8)*64*bytes;
    if (span>UINTPTR_MAX-src || tiled>UINTPTR_MAX-dst) return;
    pthread_mutex_lock(&lock);
    if (active()) {
        G3TextureOrigin o={.serial=++serial,.columns=cols,.rows=rows,.pitch=pitch,.bytes=bytes};
        // A newer partial overwrite invalidates the old association. Never
        // stitch unrelated reads together just because their addresses fit.
        for (uint64_t n=0;n<counts.reads && n<FileCount;n++) {
            Read f=files[(counts.reads-1-n)%FileCount];
            if (f.hi<=src || f.lo>=src+span) continue;
            if (f.entry && src>=f.lo && span<=f.hi-src) {
                o.entry=f.entry;
                o.offset=f.offset+(src-f.lo);
                o.available=f.hi-src;
                ++counts.wadTiles;
            } else o.partial=true;
            break;
        }
        tiles[counts.tiles++%TileCount]=(Tile){dst,dst+tiled,o};
    }
    pthread_mutex_unlock(&lock);
}
G3TextureOrigin g3TraceLookup(uintptr_t dst,uint64_t size) {
    G3TextureOrigin o={0};
    if (!dst || !size || size>UINTPTR_MAX-dst) return o;
    pthread_mutex_lock(&lock);
    if (active()) {
        for (uint64_t n=0;n<counts.tiles && n<TileCount;n++) {
            const Tile *t=&tiles[(counts.tiles-1-n)%TileCount];
            if (t->hi<=dst || t->lo>=dst+size) continue;
            if (t->lo==dst && t->hi>=dst+size) o=t->origin;
            else o.partial=true;
            break;
        }
        for (uint64_t n=0;n<counts.writes && n<WriteCount;n++) {
            Write w=writes[(counts.writes-1-n)%WriteCount];
            if (w.serial<=o.serial) break;
            if (w.lo<dst+size && w.hi>dst) { o.writer=w.kind; break; }
        }
        o.overwrittenHistory=counts.writes>WriteCount && writes[counts.writes%WriteCount].serial>o.serial;
    }
    pthread_mutex_unlock(&lock);
    return o;
}
