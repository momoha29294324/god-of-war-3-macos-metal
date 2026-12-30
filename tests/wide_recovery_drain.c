// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/WideRecoveryDrain.h"
#include <assert.h>
static void *complete(void *opaque) {
    struct timespec delay={.tv_nsec=10000000};
    nanosleep(&delay,NULL);
    g3RecoveryFinish(opaque);
    return NULL;
}
int main(void) {
    G3RecoveryDrain stopped=G3_RECOVERY_DRAIN_INIT;
    assert(g3RecoveryStop(&stopped,1) && !g3RecoveryBegin(&stopped));
    G3RecoveryDrain inflight=G3_RECOVERY_DRAIN_INIT;
    assert(g3RecoveryBegin(&inflight) && !g3RecoveryBegin(&inflight));
    pthread_t worker;
    assert(!pthread_create(&worker,NULL,complete,&inflight));
    assert(g3RecoveryStop(&inflight,1));
    assert(!pthread_join(worker,NULL) && !g3RecoveryBegin(&inflight));
    G3RecoveryDrain timeout=G3_RECOVERY_DRAIN_INIT;
    assert(g3RecoveryBegin(&timeout) && !g3RecoveryStop(&timeout,0));
    g3RecoveryFinish(&timeout);
    assert(!g3RecoveryBegin(&timeout));
}
