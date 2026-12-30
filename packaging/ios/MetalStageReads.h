// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>

// A compiled stage has at most 36 resource spans and 12 vertex spans.
// Destinations are host-owned stage scratch, never guest pointers.
enum { G3StageReadLimit=48, G3StageReadBytes=192*4 };
typedef struct {
    uintptr_t address;
    void *out;
    unsigned bytes;
} G3StageRead;

// Return the number of successful reads, stopping at the first bad span.
unsigned runtime_memory_metal_stage(const G3StageRead *reads,unsigned count);
