// SPDX-License-Identifier: GPL-2.0-or-later
// Bind nxnative's unchanged allocator to this Metal queue. The serial
// producer may migrate between GCD threads. Bind only for each call.
#pragma once
#include "third_party/nxnative/dm/gfx/nvn/arena_types.inc"

typedef struct {
    __strong id<MTLDevice> device;
    __strong id<MTLResidencySet> resident;
    NSMutableArray<NvArena *> *__strong available, *__strong used;
    NvArena *__strong current;
    uint64_t done, fence, epoch, made;
    pthread_mutex_t lock;
} G3UploadArena;
static _Thread_local G3UploadArena *g3Arena;
#define g_arenas (g3Arena->available)
#define g_sub_arenas (g3Arena->used)
#define g_cur_arena (g3Arena->current)
#define g_done (g3Arena->done)
#define g_fence (g3Arena->fence)
#define g_arena_epoch (g3Arena->epoch)
#define g_arena_made (g3Arena->made)
#define g_dev (g3Arena->device)
#define g_mu (g3Arena->lock)
#define res_add(b) [g3Arena->resident addAllocation:(b)]
#define res_remove(b) [g3Arena->resident removeAllocation:(b)]
// Propagate allocation failure through the normal invalid-range path.
// The empty owner is never selected from the free list (len == 0).
#define MDIE(...) return a
#define arena_begin g3ArenaBegin
#define arena_commit g3ArenaCommit
#include "third_party/nxnative/dm/gfx/nvn/arena.inc"
#undef arena_commit
#undef arena_begin
#undef MDIE
#undef res_remove
#undef res_add
#undef g_mu
#undef g_dev
#undef g_arena_made
#undef g_arena_epoch
#undef g_fence
#undef g_done
#undef g_cur_arena
#undef g_sub_arenas
#undef g_arenas
