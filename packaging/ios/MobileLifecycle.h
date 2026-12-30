// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <TargetConditionals.h>
#include <stdbool.h>
#include <stdint.h>

#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
typedef struct {
    bool active;
    uint64_t generation, firstFrame;
    unsigned gpuPending;
} G3MobileState;

// UIKit changes state; these never execute a Metal command or wait for GPU.
bool g3_mobile_set_active(bool active);
G3MobileState g3_mobile_state(void);
uint64_t g3_mobile_active_ns(void);

// Only background workers may wait. A ticket admits one batch and stays
// outstanding until actual GPU feedback (including failed feedback).
void g3_mobile_wait_active(void);
// The commit adapter keeps this gate only across enqueue, never while
// waiting on Metal feedback. Stopping the scene takes the same gate.
bool g3_mobile_lock_gpu_commit(bool wait, uint64_t *generation);
void g3_mobile_unlock_gpu_commit(void);
void g3_mobile_end_gpu(void);
// Only the first displayed frame in the current foreground scene returns true.
bool g3_mobile_presented(uint64_t generation, double presentedTime);
#endif
