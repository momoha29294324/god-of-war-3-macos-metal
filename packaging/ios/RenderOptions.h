// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

// Recommended GPU working set, not installed system memory.
#define G3ReplayMidBudget (10ull << 30)
#define G3ReplayLargeBudget (12ull << 30)

// Normal Play shares the six-submission minimum and read-only uniform reuse.
// The device budget still governs residency and eviction. Keep the separate
// first-battle control and non-Play probes on their original budget policy.
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
enum { G3PlayReplayDefaults = 1 };
#else
enum { G3PlayReplayDefaults = 0 };
#endif

static inline bool g3StandardReplay(uint64_t workingSet) {
    return G3PlayReplayDefaults || workingSet>=G3ReplayMidBudget;
}

// All app environment sources (including the iOS allowlisted env.txt keys)
// are established before Screen/Replay initialize. Never poll them on a draw.
typedef struct {
    bool profile, strictWaits, uniformSnapshots, uniformRequested;
    bool recordRequested, merge, batchQueries, optimizeMaterials, exactQueries, traceQueries;
    const char *budgetPct, *budgetMB, *windowIdle, *textureMB, *textureKeep;
} G3RenderOptions;

// Malformed supplied text has the same semantics as absent. Exact 0/1
// matches the iPhone Documents parser and avoids presence-only surprises.
static inline int g3SwitchValue(const char *value) {
    return !value ? -1 : !strcmp(value,"0") ? 0 : !strcmp(value,"1") ? 1 : -1;
}
static inline bool g3RenderSwitch(const char *key,bool fallback) {
    const int choice=g3SwitchValue(getenv(key));
    return choice<0 ? fallback : choice!=0;
}
static inline bool g3RenderFlag(const char *key) { return g3RenderSwitch(key,false); }

static inline bool g3OneSampleRequested(const char *value,bool pinnedTwoSample) {
    return !pinnedTwoSample && g3SwitchValue(value)==1;
}
static inline bool g3RenderIntegerFlag(const char *key) {
    const char *v=getenv(key);
    return v && strtol(v,NULL,10)!=0;
}
static inline G3RenderOptions g3ReadRenderOptions(uint64_t workingSet) {
    const int uniform=g3SwitchValue(getenv("G3_UNIFORM_SNAPSHOTS"));
    const bool strict=g3RenderFlag("G3_STRICT_WAITS");
    const char *record=getenv("DM_NVN_ENC_THREAD");
    const char *merge=getenv("DM_NVN_SUB_MERGE");
    return (G3RenderOptions){
        .profile=g3RenderFlag("G3_METAL_STATS"),
        .strictWaits=strict,
        .uniformSnapshots=uniform>=0 ? uniform!=0 : g3StandardReplay(workingSet),
        .uniformRequested=uniform>=0,
        .recordRequested=!record || strtol(record,NULL,10)>0,
        .merge=merge && strcmp(merge,"0"),
        .batchQueries=g3RenderIntegerFlag("G3_BATCH_QUERY_POST"),
        .optimizeMaterials=g3RenderIntegerFlag("G3_OPTIMIZE_MATERIALS"),
        .exactQueries=g3RenderSwitch("G3_EXACT_QUERY_SPANS",!strict),
        .traceQueries=g3RenderIntegerFlag("G3_TRACE_QUERY_SPANS"),
        .budgetPct=getenv("PS4_GNM_GPU_BUDGET_PCT"), .budgetMB=getenv("PS4_GNM_GPU_BUDGET_MB"),
        .windowIdle=getenv("PS4_GNM_GPU_WINDOW_IDLE_S"), .textureMB=getenv("PS4_GNM_TEX_CACHE_MB"),
        .textureKeep=getenv("PS4_GNM_TEX_KEEP_MS"),
    };
}
