// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "BattleCalibration.h"
typedef struct {
    unsigned frame, anchor, index, stage, prelude, due, end, applied;
    unsigned intro_ack, pre_ack, battle_ack, skipped_prelude, dirty_gaps;
    bool running, credits_expected, credits, intro, credits_skipped, read_seen, pending, done;
    const char *failure;
    uint64_t value, first_draw, last_draw, window_begin, window_end, max_gap;
    uint32_t ms[750]; unsigned draw_count, samples;
} G3FirstBattle;
void g3BattleInit(G3FirstBattle *,bool credits_expected);
void g3BattleAbort(G3FirstBattle *,const char *);
void g3BattleMovie(G3FirstBattle *,bool credits);
void g3BattleSubmit(G3FirstBattle *,size_t);
void g3BattleFlip(G3FirstBattle *,bool,unsigned,unsigned,uint64_t);
bool g3BattlePad(G3FirstBattle *,bool,uint64_t *);
enum {G3_BATTLE_MEASURE_FROM=660,G3_BATTLE_MEASURE_TO=1380};
#define G3_BATTLE_NEUTRAL UINT64_C(0x8080808000000000)
#ifdef G3_IOS_FIRST_BATTLE
void g3FirstBattleArm(bool full, bool credits_expected, bool pinned_c1);
unsigned g3FirstBattleCalibrationMark(bool d2);
void g3FirstBattleCalibrationMetal(G3BattleC1Flight flight,uint64_t fence,bool gpu);
void g3FirstBattleCalibrationTransfer(void);
void g3FirstBattleDidSubmit(size_t);
void g3FirstBattleDidOpenMovie(const char *);
void g3FirstBattleDidFlip(bool,unsigned,unsigned);
bool g3FirstBattleRead(bool,uint64_t *);
void g3FirstBattlePause(void);
#endif
