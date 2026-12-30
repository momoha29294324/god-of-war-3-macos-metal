// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <mach/mach.h>
#include <mach/mach_time.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>

// Only the dedicated game mixer has a periodic workload. AudioOut can also
// be called from a general-purpose guest thread, which must retain its QoS.
static inline int g3AudioDriverThread(void) {
    char name[64];
    return !pthread_getname_np(pthread_self(),name,sizeof name) && !strcmp(name,"brbDriver");
}

static inline kern_return_t g3AudioDeadline(uint64_t period,uint64_t *actualBudget) {
    mach_timebase_info_data_t tb;
    kern_return_t status=mach_timebase_info(&tb);
    if(status!=KERN_SUCCESS) return status;
    thread_time_constraint_policy_data_t policy={
        .period=(uint32_t)(period*tb.denom/tb.numer),
        .computation=(uint32_t)(2500000ull*tb.denom/tb.numer),
        .constraint=(uint32_t)(period*tb.denom/tb.numer),
        .preemptible=TRUE
    };
    thread_t thread=pthread_mach_thread_np(pthread_self());
    mach_msg_type_number_t count=THREAD_TIME_CONSTRAINT_POLICY_COUNT;
    status=thread_policy_set(thread,THREAD_TIME_CONSTRAINT_POLICY,(thread_policy_t)&policy,count);
    if(status!=KERN_SUCCESS) return status;
    boolean_t defaults=FALSE;
    status=thread_policy_get(thread,THREAD_TIME_CONSTRAINT_POLICY,(thread_policy_t)&policy,&count,&defaults);
    if(status!=KERN_SUCCESS) return status;
    if(defaults) return KERN_FAILURE;
    *actualBudget=(uint64_t)policy.computation*tb.numer/tb.denom;
    return KERN_SUCCESS;
}
