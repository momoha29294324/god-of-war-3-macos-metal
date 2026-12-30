// SPDX-License-Identifier: GPL-2.0-or-later
// Completion protocol adapted from nxnative (seedds, MIT, third_party/nxnative/LICENSE).
#import "Timeline.h"
#import "MobileLifecycle.h"
#import "MobileLog.h"
#include <pthread.h>
#include <stdatomic.h>
#include <time.h>

typedef struct {
    uint64_t fence;
    BOOL ready,claimed;
    dispatch_block_t __strong retirement;
    pthread_mutex_t *lock;
    NSArray<G3PostAction> *__strong actions;
} post_rec;

// Each queue has its own lock. The imported function expects g_post_mu.
#define g_post_mu (*r->lock)
#include "third_party/nxnative/dm/gfx/nvn/post_claim.inc"
#undef g_post_mu

@implementation G3Timeline {
    pthread_mutex_t _lock;
    pthread_cond_t _progress;
    post_rec *_post;
    NSUInteger _capacity;
    _Atomic bool _failed;
    uint64_t _issued, _published; // protected by _lock
    unsigned _writeWaiters;
    _Atomic uint64_t _done;
    NSError *_error;
    MTLSharedEventListener *_listener;
    uint64_t _observingFence;
}
- (instancetype)initWithDevice:(id<MTLDevice>)device {
    return [self initWithDevice:device capacity:G3PostCount];
}
- (instancetype)initWithDevice:(id<MTLDevice>)device capacity:(NSUInteger)capacity {
    if ((self=[super init])) {
        pthread_mutex_init(&_lock,NULL);
        pthread_cond_init(&_progress,NULL);
        if (!capacity || capacity>G3PostCount) return nil;
        _capacity=capacity;
        _post=calloc(capacity,sizeof(*_post));
        if (!_post) return nil;
        for (NSUInteger i=0;i<capacity;i++) _post[i].lock=&_lock;
        _signal=[device newSharedEvent];
        if (!_signal) return nil;
    }
    return self;
}
- (void)dealloc {
    // post_rec stores ARC-managed members in a bounded heap allocation.
    if (_post) for (NSUInteger i=0;i<_capacity;i++) {
        _post[i].actions=nil;
        _post[i].retirement=nil;
    }
    free(_post);
    pthread_cond_destroy(&_progress);
    pthread_mutex_destroy(&_lock);
}
- (BOOL)failed { return atomic_load_explicit(&_failed,memory_order_acquire); }
- (uint64_t)done { return atomic_load_explicit(&_done,memory_order_acquire); }
- (BOOL)registerFence:(uint64_t)fence actions:(NSArray<G3PostAction> *)actions {
    return [self registerFence:fence actions:actions retirement:nil];
}
- (BOOL)registerFence:(uint64_t)fence actions:(NSArray<G3PostAction> *)actions retirement:(dispatch_block_t)retirement {
    pthread_mutex_lock(&_lock);
    post_rec *r=&_post[fence%_capacity];
    BOOL ok=!_error && !r->fence && fence==_issued+1;
    if (ok) {
        r->actions=[actions copy];
        r->claimed=r->ready=NO;
        r->retirement=[retirement copy];
        r->fence=_issued=fence;
    }
    pthread_mutex_unlock(&_lock);
    // There may be no later submit or guest-visible action to drive cleanup.
    if (ok && retirement) [self notifyOnSignal:fence];
    return ok;
}
// PS4 Native FenceNeeds can target the last committed generation if
// there is no open command buffer. The lock protects the transition to
// claimed. A later action can never modify a list the owner is executing.
- (BOOL)appendAction:(G3PostAction)action toFence:(uint64_t)fence {
    if (!action || !fence) return NO;
    pthread_mutex_lock(&_lock);
    post_rec *r=&_post[fence%_capacity];
    BOOL ok=!_error && fence==_issued && r->fence==fence && !r->claimed;
    if (ok) r->actions=[r->actions arrayByAddingObject:[action copy]];
    pthread_mutex_unlock(&_lock);
    return ok;
}
// One outstanding listener normally covers all queued work. On wakeup, use
// the actual signal value to consume its whole prefix and then observe the
// oldest remaining fence. A blocked later batch cannot delay an earlier one.
- (void)observePending {
    pthread_mutex_lock(&_lock);
    if (_observingFence) {
        pthread_mutex_unlock(&_lock);
        return;
    }
    uint64_t fence=0;
    for (uint64_t f=_done+1;f<=_issued;f++) {
        post_rec *r=&_post[f%_capacity];
        if (r->fence==f && !r->ready && (r->retirement || (!_error && r->actions.count))) {
            fence=f;
            break;
        }
    }
    MTLSharedEventListener *listener=nil;
    if (fence) {
        if (!_listener) {
            dispatch_queue_t queue=dispatch_queue_create("gow3.timeline.guest",DISPATCH_QUEUE_SERIAL);
            _listener=[[MTLSharedEventListener alloc] initWithDispatchQueue:queue];
        }
        listener=_listener;
        if (listener) _observingFence=fence;
    }
    pthread_mutex_unlock(&_lock);
    if (listener) {
        // A queue failure may leave the event unsignalled forever; do not
        // retain the timeline through an outstanding listener in that case.
        __weak G3Timeline *weakSelf=self;
        [_signal notifyListener:listener atValue:fence block:^(id<MTLSharedEvent> event,uint64_t value) {
            (void)event; (void)value;
            [weakSelf observedFence:fence];
        }];
    }
}
- (void)notifyOnSignal:(uint64_t)fence {
    (void)fence;
    [self observePending];
}
- (void)observedFence:(uint64_t)fence {
    pthread_mutex_lock(&_lock);
    if (_observingFence==fence) _observingFence=0;
    uint64_t signaled=MIN(_signal.signaledValue,_issued);
    pthread_mutex_unlock(&_lock);
    if (signaled) [self complete:signaled prefix:YES error:nil];
    [self observePending];
}
// Failure suppresses guest actions and freezes done, but it must not retain a
// flight already proved safe forever. Retire each ready, unclaimed record at
// most once. Unsignalled/failed submissions remain held until independently
// proved complete; an error alone is not proof that preceding GPU work ended.
- (void)retireFailed {
    for (;;) {
        dispatch_block_t retirement=nil;
        __attribute__((objc_precise_lifetime)) NSArray<G3PostAction> *actions=nil;
        BOOL found=NO;
        pthread_mutex_lock(&_lock);
        if (_error) for (NSUInteger i=0;i<_capacity;i++) {
            post_rec *r=&_post[i];
            if (!r->fence || !r->ready || r->claimed) continue;
            r->claimed=YES;
            retirement=r->retirement;
            actions=r->actions;
            r->retirement=nil;
            r->actions=nil;
            r->fence=0;
            found=YES;
            break;
        }
        pthread_mutex_unlock(&_lock);
        if (!found) return;
        @autoreleasepool { if (retirement) retirement(); }
        (void)actions;
    }
}
// post_claim serializes selection. Keep the claim, but drop the mutex while
// invoking guest writes. Waiters can time out and late errors can be observed
// without blocking behind the write. Only the owner can publish or free this
// record, and _done never advances before the last successful action.
- (void)complete:(uint64_t)fence prefix:(BOOL)prefix error:(NSError *)error {
    pthread_mutex_lock(&_lock);
    if (!fence || fence>_issued) {
        pthread_mutex_unlock(&_lock);
        return;
    }
    if (error && !_error) {
        _error=error;
        atomic_store_explicit(&_failed,true,memory_order_release);
        pthread_cond_broadcast(&_progress);
    }
    // Only the GPU event proves a prefix. An out-of-order callback proves
    // its own successful fence. Error feedback is not a completion proof.
    if (!error && fence>_done) {
        uint64_t first=prefix ? _done+1 : fence;
        for (uint64_t f=first;f<=fence;f++) {
            post_rec *r=&_post[f%_capacity];
            if (r->fence==f) r->ready=YES;
        }
    }
    BOOL failed=_error!=nil;
    pthread_mutex_unlock(&_lock);
    if (failed) { [self retireFailed]; return; }
    if (fence<=self.done) return;

    for (;;) {
        uint64_t next=self.done+1;
        post_rec *head=&_post[next%_capacity];
        if (!post_claim(head,next)) return;
        if (_error || !head->ready) {
            failed=_error!=nil;
            pthread_mutex_unlock(&_lock);
            if (failed) [self retireFailed];
            return;
        }
        head->claimed=YES;
        if (head->actions.count) {
            __attribute__((objc_precise_lifetime)) NSArray<G3PostAction> *actions=head->actions;
            pthread_mutex_unlock(&_lock);
            BOOL ok=YES;
            @autoreleasepool {
                for (G3PostAction action in actions) {
                    if (self.failed || !action()) { ok=NO; break; }
                }
            }
            pthread_mutex_lock(&_lock);
            head->actions=nil;
            if (!ok && !_error) {
                _error=[NSError errorWithDomain:@"G3Timeline" code:2 userInfo:@{
                    NSLocalizedDescriptionKey:@"GNM completion writeback failed"}];
                atomic_store_explicit(&_failed,true,memory_order_release);
                pthread_cond_broadcast(&_progress);
            }
            // Captures can release arbitrary objects; never destroy them
            // while holding the timeline mutex. The claim remains held.
            pthread_mutex_unlock(&_lock);
            actions=nil;
            pthread_mutex_lock(&_lock);
            if (_error) {
                head->claimed=NO;
                pthread_mutex_unlock(&_lock);
                [self retireFailed];
                return;
            }
        } else head->actions=nil;
        // All guest writes, including labels and all counter pairs, have
        // succeeded in order. Only host resource cleanup is still pending.
        _published=next;
        if (_writeWaiters) pthread_cond_broadcast(&_progress);
        // The claim keeps the record live and prevents append/reuse while
        // references and resident allocations are released outside the lock.
        if (head->retirement) {
            dispatch_block_t retirement=head->retirement;
            head->retirement=nil;
            pthread_mutex_unlock(&_lock);
            @autoreleasepool { retirement(); retirement=nil; }
            pthread_mutex_lock(&_lock);
            if (_error) {
                head->claimed=NO;
                pthread_mutex_unlock(&_lock);
                [self retireFailed];
                return;
            }
        }
        head->fence=0;
        atomic_store_explicit(&_done,next,memory_order_release);
        pthread_cond_broadcast(&_progress);
        pthread_mutex_unlock(&_lock);
    }
}
// An intermediate segment has no guest-visible fence. A failure must
// still poison the queue, even if the final segment has not been sealed.
- (void)fail:(NSError *)error {
    if (!error) return;
    pthread_mutex_lock(&_lock);
    if (!_error) {
        _error=error;
        atomic_store_explicit(&_failed,true,memory_order_release);
        pthread_cond_broadcast(&_progress);
    }
    pthread_mutex_unlock(&_lock);
    [self retireFailed];
}
- (void)feedback:(uint64_t)fence error:(NSError *)error {
    [self complete:fence prefix:NO error:error];
}
- (BOOL)early:(uint64_t)fence {
    if (self.done>=fence) return !self.failed;
    if (_signal.signaledValue<fence) return NO;
    [self complete:fence prefix:YES error:nil];
    return self.done>=fence && !_failed;
}
- (BOOL)wait:(uint64_t)fence writesOnly:(BOOL)writes timeoutMS:(uint64_t)ms error:(NSError **)error {
    if (self.done>=fence && !_failed) return YES;
#if TARGET_OS_IOS
    uint64_t deadline=g3_mobile_active_ns()+ms*1000000;
#else
    uint64_t deadline=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW)+ms*1000000;
#endif
    // Only the real queue signals this event. A callback never advances it
    // on the CPU. A timeout and a failed commit cannot authorize an early run.
    // Predicate waiters prefer the existing queue listener, so retirement
    // stays on the completion thread. Keep the signal check on timed wakes.
    if ((!writes || !ms) && (_signal.signaledValue>=fence ||
        (ms && [_signal waitUntilSignaledValue:fence timeoutMS:MIN(ms,2ull)])))
        if ([self early:fence]) return YES;
    pthread_mutex_lock(&_lock);
    if (writes) ++_writeWaiters;
    while (!_error && (writes ? _published : _done)<fence) {
#if TARGET_OS_IOS
        if (ms && !g3_mobile_state().active) {
            pthread_mutex_unlock(&_lock);
            g3_mobile_wait_active();
            pthread_mutex_lock(&_lock);
            continue;
        }
        uint64_t now=g3_mobile_active_ns();
#else
        uint64_t now=clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
#endif
        if (now>=deadline) break;
        uint64_t ns=MIN(deadline-now,2000000ull);
        struct timespec timeout={0,(long)ns};
        pthread_cond_timedwait_relative_np(&_progress,&_lock,&timeout);
        if (!_error && (writes ? _published : _done)<fence && _signal.signaledValue>=fence) {
            pthread_mutex_unlock(&_lock);
            [self early:fence];
            pthread_mutex_lock(&_lock);
        }
    }
    if (writes) --_writeWaiters;
    BOOL ok=!_error && (writes ? _published : _done)>=fence;
    if (!ok && error) *error=_error ?: [NSError errorWithDomain:@"G3Timeline" code:1 userInfo:@{
        NSLocalizedDescriptionKey:@"Metal 4 queue did not complete the requested fence"}];
#if TARGET_OS_IOS
    bool timedOut=!ok && !_error && ms>=1000;
#endif
    pthread_mutex_unlock(&_lock);
#if TARGET_OS_IOS
    if (timedOut) g3_mobile_log("metal-fence-active-timeout limitMS=%llu",(unsigned long long)ms);
#endif
    return ok;
}
- (BOOL)waitForWrites:(uint64_t)fence timeoutMS:(uint64_t)ms error:(NSError **)error {
    return [self wait:fence writesOnly:YES timeoutMS:ms error:error];
}
- (BOOL)wait:(uint64_t)fence timeoutMS:(uint64_t)ms error:(NSError **)error {
    return [self wait:fence writesOnly:NO timeoutMS:ms error:error];
}
@end
