// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <pthread.h>
#include <stdbool.h>
#include <time.h>

// Diagnostic-only recovered lifecycle. The normal dispatcher does not use it.
typedef struct {
    pthread_mutex_t lock;
    pthread_cond_t done;
    bool consumed, stopped, active;
} G3RecoveryDrain;
#define G3_RECOVERY_DRAIN_INIT {PTHREAD_MUTEX_INITIALIZER,PTHREAD_COND_INITIALIZER,false,false,false}
static inline bool g3RecoveryBegin(G3RecoveryDrain *s) {
    pthread_mutex_lock(&s->lock);
    bool ok=!s->stopped && !s->consumed;
    if(ok) s->consumed=s->active=true;
    pthread_mutex_unlock(&s->lock);
    return ok;
}
static inline void g3RecoveryFinish(G3RecoveryDrain *s) {
    pthread_mutex_lock(&s->lock);
    s->active=false;pthread_cond_broadcast(&s->done);
    pthread_mutex_unlock(&s->lock);
}
static inline bool g3RecoveryStop(G3RecoveryDrain *s,long seconds) {
    pthread_mutex_lock(&s->lock);
    s->stopped=true;
    if(s->active) {
        struct timespec limit;
        if(!clock_gettime(CLOCK_REALTIME,&limit)) {
            limit.tv_sec+=seconds;
            while(s->active && !pthread_cond_timedwait(&s->done,&s->lock,&limit)) {}
        }
    }
    bool ok=!s->active;
    pthread_mutex_unlock(&s->lock);
    return ok;
}
