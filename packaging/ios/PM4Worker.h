// SPDX-License-Identifier: GPL-2.0-or-later
// One serial consumer for the lifetime of the graphics ring. Never block the
// guest on normal work: the job may be waiting for a flip from that thread.
#pragma once
#include <pthread.h>
#include <pthread/qos.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct G3PM4Item {
    struct G3PM4Item *next;
    void (*run)(void *);
    void *context;
    bool *completed;
} G3PM4Item;

static struct {
    pthread_mutex_t lock;
    pthread_cond_t ready, retired;
    G3PM4Item *head, *tail;
} g3PM4 = {
    .lock=PTHREAD_MUTEX_INITIALIZER,
    .ready=PTHREAD_COND_INITIALIZER,
    .retired=PTHREAD_COND_INITIALIZER
};

static void g3PM4Check(int error) {
    if (!error) return;
    fprintf(stderr,"PM4 worker pthread error %d\n",error);
    abort();
}

static void *g3PM4Main(void *unused) {
    (void)unused;
    g3PM4Check(pthread_setname_np("g3-pm4"));
    g3PM4Check(pthread_mutex_lock(&g3PM4.lock));
    for (;;) {
        while (!g3PM4.head)
            g3PM4Check(pthread_cond_wait(&g3PM4.ready,&g3PM4.lock));
        // The callback frees an asynchronous submission, including its node.
        const G3PM4Item item=*g3PM4.head;
        g3PM4.head=item.next;
        if (!item.next) g3PM4.tail=NULL;
        g3PM4Check(pthread_mutex_unlock(&g3PM4.lock));
        item.run(item.context);
        g3PM4Check(pthread_mutex_lock(&g3PM4.lock));
        if (item.completed) {
            *item.completed=true;
            g3PM4Check(pthread_cond_broadcast(&g3PM4.retired));
        }
    }
}

static void g3PM4Start(qos_class_t qos) {
    pthread_attr_t attr;
    pthread_t thread;
    g3PM4Check(pthread_attr_init(&attr));
    g3PM4Check(pthread_attr_setdetachstate(&attr,PTHREAD_CREATE_DETACHED));
    g3PM4Check(pthread_attr_setstacksize(&attr,2u<<20));
    g3PM4Check(pthread_attr_set_qos_class_np(&attr,qos,0));
    g3PM4Check(pthread_create(&thread,&attr,g3PM4Main,NULL));
    g3PM4Check(pthread_attr_destroy(&attr));
}

// A synchronous boundary owns its node on the caller's stack. An async
// submission embeds it in the command snapshot until the callback runs.
static void g3PM4Post(G3PM4Item *node,void *context,void (*run)(void *)) {
    bool completed=false;
    G3PM4Item boundary;
    const bool wait=node==NULL;
    if (wait) node=&boundary;
    *node=(G3PM4Item){.run=run,.context=context,.completed=wait ? &completed : NULL};
    g3PM4Check(pthread_mutex_lock(&g3PM4.lock));
    if (g3PM4.tail) g3PM4.tail->next=node;
    else g3PM4.head=node;
    g3PM4.tail=node;
    if (g3PM4.head==node) g3PM4Check(pthread_cond_signal(&g3PM4.ready));
    while (wait && !completed)
        g3PM4Check(pthread_cond_wait(&g3PM4.retired,&g3PM4.lock));
    g3PM4Check(pthread_mutex_unlock(&g3PM4.lock));
}
