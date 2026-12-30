// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef G3_PLAY_CHEATS_H
#define G3_PLAY_CHEATS_H
#include <stdatomic.h>
#include <stdbool.h>

typedef enum {
    G3CheatHealth, G3CheatMagic, G3CheatItem, G3CheatRage,
    G3CheatOrbs, G3CheatVeryHard, G3CheatJumps, G3CheatCount
} G3Cheat;

// Session-only. The UI publishes a bit mask. Guest workers only read it,
// and no other memory depends on the order in which they see a change.
extern _Atomic unsigned g3PlayCheats;

static inline bool g3CheatEnabled(G3Cheat id) {
    return (atomic_load_explicit(&g3PlayCheats, memory_order_relaxed) & (1u << id)) != 0;
}

static inline void g3SetCheat(G3Cheat id, bool enabled) {
    if (enabled) atomic_fetch_or_explicit(&g3PlayCheats, 1u << id, memory_order_relaxed);
    else atomic_fetch_and_explicit(&g3PlayCheats, ~(1u << id), memory_order_relaxed);
}

static inline void g3DisableCheats(void) {
    atomic_store_explicit(&g3PlayCheats, 0, memory_order_relaxed);
}

#ifdef __OBJC__
static NSString *const g3CheatNames[G3CheatCount] = {
    [G3CheatHealth] = @"无限生命", [G3CheatMagic] = @"无限魔法",
    [G3CheatItem] = @"无限道具能量", [G3CheatRage] = @"无限怒气",
    [G3CheatOrbs] = @"红魂最大值", [G3CheatVeryHard] = @"解锁混沌难度",
    [G3CheatJumps] = @"无限二段跳"
};
static NSString *const g3CheatNotice = @"开关仅本次有效。红魂等变化可能写入存档，关闭后不会回退。";
#endif
#endif
