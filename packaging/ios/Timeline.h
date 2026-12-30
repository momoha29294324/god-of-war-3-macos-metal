// SPDX-License-Identifier: GPL-2.0-or-later
// Adapted from nxnative nvn_mtl.m, post_rec and post_complete.
// Copyright (c) 2026 seedds. See third_party/nxnative/LICENSE.
#pragma once
#import <Metal/Metal.h>
#include "RenderOptions.h"

#include "third_party/nxnative/dm/gfx/nvn/allocator_limits.inc"
enum { G3PostCount = SUB_FLIGHT_MAX }; // ceiling, not per-device allocation

static inline NSUInteger g3FlightCapacity(uint64_t budget) {
    // A frame can seal several independent query and present submissions.
    // Leave room for a second group without extending the display ring.
    if (budget>=G3ReplayLargeBudget) return G3PostCount;
    return g3StandardReplay(budget) ? 6 : 3;
}

// A failed guest write must stop the sequence before any dependent notification.
typedef BOOL (^G3PostAction)(void);

// Each instance belongs to exactly one Metal 4 queue. A GPU shared event
// and a CPU-published fence are deliberately different timelines.
@interface G3Timeline : NSObject
@property(nonatomic,readonly) id<MTLSharedEvent> signal;
@property(nonatomic,readonly) uint64_t done;
@property(nonatomic,readonly) BOOL failed;
- (instancetype)initWithDevice:(id<MTLDevice>)device;
- (instancetype)initWithDevice:(id<MTLDevice>)device capacity:(NSUInteger)capacity;
- (BOOL)registerFence:(uint64_t)fence actions:(NSArray<G3PostAction> *)actions;
- (BOOL)appendAction:(G3PostAction)action toFence:(uint64_t)fence;
// Ordered success: after guest work, before publishing done. After failure,
// retire only work whose GPU completion was independently established.
- (BOOL)registerFence:(uint64_t)fence actions:(NSArray<G3PostAction> *)actions retirement:(dispatch_block_t)retirement;
// Guest work and retirement share a coalesced GPU-event listener.
- (void)notifyOnSignal:(uint64_t)fence;
- (void)fail:(NSError *)error;
- (void)feedback:(uint64_t)fence error:(NSError *)error;
- (BOOL)early:(uint64_t)fence;
// A predicate consumes guest writes only. This does not permit reuse of
// the submission, its visibility slots, allocations or residency set.
- (BOOL)waitForWrites:(uint64_t)fence timeoutMS:(uint64_t)ms error:(NSError **)error;
- (BOOL)wait:(uint64_t)fence timeoutMS:(uint64_t)ms error:(NSError **)error;
@end
