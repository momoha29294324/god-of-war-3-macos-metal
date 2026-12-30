// SPDX-License-Identifier: GPL-2.0-or-later
#include "PM4Worker.h"
#include <assert.h>
#include <stdatomic.h>
#include <stdint.h>

enum { Producers=4, Items=8192 };
static pthread_t consumer;
static atomic_uint seen[Producers];
typedef struct {
    G3PM4Item item;
    unsigned producer, sequence;
} TestJob;

static void mark(void *unused) {
    (void)unused;
    consumer=pthread_self();
}

static void checkThread(void *unused) {
    (void)unused;
    assert(pthread_equal(consumer,pthread_self()));
}

static void consume(void *opaque) {
    TestJob *job=opaque;
    checkThread(NULL);
    assert(atomic_fetch_add(&seen[job->producer],1)==job->sequence);
    free(job);
}

static void *produce(void *opaque) {
    unsigned producer=(unsigned)(uintptr_t)opaque;
    for (unsigned i=0;i<Items;++i) {
        TestJob *job=malloc(sizeof(*job));
        assert(job);
        job->producer=producer;
        job->sequence=i;
        g3PM4Post(&job->item,job,consume);
        if ((i&127)==127) {
            g3PM4Post(NULL,NULL,checkThread);
            assert(atomic_load(&seen[producer])==i+1);
        }
    }
    return NULL;
}

int main(void) {
    g3PM4Start(QOS_CLASS_USER_INITIATED);
    g3PM4Post(NULL,NULL,mark);
    assert(!pthread_equal(consumer,pthread_self()));
    pthread_t threads[Producers];
    for (uintptr_t i=0;i<Producers;i++)
        assert(!pthread_create(&threads[i],NULL,produce,(void *)i));
    for (unsigned i=0;i<Producers;i++) {
        assert(!pthread_join(threads[i],NULL));
        assert(atomic_load(&seen[i])==Items);
    }
    g3PM4Post(NULL,NULL,checkThread);
}
