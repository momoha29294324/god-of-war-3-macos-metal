// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the real stop and kqueue code without a game or GPU.
#define G3_TEST_EOP_ORDER 1
#define GOW3_HOST_COMPONENT_TEST 1
#define GOW3_IOS 1
#include "packaging/ios/Bootstrap.c"
#include <stdatomic.h>
#include <sys/event.h>

static int test_kevent(int, const struct kevent *, int, struct kevent *, int, const struct timespec *);
#define kevent(...) test_kevent(__VA_ARGS__)
#include "packaging/ios/Events.c"
#undef kevent

static _Atomic int pause_next_wait, pause_delivered;
static _Atomic int fail_next_wake;
static dispatch_semaphore_t about_to_wait, allow_wait, done;

// Pause exactly between registering the waiter and entering the kernel.
// Triggering the real kqueue remains unmodified.
static int test_kevent(int fd,const struct kevent *changes,int nchanges,
                       struct kevent *events,int nevents,const struct timespec *timeout) {
    if (nchanges && changes[0].ident==UINTPTR_MAX && (changes[0].fflags&NOTE_TRIGGER) &&
        atomic_exchange(&fail_next_wake,0)) { errno=EIO; return -1; }
    if (!nchanges && nevents && atomic_exchange(&pause_next_wait,0)) {
        dispatch_semaphore_signal(about_to_wait);
        if (dispatch_semaphore_wait(allow_wait,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))) _Exit(3);
    }
    int n=kevent(fd,changes,nchanges,events,nevents,timeout);
    if (n>0 && !nchanges && nevents && atomic_exchange(&pause_delivered,0)) {
        dispatch_semaphore_signal(about_to_wait);
        if (dispatch_semaphore_wait(allow_wait,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))) _Exit(3);
    }
    return n;
}

_Noreturn void gow3_ios_end_worker(void) { pthread_exit(NULL); }
uint64_t runtime_read_tsc(void) { return 17; }
uintptr_t runtime_lookup(const RuntimeExport *table,size_t count,const char *nid) {
    (void)table; (void)count; (void)nid; return 0;
}

#define CHECK(expr) do { \
    if (!(expr)) { fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); return 0; } \
} while (0)

typedef struct { int64_t q; int32_t result; int received; Event event; uint64_t job; } Waiter;

static void *waiter(void *arg) {
    Waiter *w=arg;
    w->event.id=0x12345678;
    w->received=-1;
    w->result=wait_events(w->q,&w->event,1,&w->received,NULL);
    w->job=g3TakeWaitedEop().job;
    dispatch_semaphore_signal(done);
    return NULL;
}

static int waiters_count(int64_t name,int expected) {
    uint64_t deadline=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)+5*NSEC_PER_SEC;
    while (clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)<deadline) {
        pthread_mutex_lock(&guard);
        struct Queue *q=find(name);
        int n=q ? q->waiters : -1;
        pthread_mutex_unlock(&guard);
        if (n==expected) return 1;
        usleep(1000);
    }
    return 0;
}

static int cancelled(Waiter *w) {
    return w->result==ERROR(EINTR) && w->received==0 && w->event.id==0x12345678;
}

static int normal_events(void) {
    g3ConfigureEopTrace(true);
    g3ConfigureEopTrace(false); /* second renderer cannot change an active session */
    int64_t q;
    CHECK(!create_queue(&q,"normal"));
    CHECK(!add_graphics(q,0x40,(void *)8));
    uint32_t now=0;
    Event event;
    int count;
    CHECK(wait_events(q,&event,1,&count,&now)==ERROR(ETIMEDOUT) && count==0);
    g3BindObservedSlot(1); g3NoteObservedSlot(1,71);
    G3ObservedWriter w=g3CaptureObserved(71);
    CHECK(g3MatchObserved(w,1) && !g3MatchObserved(w,0));
    g3EopPublishingWriter(w);
    gow3_ios_eop();
    CHECK(!wait_events(q,&event,1,&count,&now));
    CHECK(count==1 && event.id==0x40 && event.filter==GRAPHICS && event.user==(void *)8);
    CHECK(!event.fflags && event.data==0x40 && g3TakeWaitedEop().job==71 && !g3TakeWaitedEop().job);
    g3NoteObservedSlot(1,72); CHECK(!g3MatchObserved(w,1));
    g3BindObservedSlot(0); g3NoteObservedSlot(0,72);
    CHECK(g3CaptureObserved(72).slot==16);
    g3BindObservedSlot(1); CHECK(!g3MatchObserved(w,1));
    g3EopPublishingWriter((G3ObservedWriter){.job=72}); gow3_ios_eop();
    g3EopPublishingWriter((G3ObservedWriter){.job=73}); gow3_ios_eop();
    CHECK(!wait_events(q,&event,1,&count,&now) && !g3TakeWaitedEop().job);
    g3EopPublishingWriter((G3ObservedWriter){.job=74}); gow3_ios_eop();
    CHECK(!wait_events(q,&event,1,&count,&now) && g3TakeWaitedEop().job==74);
    g3EopPublishingWriter((G3ObservedWriter){.job=75}); gow3_ios_eop();
    CHECK(!remove_graphics(q,0x40) && !add_graphics(q,0x40,(void *)9));
    g3EopPublishingWriter((G3ObservedWriter){.job=76}); gow3_ios_eop();
    CHECK(!wait_events(q,&event,1,&count,&now) && event.user==(void *)9 && g3TakeWaitedEop().job==76);
    g3EopPublishingWriter((G3ObservedWriter){.job=77}); gow3_ios_eop();
    CHECK(!wait_events(q,&event,1,&count,&now));
    CHECK(wait_events(q,&event,1,&count,&now)==ERROR(ETIMEDOUT) && !g3TakeWaitedEop().job);
    // An event already copied out of kqueue must not acquire the next trigger's writer.
    g3EopPublishingWriter((G3ObservedWriter){.job=78}); gow3_ios_eop();
    atomic_store(&pause_delivered,1);
    Waiter delayed={.q=q}; pthread_t peer;
    CHECK(!pthread_create(&peer,NULL,waiter,&delayed));
    CHECK(!dispatch_semaphore_wait(about_to_wait,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    g3EopPublishingWriter((G3ObservedWriter){.job=79}); gow3_ios_eop();
    dispatch_semaphore_signal(allow_wait);
    CHECK(!pthread_join(peer,NULL) && !delayed.result && !delayed.job);
    CHECK(!wait_events(q,&event,1,&count,&now) && g3TakeWaitedEop().job==79);
    // Consuming the immutable old writer cannot erase a later pending game draw.
    _Atomic(unsigned) bits=0; g3BindObservedSlot(3); g3MarkObservedSlot(3,90,&bits);
    G3ObservedWriter frame=g3CaptureObserved(90); frame.snapshot=10;
    g3MarkObservedSlot(3,91,&bits);
    CHECK(g3CountObservedFlip(3,frame,&bits) && atomic_load(&bits)==8);
    CHECK(!g3CountObservedFlip(3,frame,&bits) && atomic_load(&bits)==8);
    CHECK(g3CountObservedFlip(3,(G3ObservedWriter){0},&bits) && !atomic_load(&bits));
    CHECK(!g3CountObservedFlip(3,frame,&bits));
    uint32_t short_wait=20000;
    uint64_t start=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
    CHECK(wait_events(q,&event,1,&count,&short_wait)==ERROR(ETIMEDOUT));
    uint64_t elapsed=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)-start;
    CHECK(elapsed>=5000000ull && elapsed<2000000000ull);
    CHECK(!delete_queue(q));
    return 1;
}

static int already_stopped(void) {
    int64_t q,second;
    CHECK(!create_queue(&q,"before"));
    gow3_ios_post_stop("first reason");
    gow3_ios_post_stop("later reason");
    CHECK(gow3_ios_stopping() && !strcmp(worker_stop,"first reason"));
    Waiter w={.q=q};
    waiter(&w);
    CHECK(cancelled(&w));
    CHECK(!create_queue(&second,"created after stop"));
    Waiter after={.q=second};
    waiter(&after);
    CHECK(cancelled(&after));
    CHECK(waiters_count(q,0));
    CHECK(!delete_queue(q) && !delete_queue(second));
    return 1;
}

static int transition(int mode) {
    int64_t q;
    CHECK(!create_queue(&q,"transition"));
    Waiter w={.q=q};
    pthread_t thread;
    atomic_store(&pause_next_wait,1);
    CHECK(!pthread_create(&thread,NULL,waiter,&w));
    CHECK(!dispatch_semaphore_wait(about_to_wait,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    CHECK(waiters_count(q,1));
    if (mode==1) CHECK(!delete_queue(q));
    if (mode==2) atomic_store(&fail_next_wake,1);
    gow3_ios_post_stop("transition stop");
    CHECK(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,20*NSEC_PER_MSEC))!=0);
    dispatch_semaphore_signal(allow_wait);
    CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    CHECK(!pthread_join(thread,NULL) && cancelled(&w));
    if (mode==2) CHECK(!atomic_load(&fail_next_wake));
    if (mode!=1) CHECK(!delete_queue(q));
    else {
        pthread_mutex_lock(&guard);
        int exists=find(q)!=NULL;
        pthread_mutex_unlock(&guard);
        CHECK(!exists);
    }
    return 1;
}

static int blocked_workers(void) {
    enum { Threads=24 };
    int64_t a,b;
    CHECK(!create_queue(&a,"first") && !create_queue(&b,"second"));
    Waiter w[Threads]={0};
    pthread_t threads[Threads];
    for (int i=0;i<Threads;i++) {
        w[i].q=i%2 ? a : b;
        CHECK(!pthread_create(&threads[i],NULL,waiter,&w[i]));
    }
    CHECK(waiters_count(a,Threads/2) && waiters_count(b,Threads/2));
    usleep(50000); // these waiters also exercise threads already inside kevent
    gow3_ios_post_stop("blocked stop");
    for (int i=0;i<Threads;i++)
        CHECK(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
    for (int i=0;i<Threads;i++) CHECK(!pthread_join(threads[i],NULL) && cancelled(&w[i]));
    CHECK(waiters_count(a,0) && waiters_count(b,0));
    CHECK(!delete_queue(a) && !delete_queue(b));
    return 1;
}

static void *stop_when_waiting(void *arg) {
    int64_t q=*(int64_t *)arg;
    if (!waiters_count(q,1)) return (void *)1;
    gow3_ios_post_stop("asynchronous GPU failure");
    return NULL;
}

static int main_guest_checkpoint(void) {
    int64_t q;
    CHECK(!create_queue(&q,"main"));
    static G3BootReport result={.entry=1};
    report=&result;
    pthread_t thread;
    CHECK(!pthread_create(&thread,NULL,stop_when_waiting,&q));
    if (!setjmp(stop)) {
        Event event;
        int count;
        (void)wait_events(q,&event,1,&count,NULL);
        fprintf(stderr,"FAIL guest wait returned without its stop checkpoint\n");
        return 0;
    }
    void *status;
    CHECK(!pthread_join(thread,&status) && !status);
    CHECK(!strcmp(result.missing,"asynchronous GPU failure"));
    CHECK(waiters_count(q,0)); // cleanup happened before the checkpoint jumped
    report=NULL;
    CHECK(!delete_queue(q)); // guard was released before the checkpoint jumped
    return 1;
}

int main(int argc,char **argv) {
    if (argc!=2) return 2;
    about_to_wait=dispatch_semaphore_create(0);
    allow_wait=dispatch_semaphore_create(0);
    done=dispatch_semaphore_create(0);
    int ok=!strcmp(argv[1],"normal") ? normal_events() :
           !strcmp(argv[1],"before") ? already_stopped() :
           !strcmp(argv[1],"transition") ? transition(0) :
           !strcmp(argv[1],"delete") ? transition(1) :
           !strcmp(argv[1],"failwake") ? transition(2) :
           !strcmp(argv[1],"blocked") ? blocked_workers() :
           !strcmp(argv[1],"main") ? main_guest_checkpoint() : 0;
    if (!ok) return 1;
    printf("PASS: event stop %s\n",argv[1]);
    return 0;
}
