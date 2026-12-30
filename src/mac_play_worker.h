/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
#include <pthread.h>
#include <pthread/qos.h>
#include <string.h>

/* Leave two of the five job workers at their inherited QoS. Lowering all
 * five frees the encoder but delays the next guest submission in combat.
 * See docs/metal4-battle-ab.md. Darwin still chooses the cores. */
static inline int mac_play_utility_worker(const char *name) {
    static const char prefix[]="WorkerThread";
    const size_t n=sizeof(prefix)-1;
    return !strncmp(name,prefix,n) && name[n]>='0' && name[n]<='2' && !name[n+1];
}

static inline int mac_play_worker_attr(pthread_attr_t *attr,int fast_cores) {
    if (fast_cores!=4) return 0;
    return pthread_attr_set_qos_class_np(attr,QOS_CLASS_UTILITY,0);
}
