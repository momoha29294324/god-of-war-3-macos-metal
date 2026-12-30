// SPDX-License-Identifier: GPL-2.0-or-later
#include "FirstBattleReplay.h"
#include "FirstBattleSchedule.h"
#include <string.h>
#include <strings.h>
#define SIZE(a) (sizeof(a)/sizeof((a)[0]))
void g3BattleInit(G3FirstBattle *s,bool credits_expected) {
    memset(s,0,sizeof(*s)); s->credits_expected=credits_expected; s->running=true; s->stage=1;
}
void g3BattleAbort(G3FirstBattle *s,const char *reason) {
    if (!s->running) return;
    s->failure=reason; s->running=false; s->pending=false; s->value=G3_BATTLE_NEUTRAL;
}
void g3BattleMovie(G3FirstBattle *s,bool credits) {
    if (credits) s->credits=true; else s->intro=true;
}
void g3BattleSubmit(G3FirstBattle *s,size_t bytes) {
    if (!s->running || s->anchor || s->frame<1900 || bytes<1000000) return;
    if (s->pending || s->stage!=5 || !s->intro || s->frame<s->applied+400 || s->frame>s->applied+1500) {
        g3BattleAbort(s,"unexpected-first-large-DCB"); return;
    }
    s->anchor=s->frame;
    s->skipped_prelude=SIZE(g3_prelude)-s->prelude;
}
static void issue(G3FirstBattle *s,G3BattleCommand c,unsigned due) {
    if (s->pending) { g3BattleAbort(s,"previous-input-unacknowledged"); return; }
    s->due=due; s->end=s->frame+c.hold; s->pending=true;
    s->value=c.buttons | (uint64_t)c.x<<32 | (uint64_t)c.y<<40 | UINT64_C(0x8080000000000000);
}
void g3BattleFlip(G3FirstBattle *s,bool rendered,unsigned w,unsigned h,uint64_t now) {
    if (!s->running) return;
    ++s->frame;
    if (s->pending && s->frame>=s->end) {g3BattleAbort(s,"guest-did-not-read-pad"); return;}
    if (s->frame>=s->end) s->value=G3_BATTLE_NEUTRAL;
    if ((!s->anchor && s->frame>6000) || (!s->read_seen && s->frame>1100)) {
        g3BattleAbort(s,"startup-or-anchor-timeout"); return;
    }
    if (!s->read_seen) return;
    if (s->stage<5) {
        G3BattleCommand c=g3_intro[s->stage-1];
        unsigned due=s->stage==1 ? c.when : s->applied+c.when;
        bool gate=(s->stage!=2 || !s->credits_expected || s->credits || s->credits_skipped) &&
                  (s->stage!=4 || s->intro);
        if (!s->pending && s->frame>=due && gate) {
            if (s->frame!=due) {g3BattleAbort(s,"intro-signature-after-deadline"); return;}
            issue(s,c,due);
        }
        if (!s->pending && s->frame>due+30) g3BattleAbort(s,"intro-signature-absent");
        return;
    }
    if (!s->anchor) {
        if (s->prelude<SIZE(g3_prelude) && s->frame==s->applied+g3_prelude[s->prelude].when) {
            issue(s,g3_prelude[s->prelude],s->frame); s->prelude++;
        }
        return;
    }
    unsigned offset=s->frame-s->anchor;
    if (s->index<SIZE(g3_battle) && offset==g3_battle[s->index].when)
        issue(s,g3_battle[s->index++],s->frame);
    if (!s->running) return;
    if (offset==G3_BATTLE_MEASURE_FROM) s->window_begin=now;
    if (offset>G3_BATTLE_MEASURE_FROM && offset<=G3_BATTLE_MEASURE_TO && rendered) {
        uint64_t prev=s->last_draw ? s->last_draw : s->window_begin;
        if (now<=prev) {g3BattleAbort(s,"invalid-clock"); return;}
        if (now-prev>s->max_gap) s->max_gap=now-prev;
        if (w!=1280 || h!=720) {g3BattleAbort(s,"not-720p-videoout"); return;}
        if (!s->first_draw) s->first_draw=now;
        if (s->last_draw && now>s->last_draw && s->samples<SIZE(s->ms))
            s->ms[s->samples++]=(uint32_t)((now-s->last_draw+5000)/10000); // .01 ms
        s->draw_count++; s->last_draw=now;
    }
    if (offset==G3_BATTLE_MEASURE_TO) {
        s->window_end=now;
        if (now<s->last_draw || now<=s->window_begin) {g3BattleAbort(s,"invalid-window"); return;}
        if (s->last_draw && now-s->last_draw>s->max_gap) s->max_gap=now-s->last_draw;
        if (s->pending || s->battle_ack!=SIZE(g3_battle) || s->samples<2)
            g3BattleAbort(s,"incomplete-acks-or-measurement");
        else {s->done=true; s->running=false; s->value=G3_BATTLE_NEUTRAL;}
    }
}
bool g3BattlePad(G3FirstBattle *s,bool external,uint64_t *value) {
    if (!s->running) return false;
    s->read_seen=true;
    if (external && (s->anchor || s->stage>1 || s->pending)) {
        g3BattleAbort(s,"user-input"); return false;
    }
    if (external) {g3BattleAbort(s,"onboarding-input"); return false;}
    if (s->pending) {
        s->pending=false;
        if (s->anchor) s->battle_ack++;
        else if (s->stage==5) s->pre_ack++;
        else {
            s->applied=s->frame;
            if (s->stage==2 && s->credits_expected && !s->credits_skipped) s->credits_skipped=true;
            else {s->intro_ack++; s->stage++;}
        }
    }
    *value=s->value ? s->value : G3_BATTLE_NEUTRAL;
    return true;
}

#ifdef G3_IOS_FIRST_BATTLE
#include <pthread.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <time.h>
#include "MobileLog.h"
static pthread_mutex_t battle_lock=PTHREAD_MUTEX_INITIALIZER;
static G3FirstBattle battle;
static bool reported;
static _Atomic bool calibrating;
static G3BattleC1 c1;
static unsigned c1Output;

static void c1Report(void) {
    bool verified=g3C1Verified(&c1);
    if (!verified && c1Output<=6000 && (!c1.candidate || c1Output<=c1.candidate+120)) return;
    g3_mobile_log("first-battle-c1 status=%s intro=%u skip=%u candidate=%u candidate_bytes=%llu volume=%u volume_fence=%llu volume_commit=%u volume_gpu=%u bound_transfer=%u d2=%u d2_fence=%llu d2_commit=%u d2_gpu=%u observe_only=1",
        verified ? "confirmed" : "inconclusive",c1.intro,c1.skip,c1.candidate,
        (unsigned long long)c1.candidateBytes,c1.volumeFlip,(unsigned long long)c1.volumeFence,
        c1.volumeCommit,c1.volumeGPU,c1.transfer,c1.d2Flip,(unsigned long long)c1.d2Fence,c1.d2Commit,c1.d2GPU);
    atomic_store(&calibrating,false);
    g3_mobile_log_flush();
}

unsigned g3FirstBattleCalibrationMark(bool d2) {
    if (!atomic_load(&calibrating)) return 0;
    pthread_mutex_lock(&battle_lock);
    unsigned n=0;
    if (calibrating && c1.intro && (d2 ? c1.candidate && !c1.d2Fence : !c1.volumeFence))
        n=c1Output;
    pthread_mutex_unlock(&battle_lock);
    return n;
}
void g3FirstBattleCalibrationMetal(G3BattleC1Flight flight,uint64_t fence,bool gpu) {
    if ((!flight.volumeFlip && !flight.d2Flip) || !atomic_load(&calibrating)) return;
    pthread_mutex_lock(&battle_lock);
    if (calibrating) {
        g3C1Record(&c1,flight,fence,gpu);
        c1Report();
    }
    pthread_mutex_unlock(&battle_lock);
}
void g3FirstBattleCalibrationTransfer(void) {
    if (!atomic_load(&calibrating)) return;
    pthread_mutex_lock(&battle_lock);
    if (calibrating && c1.intro && !c1.transfer) {
        c1.transfer=c1Output;
        c1Report();
    }
    pthread_mutex_unlock(&battle_lock);
}
static int compare_ms(const void *a,const void *b) {
    const uint32_t x=*(const uint32_t *)a,y=*(const uint32_t *)b;
    return (x>y)-(x<y);
}
static void report(void) {
    if (reported || (!battle.done && !battle.failure)) return;
    reported=true;
    if (battle.failure)
        g3_mobile_log("first-battle-abort reason=%s flip=%u stage=%u anchor=%u",battle.failure,battle.frame,battle.stage,battle.anchor);
    else {
        unsigned n=battle.samples;
        qsort(battle.ms,n,sizeof(uint32_t),compare_ms);
        g3_mobile_log("first-battle-result target=1280x720 anchor=%u drawn=%u interval_count=%u window_ns=%llu max_gap_ns=%llu p50_001ms=%u p95_001ms=%u p99_001ms=%u introAck=%u preludeAck=%u preludeSkipped=%u battleAck=%u generated=0 nominal_anchor_only=1",
                      battle.anchor,battle.draw_count,n,(unsigned long long)(battle.window_end-battle.window_begin),(unsigned long long)battle.max_gap,
                      battle.ms[(n*50+99)/100-1],battle.ms[(n*95+99)/100-1],battle.ms[(n*99+99)/100-1],
                      battle.intro_ack,battle.pre_ack,battle.skipped_prelude,battle.battle_ack);
    }
    g3_mobile_log_flush();
}
void g3FirstBattleArm(bool full,bool credits_expected,bool pinned_c1) {
    pthread_mutex_lock(&battle_lock);
    if (!battle.stage) {
        g3BattleInit(&battle,credits_expected);
        atomic_store(&calibrating,pinned_c1);
        if (pinned_c1) g3_mobile_log("first-battle-c1 armed=1 observe_only=1");
        g3_mobile_log("G3_IOS_FIRST_BATTLE_DIAGNOSTIC_V1 first-battle-arm fresh-save=1 full=%u pad=fixed-diagnostic credits_in_index=%u signature=intro/large-dcb",full,credits_expected);
    }
    pthread_mutex_unlock(&battle_lock);
}
void g3FirstBattleDidSubmit(size_t bytes) {
    if (bytes<1000000) return;
    pthread_mutex_lock(&battle_lock);
    if (calibrating && g3C1Candidate(&c1,c1Output,bytes))
        g3_mobile_log("first-battle-c1 candidate=%u bytes=%zu",c1.candidate,bytes);
    const unsigned was=battle.anchor;
    g3BattleSubmit(&battle,bytes);
    if (!was && battle.anchor)
        g3_mobile_log("first-battle-anchor output_ordinal=%u bytes=%zu after_intro=%u",battle.anchor,bytes,battle.anchor-battle.applied);
    report();
    pthread_mutex_unlock(&battle_lock);
}
void g3FirstBattleDidOpenMovie(const char *guest) {
    const char *base=strrchr(guest,'/');
    base=base ? base+1 : guest;
    bool credits=!strcasecmp(base,"OPENINGCREDITS.BSF"), intro=!strcasecmp(base,"OPENINGINT.BSF");
    if (!credits && !intro) return;
    pthread_mutex_lock(&battle_lock);
    if (calibrating && intro && !c1.intro) c1.intro=c1Output;
    if (battle.running && !(credits ? battle.credits : battle.intro)) {
        g3BattleMovie(&battle,credits);
        g3_mobile_log("first-battle-movie name=%s output_ordinal=%u stage=%u",
                      credits ? "OPENINGCREDITS" : "OPENINGINT",battle.frame,battle.stage);
    }
    pthread_mutex_unlock(&battle_lock);
}
void g3FirstBattleDidFlip(bool rendered,unsigned w,unsigned h) {
    pthread_mutex_lock(&battle_lock);
    if (calibrating) { ++c1Output; c1Report(); }
    g3BattleFlip(&battle,rendered,w,h,battle.running ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW) : 0);
    report();
    pthread_mutex_unlock(&battle_lock);
}
bool g3FirstBattleRead(bool external,uint64_t *value) {
    pthread_mutex_lock(&battle_lock);
    bool pend=battle.pending;
    const unsigned offset=battle.frame, target=battle.due;
    const bool okay=g3BattlePad(&battle,external,value);
    if (calibrating && pend && okay && battle.stage==5 && battle.intro_ack==4 && !c1.skip)
        c1.skip=c1Output;
    if (pend && okay) g3_mobile_log("first-battle-pad-ack output_ordinal=%u target=%u buttons=%x",offset,target,(unsigned)*value);
    report();
    pthread_mutex_unlock(&battle_lock);
    return okay;
}
void g3FirstBattlePause(void) {
    pthread_mutex_lock(&battle_lock);
    if (atomic_exchange(&calibrating,false))
        g3_mobile_log("first-battle-c1 status=inconclusive reason=scene-inactive observe_only=1");
    g3BattleAbort(&battle,"scene-inactive");
    report();
    pthread_mutex_unlock(&battle_lock);
}
#endif
