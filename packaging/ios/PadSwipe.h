// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

void g3_queue_pad_swipe(uint8_t x, uint8_t y);
void g3_clear_pad_swipe(void);

// One stroke, not a stream of moves. The game can poll more than once per
// frame, or the whole stroke can fall between two polls.
typedef struct {
    uint32_t startedMS;
    uint8_t x, y;
    bool active;
} G3PadSwipe;

static inline bool g3_pad_swipe_live(G3PadSwipe swipe, uint32_t nowMS) {
    // A quick release must span several game reads. Count from the first
    // tilt so holding the stick longer adds no delay on release.
    return swipe.active && nowMS-swipe.startedMS<120u;
}
