// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include "MobileLifecycle.h"

typedef void (^G3EnqueueStep)(void);

// The only native physical commit entry. before/after enqueue neighboring
// GPU operations (wait/signal/drawable) and may bracket the recorder's
// residency mutation. They never wait for foreground or GPU completion.
// Admission happens first, on the thread that actually calls Metal.
static inline BOOL g3CommitMetal4(id<MTL4CommandQueue> queue,
    const id<MTL4CommandBuffer> *buffers, NSUInteger count, MTL4CommitOptions *options,
    BOOL waitForForeground, uint64_t *scene, G3EnqueueStep before, G3EnqueueStep after) {
    if (!queue || !buffers || !count || !options) return NO;
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
    if (!g3_mobile_lock_gpu_commit(waitForForeground,scene)) return NO;
    // One lifecycle completion for the actual physical batch, not one per
    // logical sequence. Metal feedback may run independently of this lock.
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        (void)feedback;
        g3_mobile_end_gpu();
    }];
#else
    (void)waitForForeground;
    if (scene) *scene=0;
#endif
    if (before) before();
    [queue commit:buffers count:count options:options];
    if (after) after();
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
    g3_mobile_unlock_gpu_commit();
#endif
    return YES;
}
