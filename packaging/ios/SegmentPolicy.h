// SPDX-License-Identifier: GPL-2.0-or-later
// Adapt the unchanged nvn_mtl.m cut policy to a queue-local PM4 worker.
// Original by seedds, MIT. See third_party/nxnative/README.md.
#pragma once
#include <stdint.h>
#include <stdlib.h>

typedef struct {
    uint64_t draws, start;
    int open, copy, pending;
} G3Cut;
#define g_stat_draw s->draws
#define g_cut_draw0 s->start
#define g_cb s->open
#define g_cut_copy s->copy
#define g_rt_merged s->pending
#define MLOG(...) ((void)0)
#define sub_cut_ready(...) g3CutReady(const G3Cut *s)
#include "third_party/nxnative/dm/gfx/nvn/cut_policy.inc"
#undef sub_cut_ready
#undef MLOG
#undef g_rt_merged
#undef g_cut_copy
#undef g_cb
#undef g_cut_draw0
#undef g_stat_draw
