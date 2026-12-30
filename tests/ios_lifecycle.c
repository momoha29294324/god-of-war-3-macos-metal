// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/MobileLifecycle.h"
#include "../packaging/ios/MobileLog.h"
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

static _Atomic bool entered, holding;
static uint64_t ticket;
static void slice(void) { struct timespec t={0,2000000}; nanosleep(&t,NULL); }
static bool admit_and_enqueue(bool wait,uint64_t *generation) {
    if (!g3_mobile_lock_gpu_commit(wait,generation)) return false;
    g3_mobile_unlock_gpu_commit();
    return true;
}
static _Atomic bool pauseEntered, pauseDone;
static void *pauser(void *unused) {
    (void)unused;
    pauseEntered=true;
    assert(g3_mobile_set_active(false));
    pauseDone=true;
    return NULL;
}
static void *producer(void *unused) {
    (void)unused;
    entered=true;
    assert(admit_and_enqueue(true,&ticket));
    holding=true;
    return NULL;
}

int main(int argc,char **argv) {
    assert(argc==2 && g3_mobile_log_start(argv[1]));
    assert(!g3_mobile_state().active && !admit_and_enqueue(false,NULL));
    assert(g3_mobile_set_active(true) && !g3_mobile_set_active(true));
    uint64_t first;
    assert(admit_and_enqueue(false,&first));
    assert(g3_mobile_state().gpuPending==1);
    assert(g3_mobile_set_active(false) && !g3_mobile_set_active(false));
    assert(!admit_and_enqueue(false,NULL) && g3_mobile_state().gpuPending==1);
    uint64_t frozen=g3_mobile_active_ns();
    pthread_t thread;
    assert(!pthread_create(&thread,NULL,producer,NULL));
    for (unsigned i=0;i<500 && !entered;++i) slice();
    assert(entered);
    slice();
    assert(!holding && frozen==g3_mobile_active_ns());
    g3_mobile_end_gpu(); // old feedback drains only its own ticket
    assert(!g3_mobile_state().gpuPending && !holding);
    assert(!g3_mobile_presented(first,1.0)); // inactive
    assert(!g3_mobile_state().firstFrame);
    assert(g3_mobile_set_active(true));
    assert(!pthread_join(thread,NULL));
    assert(holding && ticket!=first && g3_mobile_state().gpuPending==1);
    assert(!g3_mobile_presented(first,1.1)); // stale scene
    assert(!g3_mobile_presented(ticket,0.0)); // dropped first drawable
    assert(!g3_mobile_state().firstFrame);
    assert(g3_mobile_presented(ticket,1.2));
    assert(!g3_mobile_presented(ticket,1.3));
    assert(g3_mobile_state().firstFrame==ticket);
    assert(g3_mobile_set_active(false));
    g3_mobile_end_gpu();
    assert(g3_mobile_set_active(true));
    uint64_t next;
    assert(admit_and_enqueue(false,&next) && next!=ticket);
    assert(!g3_mobile_presented(ticket,1.4));
    assert(g3_mobile_state().firstFrame==ticket);
    assert(g3_mobile_presented(next,1.5));
    assert(g3_mobile_state().firstFrame==next);
    g3_mobile_end_gpu();
    assert(!g3_mobile_state().gpuPending);

    // Close the actual enqueue boundary, not just the preparation ticket.
    // Feedback uses a different lock and is legal while enqueue is held.
    assert(g3_mobile_lock_gpu_commit(false,NULL));
    pthread_t pauseThread;
    assert(!pthread_create(&pauseThread,NULL,pauser,NULL));
    for (unsigned i=0;i<500 && !pauseEntered;++i) slice();
    assert(pauseEntered);
    slice();
    assert(!pauseDone && g3_mobile_state().active);
    g3_mobile_end_gpu();
    assert(!g3_mobile_state().gpuPending && !pauseDone);
    g3_mobile_unlock_gpu_commit();
    assert(!pthread_join(pauseThread,NULL) && pauseDone && !g3_mobile_state().active);
    assert(!admit_and_enqueue(false,NULL));
    g3_mobile_log("sanitized %s","line\nline\rline\tline");
    char message[380]; memset(message,'x',sizeof(message)-1); message[sizeof(message)-1]=0;
    if (strstr(argv[1],"long-session")) {
        for (int i=0;i<1800;++i) g3_mobile_log("sample %d %s",i,message);
        assert(g3_mobile_log_start(argv[1]));
        g3_mobile_log("last-entry");
    }
    return 0;
}
