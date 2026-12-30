// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <TargetConditionals.h>
#include <stdbool.h>
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
typedef enum { G3EnvNone, G3EnvFile, G3EnvLaunch } G3EnvSource;
// Applies Documents/env.txt before starting guest/renderer/worker threads.
// The return value identifies the effective source of enabled Metal stats.
G3EnvSource g3_mobile_env_load(const char *documents);
// An explicit launcher choice wins; absent preferences retain the exact
// allowlisted file/launch behavior. Call before preparing renderer/guest.
bool g3_mobile_env_apply_performance_choice(int choice);
bool g3_mobile_env_apply_audio_choice(int choice);
bool g3_mobile_env_flag(const char *name);
#endif
