// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdlib.h>
#if defined(__APPLE__)
#include <TargetConditionals.h>
#endif
#define G3_NATIVE_PLAY_TEXTURE_DEFAULT "exact-color"
// Reopening a long pass stores and reloads its attachments. Keep the
// threshold independent of the regular encoder-boundary cut on both hosts.
#define G3_NATIVE_PLAY_PASS_SPLIT "128"
// Hand off a batch before the GPU runs dry during combat. The recorder
// still admits at most one extra batch behind an executing submission.
#define G3_NATIVE_PLAY_AHEAD_DRAWS 224u
#define G3_NATIVE_PLAY_CP_QOS "1"

// Install before Replay initializes nxnative's process-cached split policy.
// This applies to all normal Play hosts and preserves launch overrides.
static inline bool g3InstallNativePlayPassDefault(void) {
    return setenv("DM_NVN_PASS_SPLIT",G3_NATIVE_PLAY_PASS_SPLIT,0)==0;
}
