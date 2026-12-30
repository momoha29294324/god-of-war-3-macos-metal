// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <TargetConditionals.h>
// Writer provenance and immutable scanout snapshots are diagnostic on
// both targets. Ordered GPU completion and guest writes are unconditional.
#if defined(G3_IOS_EOP_PROBE) || defined(G3_HOST_EOP_PROBE)
#define G3_TRACK_GUEST_EOP 1
#else
#define G3_TRACK_GUEST_EOP 0
#endif
#if G3_TRACK_GUEST_EOP || defined(G3_TEST_EOP_ORDER)
#include "EopWriter.h"
#include <stdbool.h>
#include <stdatomic.h>
// Set during renderer preparation before guest threads are started.
extern _Atomic bool g3EopTraceEnabled;
void g3ConfigureEopTrace(bool enable);
// job is an ingress ordinal, not a completed-job or storage-generation fence.
uint64_t g3WorkerIngressJob(void);
uint64_t g3CurrentIngress(void);
bool g3CanDeferSlotDrain(void);
void g3DeferSlotDrain(const uint32_t *successor);
void g3ObservedWorkerState(uint64_t *retired,uint64_t *open);
void g3EopPublishingWriter(G3ObservedWriter w);
G3ObservedWriter g3TakeWaitedEop(void);
void g3BindObservedSlot(unsigned slot);
void g3NoteObservedSlot(unsigned slot,uint64_t job);
void g3MarkObservedSlot(unsigned slot,uint64_t job,_Atomic(unsigned) *bits);
bool g3CountObservedFlip(int slot,G3ObservedWriter w,_Atomic(unsigned) *bits);
G3ObservedWriter g3CaptureObserved(uint64_t job);
void g3ScanoutWitness(G3ObservedWriter w);
G3ObservedWriter g3ScanoutForSlot(int slot);
int g3MatchObserved(G3ObservedWriter w,int slot);
#endif
