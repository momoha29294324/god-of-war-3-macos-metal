// SPDX-License-Identifier: GPL-2.0-or-later
#include "MobileLifecycle.h"
#if TARGET_OS_IOS || defined(G3_MOBILE_TEST)
#include "MobileLog.h"
#include <pthread.h>
#include <time.h>

static pthread_mutex_t lock=PTHREAD_MUTEX_INITIALIZER;
// Do not let asynchronous feedback need this mutex. UIKit transitions and
// actual queue enqueue share it; both acquire the state mutex second.
static pthread_mutex_t enqueue=PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed=PTHREAD_COND_INITIALIZER;
static G3MobileState state={.generation=1};
static uint64_t activeSince, elapsed;

// Critical sections only read/update clock and state. No GPU/AudioQueue or
// file I/O while holding the lock, especially on a UIKit scene callback.
bool g3_mobile_set_active(bool active) {
    pthread_mutex_lock(&enqueue);
    pthread_mutex_lock(&lock);
    bool didChange=state.active!=active;
    if (didChange) {
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
        if (active) {
            activeSince=now;
        } else {
            elapsed+=now-activeSince;
            ++state.generation;
        }
        state.active=active;
        if (active) pthread_cond_broadcast(&changed);
    }
    pthread_mutex_unlock(&lock);
    pthread_mutex_unlock(&enqueue);
    return didChange;
}

G3MobileState g3_mobile_state(void) {
    pthread_mutex_lock(&lock);
    G3MobileState result=state;
    pthread_mutex_unlock(&lock);
    return result;
}

uint64_t g3_mobile_active_ns(void) {
    pthread_mutex_lock(&lock);
    uint64_t result=elapsed;
    if (state.active) result+=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-activeSince;
    pthread_mutex_unlock(&lock);
    return result;
}

void g3_mobile_wait_active(void) {
    pthread_mutex_lock(&lock);
    while (!state.active) pthread_cond_wait(&changed,&lock);
    pthread_mutex_unlock(&lock);
}

bool g3_mobile_lock_gpu_commit(bool wait,uint64_t *generation) {
    for (;;) {
        pthread_mutex_lock(&enqueue);
        pthread_mutex_lock(&lock);
        if (state.active) {
            ++state.gpuPending;
            if (generation) *generation=state.generation;
            pthread_mutex_unlock(&lock);
            return true; // caller owns enqueue, not lock
        }
        pthread_mutex_unlock(&enqueue);
        if (!wait) {
            pthread_mutex_unlock(&lock);
            return false;
        }
        while (!state.active) pthread_cond_wait(&changed,&lock);
        pthread_mutex_unlock(&lock);
        // A pause between wake and admission can still reject this epoch.
    }
}

void g3_mobile_unlock_gpu_commit(void) {
    pthread_mutex_unlock(&enqueue);
}

void g3_mobile_end_gpu(void) {
    pthread_mutex_lock(&lock);
    bool drained=state.gpuPending && !--state.gpuPending && !state.active;
    uint64_t generation=state.generation;
    pthread_mutex_unlock(&lock);
    if (drained) g3_mobile_log("metal-drained generation=%llu",(unsigned long long)generation);
}

bool g3_mobile_presented(uint64_t generation, double presentedTime) {
    if (!(presentedTime>0)) return false; // Metal reports zero for dropped frames.
    pthread_mutex_lock(&lock);
    bool first=state.active && state.generation==generation && state.firstFrame!=generation;
    if (first) state.firstFrame=generation;
    pthread_mutex_unlock(&lock);
    if (first) g3_mobile_log("first-presented-frame generation=%llu",(unsigned long long)generation);
    return first;
}
#endif
