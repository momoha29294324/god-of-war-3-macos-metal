// SPDX-License-Identifier: GPL-2.0-or-later
// Private diagnostic stream, written by the serial GNM producer only.
// GPU timings arrive separately on the existing counter-heap listener.
#pragma once
#if defined(G3_HOST_EOP_PROBE)
#include <stdio.h>
#include "EopReceipt.h"
extern FILE *g3GraphFile;
extern uint64_t g3GraphAfterPS;
void g3GraphMatch(void);
unsigned g3GraphBuffer(id<MTLBuffer> buffer);
void g3GraphImage(const char *role,unsigned slot,id<MTLTexture> view);
#define G3_GRAPH(...) do { if (g3GraphFile) { __VA_ARGS__; } } while (0)
#else
#define G3_GRAPH(...) do {} while (0)
#endif
