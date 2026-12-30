// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/FirstBattleReplay.h"
#include <assert.h>
#include <string.h>

static void tick(G3FirstBattle *s,bool rendered,unsigned w,bool read_pad) {
    uint64_t pad=0;
    g3BattleFlip(s,rendered,w,720,(uint64_t)(1+s->frame)*33333333);
    if (read_pad) assert(g3BattlePad(s,false,&pad) || s->done || s->failure);
}
static void open_to_anchor(G3FirstBattle *s,bool full) {
    g3BattleInit(s,full);
    for (unsigned i=0;i<5000 && !s->anchor && !s->failure;i++) {
        if (full && s->stage==2) g3BattleMovie(s,true);
        if (s->stage==4) g3BattleMovie(s,false);
        tick(s,true,1280,true);
        if (s->stage==5 && s->frame==s->applied+954) g3BattleSubmit(s,1000000);
    }
    assert(s->anchor && s->running && s->intro_ack==4 && s->pre_ack==2);
}
int main(void) {
    G3FirstBattle s;
    for (unsigned full=0;full<2;full++) {
        open_to_anchor(&s,full);
        for (unsigned i=1;i<=1380;i++) tick(&s,i%2,1280,true);
        assert(s.done && !s.failure && s.battle_ack==38 && s.draw_count==360 && s.samples==359);
        assert(s.ms[0]==6667 && !s.running && s.value==G3_BATTLE_NEUTRAL);
    }
    // A burst of new draws followed by 700 unchanged outputs still consumes
    // the whole measurement window and reports the final no-draw gap.
    open_to_anchor(&s,false);
    for (unsigned i=1;i<=1380;i++) tick(&s,i>=666 && i<=675,1280,true);
    assert(s.done && s.draw_count==10 && s.window_end-s.window_begin==720*UINT64_C(33333333));
    assert(s.max_gap==705*UINT64_C(33333333));
    g3BattleInit(&s,false);
    while (s.running) tick(&s,true,1280,true);
    assert(!strcmp(s.failure,"intro-signature-absent") && s.intro_ack==3 && !s.credits);
    g3BattleInit(&s,true);
    while (s.running) tick(&s,true,1280,true);
    assert(!strcmp(s.failure,"intro-signature-absent") && s.intro_ack==1 && !s.credits);
    g3BattleInit(&s,false);
    while (s.running) tick(&s,true,1280,false);
    assert(!strcmp(s.failure,"startup-or-anchor-timeout") && !s.intro_ack);
    open_to_anchor(&s,false);
    while (s.running) tick(&s,true,960,true);
    assert(!strcmp(s.failure,"not-720p-videoout"));
    open_to_anchor(&s,false);
    uint64_t pad;
    assert(!g3BattlePad(&s,true,&pad) && !strcmp(s.failure,"user-input"));
    open_to_anchor(&s,false);
    while (s.running) tick(&s,true,1280,false);
    assert(!strcmp(s.failure,"guest-did-not-read-pad"));
    return 0;
}
