// SPDX-License-Identifier: GPL-2.0-or-later
/* Guest handles never name host file descriptors. Keep VideoOut and GNM
 * identifiers in separate namespaces even when both use event ID 6. */
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
#include <stdio.h>
#endif
#include "EopReceipt.h"
#include "runtime.h"
#include "runtime_audio_wait.h"
#include "Bootstrap.h"
#include <errno.h>
#include <fcntl.h>
#include <os/os_sync_wait_on_address.h>
#include <pthread.h>
#include <stdatomic.h>
#include <string.h>
#include <sys/event.h>
#include <time.h>
#include <unistd.h>

enum { MAX_QUEUES=64, USER_EVENT=-11, VIDEO=-13, GRAPHICS=-14, FLIP=6 };
#define ERROR(code) ((int32_t)(0x80020000u | (code)))
static pthread_mutex_t guard=PTHREAD_MUTEX_INITIALIZER;
static struct Queue { int64_t name; int fd; int waiters; int eop, flip; void *user, *flip_user; uint64_t payload; } queues[MAX_QUEUES];
#if G3_TRACK_GUEST_EOP || defined(G3_TEST_EOP_ORDER)
// Paired under guard with the exact Darwin delivery, never inferred from latest flip.
static struct Stamp { unsigned issued,observed; G3ObservedWriter writer; } stamps[MAX_QUEUES];
_Atomic bool g3EopTraceEnabled;
void g3ConfigureEopTrace(bool enable) {
    static int configured;
    pthread_mutex_lock(&guard);
    if (!configured) { g3EopTraceEnabled=enable; configured=1; }
    pthread_mutex_unlock(&guard);
}
static _Thread_local G3ObservedWriter publishing,waited,scanoutWitness;
static G3ObservedSlots targets;
static G3ObservedWriter shown[16];
static pthread_mutex_t targetsGuard=PTHREAD_MUTEX_INITIALIZER;
void g3BindObservedSlot(unsigned slot) {
    pthread_mutex_lock(&targetsGuard); g3ObservedBind(&targets,slot); pthread_mutex_unlock(&targetsGuard);
}
void g3NoteObservedSlot(unsigned slot,uint64_t job) {
    pthread_mutex_lock(&targetsGuard); g3ObservedWrite(&targets,slot,job); pthread_mutex_unlock(&targetsGuard);
}
void g3MarkObservedSlot(unsigned slot,uint64_t job,_Atomic(unsigned) *bits) {
    if (slot>=16) return;
    pthread_mutex_lock(&targetsGuard);
    g3ObservedWrite(&targets,slot,job); atomic_fetch_or(bits,1u<<slot);
    pthread_mutex_unlock(&targetsGuard);
}
bool g3CountObservedFlip(int slot,G3ObservedWriter w,_Atomic(unsigned) *bits) {
    if (slot<0 || slot>=16) return false;
    pthread_mutex_lock(&targetsGuard);
    bool live=!w.snapshot;
    if (live) w=(G3ObservedWriter){.slot=(unsigned)slot,.storage=targets.storage[slot],.write=targets.write[slot]};
    bool dirty=true;
    if (live || (targets.storage[slot]==w.storage && targets.write[slot]==w.write))
        dirty=(atomic_fetch_and(bits,~(1u<<slot))&(1u<<slot))!=0;
    bool fresh=w.storage>shown[slot].storage || (w.storage==shown[slot].storage && w.write>shown[slot].write);
    bool count=live ? dirty && (fresh || !w.storage || !w.write) : fresh;
    if (count && fresh) shown[slot]=w;
    pthread_mutex_unlock(&targetsGuard);
    return count;
}
G3ObservedWriter g3CaptureObserved(uint64_t job) {
    pthread_mutex_lock(&targetsGuard); G3ObservedWriter w=g3ObservedWriter(&targets,job);
    pthread_mutex_unlock(&targetsGuard); return w;
}
int g3MatchObserved(G3ObservedWriter w,int slot) {
    pthread_mutex_lock(&targetsGuard); int matches=g3ObservedMatches(&targets,w,slot);
    pthread_mutex_unlock(&targetsGuard); return matches;
}
void g3ScanoutWitness(G3ObservedWriter w) { scanoutWitness=w; }
G3ObservedWriter g3ScanoutForSlot(int slot) {
    G3ObservedWriter w=scanoutWitness;
    if (slot<0 || slot>=16 || !w.snapshot || w.slot!=(unsigned)slot) return (G3ObservedWriter){0};
    pthread_mutex_lock(&targetsGuard);
    if (!w.storage || targets.storage[slot]!=w.storage) w=(G3ObservedWriter){0};
    pthread_mutex_unlock(&targetsGuard);
    return w;
}
void g3EopPublishingWriter(G3ObservedWriter w) { publishing=w; }
G3ObservedWriter g3TakeWaitedEop(void) {
    G3ObservedWriter w=waited; waited=(G3ObservedWriter){0}; return w;
}
#endif
static int64_t next=0x40000;
static int stopping;
static void (*stop_checkpoint)(void);

static struct Queue *find(int64_t name) {
    for (int i=0;i<MAX_QUEUES;i++) if (queues[i].name==name) return &queues[i];
    return NULL;
}

/* Reserved outside the guest's 48-bit event key space. Unlike EV_CLEAR,
 * this event remains ready so every waiter sharing a queue can observe it. */
static int wake_queue(int fd) {
    struct kevent end;
    EV_SET(&end,UINTPTR_MAX,EVFILT_USER,0,NOTE_TRIGGER,0,NULL);
    int result;
    do result=kevent(fd,&end,1,NULL,0,NULL); while (result<0 && errno==EINTR);
    return result;
}

void gow3_ios_cancel_event_waits(void (*checkpoint)(void)) {
    pthread_mutex_lock(&guard);
    stopping=1;
    stop_checkpoint=checkpoint;
    for (int i=0;i<MAX_QUEUES;i++)
        if (queues[i].name && queues[i].waiters) (void)wake_queue(queues[i].fd);
    pthread_mutex_unlock(&guard);
}

static ABI int32_t create_queue(int64_t *out,const char *name) {
    if (!out || !name) return ERROR(EINVAL);
    if (strnlen(name,33)>32) return ERROR(ENAMETOOLONG);
    int fd=kqueue();
    if (fd<0) return ERROR(errno);
    fcntl(fd,F_SETFD,FD_CLOEXEC);
    struct kevent end;
    EV_SET(&end,UINTPTR_MAX,EVFILT_USER,EV_ADD,0,0,NULL);
    if (kevent(fd,&end,1,NULL,0,NULL)<0) {
        int error=errno;
        close(fd);
        return ERROR(error);
    }
    pthread_mutex_lock(&guard);
    struct Queue *q=find(0);
    if (q) {
        *q=(struct Queue){.name=next++,.fd=fd};
        *out=q->name;
    }
    pthread_mutex_unlock(&guard);
    if (!q) { close(fd); return ERROR(EMFILE); }
    return 0;
}

static ABI int32_t delete_queue(int64_t name) {
    if (name<=0) return ERROR(EBADF);
    pthread_mutex_lock(&guard);
    struct Queue *q=find(name);
    if (q && q->waiters) {
        /* Wake all waiters before recycling this descriptor. */
        if (wake_queue(q->fd)<0) {
            int error=errno;
            pthread_mutex_unlock(&guard);
            return ERROR(error);
        }
        q->name=-1;
    } else if (q) { close(q->fd); *q=(struct Queue){0}; }
    pthread_mutex_unlock(&guard);
    return q ? 0 : ERROR(EBADF);
}

static int32_t change(int64_t name,int16_t filter,uint64_t id,uint16_t flags,void *data) {
    if (name<=0) return ERROR(EBADF);
    if (id>UINT32_MAX) return ERROR(EINVAL);
    struct kevent event;
    uintptr_t key=((uint64_t)(uint16_t)filter<<32)|id;
    EV_SET(&event,key,EVFILT_USER,flags,0,0,data);
    int32_t result=ERROR(EBADF);
    pthread_mutex_lock(&guard);
    struct Queue *q=find(name);
    if (q) result=kevent(q->fd,&event,1,NULL,0,NULL)<0 ? ERROR(errno) : 0;
    if (!result && filter==GRAPHICS && id==0x40) {
#if G3_TRACK_GUEST_EOP || defined(G3_TEST_EOP_ORDER)
        struct Stamp *s=&stamps[q-queues];
        s->observed=s->issued; s->writer=(G3ObservedWriter){0}; // No ABA across delete/re-register.
#endif
        q->eop=!!(flags&EV_ADD);
        q->user=data;
    }
    if (!result && filter==VIDEO && id==FLIP) {
        q->flip=!!(flags&EV_ADD);
        q->flip_user=data;
    }
    pthread_mutex_unlock(&guard);
    return result;
}

static ABI int32_t add_user(int64_t name,uint32_t id) {
    return change(name,USER_EVENT,id,EV_ADD,NULL);
}

static ABI int32_t add_edge(int64_t name,uint32_t id) {
    return change(name,USER_EVENT,id,EV_ADD|EV_CLEAR,NULL);
}

static ABI int32_t delete_user(int64_t name,uint32_t id) {
    return change(name,USER_EVENT,id,EV_DELETE,NULL);
}

static ABI int32_t trigger_user(int64_t name,uint32_t id,void *data) {
    if (name<=0) return ERROR(EBADF);
    struct kevent event;
    uintptr_t key=((uint64_t)(uint16_t)USER_EVENT<<32)|id;
    EV_SET(&event,key,EVFILT_USER,0,NOTE_TRIGGER,0,data);
    pthread_mutex_lock(&guard);
    struct Queue *q=find(name);
    int32_t result=!q ? ERROR(EBADF) : kevent(q->fd,&event,1,NULL,0,NULL)<0 ? ERROR(errno) : 0;
    pthread_mutex_unlock(&guard);
    return result;
}

static ABI int32_t add_flip(int64_t name,int handle,void *data) {
    if (handle!=1 || !gow3_ios_video_active()) return (int32_t)0x8029000b;
    return change(name,VIDEO,FLIP,EV_ADD|EV_CLEAR,data) ? (int32_t)0x8029000c : 0;
}

static ABI int32_t add_graphics(int64_t name,uint64_t id,void *data) {
    if (id>6 && id!=0x40) return ERROR(EINVAL);
    return change(name,GRAPHICS,id,EV_ADD|EV_CLEAR,data);
}

static ABI int32_t remove_graphics(int64_t name,uint64_t id) {
    return change(name,GRAPHICS,id,EV_DELETE,NULL);
}

/* NOTE_TRIGGER without EV_ADD only wakes queues subscribed to this key.
 * Darwin overwrites udata on changes. Keep the registration value. */
#if G3_AIR_WIDE_1680_AFTER_RECT || G3_AIR_NATIVE_43_AFTER_RECT
// Report only live subscriptions and blocked waiters, not queue IDs. A
// waiter is eligible to consume a real signal, not proof that it did.
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
static bool air1680ActuallyPublished;
static bool air1680ActuallyConsumed;
bool g3AirNativeStockRecipient(void) {
    pthread_mutex_lock(&guard);
    bool eligible=false;
    if (!stopping && air1680ActuallyConsumed)
        for (unsigned i=0;i<MAX_QUEUES;++i)
            eligible |= queues[i].name>0 && queues[i].flip;
    pthread_mutex_unlock(&guard);
    return eligible;
}
void g3Air1680MarkActualSignal(void) {
    pthread_mutex_lock(&guard);
    air1680ActuallyPublished=true;
    pthread_mutex_unlock(&guard);
}
#endif
void g3Air1680GraphicsWaitCounts(unsigned *subscriptions,unsigned *waiting) {
    unsigned n=0, pending=0;
    pthread_mutex_lock(&guard);
    if(!stopping) for (unsigned i=0;i<MAX_QUEUES;++i)
        if(queues[i].name>0 && queues[i].eop) { ++n; pending+=queues[i].waiters; }
    pthread_mutex_unlock(&guard);
    *subscriptions=n;*waiting=pending;
}
#endif

void gow3_ios_eop(void) {
    pthread_mutex_lock(&guard);
    for (int i=0;i<MAX_QUEUES;i++) if (queues[i].name>0 && queues[i].eop) {
        struct kevent event;
#if G3_TRACK_GUEST_EOP || defined(G3_TEST_EOP_ORDER)
        unsigned g3EopTrigger=NOTE_TRIGGER;
        if (g3EopTraceEnabled) {
            struct Stamp *s=&stamps[i];
            unsigned tag=s->issued<NOTE_FFLAGSMASK ? ++s->issued : 0;
            s->writer=tag ? publishing : (G3ObservedWriter){0};
            g3EopTrigger|=NOTE_FFCOPY|tag;
        }
#else
#define g3EopTrigger NOTE_TRIGGER
#endif
        EV_SET(&event,((uint64_t)(uint16_t)GRAPHICS<<32)|0x40,EVFILT_USER,0,g3EopTrigger,0,queues[i].user);
#if !G3_TRACK_GUEST_EOP && !defined(G3_TEST_EOP_ORDER)
#undef g3EopTrigger
#endif
        kevent(queues[i].fd,&event,1,NULL,0,NULL);
    }
    pthread_mutex_unlock(&guard);
}

extern uint64_t runtime_read_tsc(void);
void gow3_ios_flip_event(int64_t arg) {
    pthread_mutex_lock(&guard);
    for (int i=0;i<MAX_QUEUES;i++) if (queues[i].name>0 && queues[i].flip) {
        struct kevent event;
        uint64_t count=(queues[i].payload>>12)&15;
        if (count<15) ++count;
        queues[i].payload=(runtime_read_tsc()&4095)|(count<<12)|((uint64_t)arg<<16);
        EV_SET(&event,((uint64_t)(uint16_t)VIDEO<<32)|FLIP,EVFILT_USER,0,NOTE_TRIGGER,0,queues[i].flip_user);
        kevent(queues[i].fd,&event,1,NULL,0,NULL);
    }
    pthread_mutex_unlock(&guard);
}

typedef struct {
    uint64_t id;
    int16_t filter;
    uint16_t flags;
    uint32_t fflags;
    uint64_t data;
    void *user;
} Event;
_Static_assert(sizeof(Event)==32,"Guest event layout");

// A flip event wakes the guest, which still has to store the new buffer
// index. Its next equeue wait is a useful wakeup for the single CP worker.
// Never sleep on a guest VA (the guest can remap it) or infer the value
// from an event. The worker samples progress BEFORE reading the real word.
static _Thread_local bool deliveredFlip;
static _Atomic uint32_t flipProgress;
uint32_t g3FlipProgress(void) {
    return atomic_load_explicit(&flipProgress,memory_order_acquire);
}
int g3WaitForFlipProgress(uint32_t observed) {
    // Keep the bounded poll for CPU stores without a VideoOut event.
    return os_sync_wait_on_address_with_timeout(&flipProgress,observed,sizeof(flipProgress),
               OS_SYNC_WAIT_ON_ADDRESS_NONE,OS_CLOCK_MACH_ABSOLUTE_TIME,1000000)>=0 ||
           errno==ETIMEDOUT || errno==EINTR;
}

static ABI int32_t wait_events(int64_t name,Event *out,int count,int *received,const uint32_t *us) {
    if (deliveredFlip) {
        deliveredFlip=false;
        atomic_fetch_add_explicit(&flipProgress,1,memory_order_release);
        if (os_sync_wake_by_address_any(&flipProgress,sizeof(flipProgress),
                                        OS_SYNC_WAKE_BY_ADDRESS_NONE)<0 && errno!=ENOENT)
            return ERROR(errno);
    }
#if G3_TRACK_GUEST_EOP || defined(G3_TEST_EOP_ORDER)
    waited=(G3ObservedWriter){0};
#endif
    if (name<=0) return ERROR(EBADF);
    if (!out || !received) return ERROR(EFAULT);
    *received=0;
    if (count<1) return ERROR(EINVAL);
    uint64_t deadline=us ? clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)+(uint64_t)*us*1000 : 0;
    pthread_mutex_lock(&guard);
    struct Queue *q=find(name);
    int cancelled=stopping;
    void (*checkpoint)(void)=cancelled ? stop_checkpoint : NULL;
    if (q && !cancelled) ++q->waiters;
    pthread_mutex_unlock(&guard);
    if (!q) return ERROR(EBADF);
    if (cancelled) {
        if (checkpoint) checkpoint();
        return ERROR(EINTR);
    }
    struct kevent events[32];
    int n,error;
    const uint64_t token=g3WaitBegin();
    for (;;) {
        // Normally the latched user event wakes immediately. A bounded
        // kernel wait also observes stop if triggering the event fails.
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
        uint64_t ns=us && now>=deadline ? 0 : us ? deadline-now : 1000000000ull;
        if (ns>1000000000ull) ns=1000000000ull;
        struct timespec timeout={(time_t)(ns/1000000000ull),(long)(ns%1000000000ull)};
        n=kevent(q->fd,NULL,0,events,count<32 ? count : 32,&timeout);
        error=errno;
        if (n || (us && clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)>=deadline)) break;
        pthread_mutex_lock(&guard);
        int interrupted=stopping || q->name!=name;
        pthread_mutex_unlock(&guard);
        if (interrupted) break;
    }
    g3WaitEnd(token,G3WaitEqueue);
    pthread_mutex_lock(&guard);
    int deleted=q->name!=name;
    cancelled=stopping;
    checkpoint=cancelled ? stop_checkpoint : NULL;
#if G3_TRACK_GUEST_EOP || defined(G3_TEST_EOP_ORDER)
    for (int i=0;g3EopTraceEnabled && i<n;++i) if (events[i].ident==(((uint64_t)(uint16_t)GRAPHICS<<32)|0x40)) {
        struct Stamp *s=&stamps[q-queues];
        unsigned tag=events[i].fflags&NOTE_FFLAGSMASK;
        if (!cancelled && !deleted && n==1 && q->eop && q->waiters==1 && tag &&
            tag==s->issued && tag==s->observed+1u) waited=s->writer;
        if (tag>s->observed && tag<=s->issued) s->observed=tag;
    }
#endif
#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL
    for (int i=0;!deleted && !cancelled && air1680ActuallyPublished && !air1680ActuallyConsumed && i<n;++i)
        if(q->eop && events[i].ident==(((uint64_t)(uint16_t)GRAPHICS<<32)|0x40)) {
            air1680ActuallyConsumed=true;
            fprintf(stderr,"AIR_1680_STOCK_CPU graphics_event_0x40_returned=1 synthetic=0\n");
        }
#endif
    uint64_t payload=q->payload;
    for (int i=0;i<n;i++) if ((int16_t)(events[i].ident>>32)==VIDEO) q->payload=0;
    if (!--q->waiters && deleted) { close(q->fd); *q=(struct Queue){0}; }
    pthread_mutex_unlock(&guard);
    if (cancelled) {
        if (checkpoint) checkpoint();
        return ERROR(EINTR);
    }
    if (deleted) return ERROR(EBADF);
    if (n<0) return ERROR(error);
    if (!n) return ERROR(ETIMEDOUT);
    for (int i=0;i<n;++i) {
        int16_t filter=(int16_t)(events[i].ident>>32);
        uint32_t id=(uint32_t)events[i].ident;
        if (filter==VIDEO && id==FLIP) deliveredFlip=true;
        uint64_t data=filter==GRAPHICS ? id : filter==VIDEO ? payload : 0;
        uint16_t flags=filter==USER_EVENT && (events[i].flags&EV_CLEAR) ? 0x21 : 1;
        out[i]=(Event){id,filter,flags,0,data,events[i].udata};
    }
    *received=n;
    return 0;
}

static ABI int32_t event_data(const Event *ev,int64_t *out) {
    if (!ev || !out) return (int32_t)0x80290002;
    if (ev->filter!=VIDEO || ev->id!=FLIP) return (int32_t)0x8029000d;
    *out=(int64_t)ev->data>>16;
    return 0;
}

static ABI int32_t event_id(const Event *ev) {
    if (!ev) return (int32_t)0x80290002;
    return ev->filter==VIDEO && ev->id==FLIP ? 0 : (int32_t)0x8029000d;
}

static ABI int32_t event_count(const Event *ev) {
    int32_t r=event_id(ev);
    return r ? r : (int32_t)((ev->data>>12)&15);
}

static ABI uint64_t kernel_id(const Event *e) { return e->id; }
static ABI uint64_t kernel_data(const Event *e) { return e->data; }
static ABI int32_t kernel_filter(const Event *e) { return e->filter; }
static ABI void *kernel_user(const Event *e) { return e->user; }

/* Only actual GPU events should wake these queues. The cover draw is host UI. */
uintptr_t gow3_ios_event_resolve(const char *name) {
    static const RuntimeExport services[]={
        {"sceKernelCreateEqueue",create_queue},{"sceKernelDeleteEqueue",delete_queue},
        {"sceKernelWaitEqueue",wait_events},
        {"sceKernelAddUserEvent",add_user},{"sceKernelAddUserEventEdge",add_edge},
        {"sceKernelTriggerUserEvent",trigger_user},{"sceKernelDeleteUserEvent",delete_user},
        {"sceKernelGetEventId",kernel_id},{"sceKernelGetEventData",kernel_data},
        {"sceKernelGetEventFilter",kernel_filter},{"sceKernelGetEventUserData",kernel_user},
        {"sceVideoOutGetEventCount",event_count},
        {"sceVideoOutGetEventData",event_data},{"sceVideoOutGetEventId",event_id},
        {"sceVideoOutAddFlipEvent",add_flip},{"sceGnmAddEqEvent",add_graphics},
        {"sceGnmDeleteEqEvent",remove_graphics}
    };
    return RUNTIME_LOOKUP(services,name);
}
