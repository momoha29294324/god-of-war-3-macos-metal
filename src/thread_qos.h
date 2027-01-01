/* SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once
/* G3_THREAD_QOS="WorkerThread:utility;dm-encode:initiated" picks the scheduling
 * class of the threads whose name starts with each entry. First match wins. */
#include <pthread/qos.h>
#include <stdlib.h>
#include <string.h>

static inline qos_class_t g3_qos_class(const char *name,size_t n,qos_class_t fallback) {
    static const struct { const char *name; qos_class_t value; } known[]={
        {"interactive",QOS_CLASS_USER_INTERACTIVE},{"initiated",QOS_CLASS_USER_INITIATED},
        {"default",QOS_CLASS_DEFAULT},{"utility",QOS_CLASS_UTILITY},{"background",QOS_CLASS_BACKGROUND}};
    for (size_t i=0;i<sizeof(known)/sizeof(*known);++i)
        if (strlen(known[i].name)==n && !memcmp(known[i].name,name,n)) return known[i].value;
    return fallback;
}
static inline qos_class_t g3_thread_qos_from(const char *list,const char *thread,qos_class_t fallback) {
    while (list && *list) {
        const size_t whole=strcspn(list,";");
        const char *colon=memchr(list,':',whole);
        if (colon && colon>list && !strncmp(thread,list,(size_t)(colon-list)))
            return g3_qos_class(colon+1,whole-(size_t)(colon+1-list),fallback);
        list+=whole+(list[whole]==';');
    }
    return fallback;
}
static inline qos_class_t g3_thread_qos(const char *thread,qos_class_t fallback) {
    return g3_thread_qos_from(getenv("G3_THREAD_QOS"),thread,fallback);
}
