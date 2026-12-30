// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdatomic.h>

// The UI starts a bounded history before a level load. Only the serial PM4
// producer can claim a frame. The report contains no pointers or game bytes.
typedef enum {
    G3TraceOff, G3TraceRecording, G3TraceRequested, G3TraceCapturing,
    G3TraceSaved, G3TraceEmpty, G3TraceFailed, G3TraceExpired
} G3TraceState;
typedef enum { G3TraceNoWrite, G3TraceDMA, G3TraceBacking, G3TraceReadback } G3TraceWriter;
typedef struct {
    const void *entry;
    uint64_t offset, available, serial;
    uint32_t pitch, columns, rows, bytes;
    G3TraceWriter writer;
    bool partial, overwrittenHistory;
} G3TextureOrigin;
typedef struct {
    uint64_t reads, tiles, writes, wadReads, wadTiles;
} G3TraceCounts;
extern _Atomic bool g3TraceActive;
G3TraceState g3TraceState(void);
bool g3TraceStart(void);
bool g3TraceCaptureNow(void);
bool g3TraceRequest(void);
void g3TraceStop(void);
bool g3TraceClaim(void);
void g3TraceFinish(G3TraceState status);
G3TraceCounts g3TraceCounts(void);
void g3TraceRead(const void *entry,uintptr_t dst,uint64_t size,uint64_t offset);
void g3TraceTiler(const uint64_t *r);
void g3TraceWrite(uintptr_t dst,uint64_t size,G3TraceWriter writer);
G3TextureOrigin g3TraceLookup(uintptr_t dst,uint64_t size);
bool g3TraceWad(const void *entry,uint64_t offset,void *out,size_t size,char *name,size_t capacity);
