// SPDX-License-Identifier: MIT
// nxnative nvn_fg.inc, adapted to G3PresentRing and the Play lifecycle.
// Only main owns the display links and admits captures. The serial worker
// owns all job, phase and presentation state. No drawable waits on main.
#pragma once
#import <MetalFX/MetalFX.h>
#import "FrameFlow.h"
#import "FrameSchedule.h"
#import "MetalSubmit.h"
#import "PresentRing.h"
#import <QuartzCore/QuartzCore.h>
#include <stdatomic.h>

static NSUInteger fg_limit(NSUInteger w, NSUInteger h) { return MIN(w, h) >= 1080 ? 1080 : 720; }
static void fg_extent(NSUInteger w, NSUInteger h, NSUInteger *ow, NSUInteger *oh) {
    if (!w || !h) { *ow = *oh = 0; return; }
    double edge = fg_limit(w, h);
    double scale = fmin(1., fmin(edge / fmin(w, h), sqrt(edge * edge * 16. / 9. / ((double)w * h))));
    *ow = MAX(2u, (NSUInteger)(w * scale) & ~(NSUInteger)1);
    *oh = MAX(2u, (NSUInteger)(h * scale) & ~(NSUInteger)1);
}

// The interpolator also holds the previous real picture.
enum { G3FGSlots=5, G3FGInFlight=3 };
@interface G3FGSlot : NSObject {
@public
    _Atomic bool busy;
    id<MTLTexture> original, generated;
    id<MTL4CommandAllocator> allocator;
    id<MTL4CommandBuffer> buffer;
}
@end
@implementation G3FGSlot
@end

// Capture, flow and both presentation feedback blocks retain the job.
// An original can be displayed while flow is still in flight.
@interface G3FGJob : NSObject {
@public
    G3FGSlot *slot;
    id<MTLTexture> original;
    G3TemporalSource *scene;
    uint64_t ticket;
    double time, interval, originalAt;
    BOOL interpolate, processing, generated;
    id<MTLResidencySet> resident;
    G3FGJob *before; // its picture is an input until this job leaves the GPU
}
@end
@implementation G3FGJob
- (void)dealloc { if (slot) atomic_store(&slot->busy,false); }
@end

@class G3FrameGeneration;
@interface G3FGPresent : NSObject
@property(nonatomic,strong) G3FrameGeneration *owner;
@property(nonatomic) double deadline, at;
@property(nonatomic) uint64_t picture;
@property(nonatomic,copy) void (^shown)(double);
@property(nonatomic,copy) void (^completed)(NSError *);
@property(nonatomic,strong) id<MTL4CommandQueue> queue;
@end
@implementation G3FGPresent
@end

#if TARGET_OS_OSX
// Test host only: save one generated picture and the two real ones around it.
extern void g3_host_generated(id<MTLTexture> generated,id<MTLTexture> next,id<MTLTexture> before,id<MTLTexture> motion,id<MTLTexture> depth) __attribute__((weak_import));
extern void g3_host_captured(id<MTLTexture> picture,id<MTLTexture> motion,id<MTLTexture> depth,uint64_t ticket,uint64_t frame) __attribute__((weak_import));
#endif
typedef BOOL (^G3FGSubmit)(id<MTLTexture>,id<MTLTexture>,id<CAMetalDrawable>,G3FGPresent *);
@interface G3FrameGeneration : NSObject<CAMetalDisplayLinkDelegate> {
@public
    CAMetalLayer *layer;
    uint64_t generation;
    int screenRate;
    unsigned sourceRate;
    BOOL spatial,temporal;
    id<MTL4FXSpatialScaler> scaler;
    id<MTLComputePipelineState> pin; // set: interpolation from game motion
    NSArray<id<MTLComputePipelineState>> *middle; // clear, mark, fill. nil: MetalFX interpolates
    NSUInteger width, height;
    unsigned inputScale; // motion and depth are this many times smaller
#if TARGET_OS_OSX
    NSScreen *screen;
#endif
    G3FGSubmit submit;
    void (^flowCompleted)(id<MTL4CommitFeedback>);
    void (^failure)(NSString *);
}
- (BOOL)start:(id<MTL4Compiler>)compiler library:(id<MTLLibrary>)library
        source:(unsigned)source target:(int)target error:(NSError **)error;
- (BOOL)capture:(G3PresentRing *)ring picture:(uint64_t)picture time:(double)time interpolate:(BOOL)interpolate;
- (void)fail:(NSString *)message;
- (BOOL)stopped;
- (void)stop;
- (void)stopWithCompletion:(dispatch_block_t)completion;
@end

@implementation G3FrameGeneration {
    dispatch_queue_t _worker;
    id<MTL4CommandQueue> _flowQueue, _presentQueue;
    FgFlow *_flow;
    id<MTL4FXFrameInterpolator> _interpolator;
    id<MTLTexture> _pinMotion, _pinDepth;
    id<MTL4ArgumentTable> _pinArgs, _middleArgs;
    id<MTLBuffer> _marks, _range[G3FGSlots];
    unsigned _rangeNext;
    G3FGJob *_before;
    G3FGSlot *_slots[G3FGSlots];
    NSMutableArray<G3FGJob *> *_jobs;
    // The pairs cycle through a few textures: one set for the session, or a
    // fresh one when it has seen too many. Jobs retain the set they use.
    id<MTLResidencySet> _kept;
    NSMutableSet *_keptItems;
    CAMetalDisplayLink *_metal;
    CADisplayLink *_clock;
    _Atomic bool _stopped, _updatePending;
    _Atomic uint64_t _update, _refreshNS;
    int _rate, _hz, _inFlight;
    BOOL _useLink, _onscreen, _shareOriginal;
    double _interval, _previousTime, _firstOriginal, _lastOriginal, _refreshAt;
    uint64_t _previous, _lastTicket, _seed, _refreshTicket, _skipped;
    id<CAMetalDrawable> _held;
    uint64_t _heldUpdate;
    double _heldTarget, _heldDeadline;
    double _lastUpdate, _lastCapture; // main thread
    unsigned _generated, _originals, _late, _shown, _generatedShown, _shared;
    // A midpoint needs its following original first, plus the GPU time to make
    // it. Hold originals back by whole refreshes until pairs fit, but never
    // show one later than two refreshes after its source interval.
    double _lag, _flowTime, _flowGPU;
    unsigned _lateRun, _flowSamples;
}

- (BOOL)stopped { return atomic_load(&_stopped); }
- (void)stop { [self stopWithCompletion:nil]; }
- (void)stopWithCompletion:(dispatch_block_t)completion {
    atomic_store(&_stopped,true);
    [_metal invalidate]; _metal=nil;
    [_clock invalidate]; _clock=nil;
    if (_worker) dispatch_async(_worker, ^{
        self->_held=nil;
        [self->_jobs removeAllObjects];
        self->_before=nil;
        if (completion) dispatch_async(dispatch_get_main_queue(),completion);
    });
}

- (void)fail:(NSString *)message {
#if TARGET_OS_IOS
    if (g3_mobile_state().generation!=generation) return;
#endif
    if (!atomic_exchange(&_stopped,true)) failure(message);
}

- (void)tick:(CADisplayLink *)link {
    double dt=link.targetTimestamp-link.timestamp;
    if (isfinite(dt) && dt>0 && dt<.1) atomic_store(&_refreshNS,llround(dt*1e9));
}

- (BOOL)start:(id<MTL4Compiler>)compiler library:(id<MTLLibrary>)library
        source:(unsigned)source target:(int)target error:(NSError **)error {
    id<MTLDevice> device=layer.device;
    _worker=dispatch_queue_create("g3.framegen",dispatch_queue_attr_make_with_qos_class(
                                  DISPATCH_QUEUE_SERIAL,QOS_CLASS_USER_INTERACTIVE,0));
    _flowQueue=[device newMTL4CommandQueue];
    _presentQueue=[device newMTL4CommandQueue];
    if (!_flowQueue || !_presentQueue || !library) return NO;
    if (pin) {
        _shareOriginal=g3RenderSwitch("G3_FRAMEGEN_SHARE",true);
        MTLFXFrameInterpolatorDescriptor *d=[MTLFXFrameInterpolatorDescriptor new];
        d.colorTextureFormat=d.outputTextureFormat=MTLPixelFormatBGRA8Unorm;
        d.depthTextureFormat=MTLPixelFormatR32Float;
        d.motionTextureFormat=MTLPixelFormatRG16Float;
        d.outputWidth=width; d.outputHeight=height;
        d.inputWidth=width/inputScale; d.inputHeight=height/inputScale;
        if (!middle) _interpolator=[d newFrameInterpolatorWithDevice:device compiler:compiler];
        G3PlayExtent size={(unsigned)d.inputWidth,(unsigned)d.inputHeight};
        _pinMotion=g3FXTexture(device,MTLPixelFormatRG16Float,size,_interpolator.motionTextureUsage);
        _pinDepth=g3FXTexture(device,MTLPixelFormatR32Float,size,_interpolator.depthTextureUsage);
        MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
        layout.maxTextureBindCount=6;
        _pinArgs=[device newArgumentTableWithDescriptor:layout error:error];
        if (middle) {
            layout.maxBufferBindCount=2;
            _middleArgs=[device newArgumentTableWithDescriptor:layout error:error];
            _marks=[device newBufferWithLength:d.inputWidth*d.inputHeight*4 options:MTLResourceStorageModePrivate];
            for (unsigned i=0;i<G3FGSlots;++i) _range[i]=[device newBufferWithLength:8 options:MTLResourceStorageModeShared];
            if (!_middleArgs || !_marks || !_range[G3FGSlots-1]) return NO;
        }
        if (!(middle || _interpolator) || !_pinMotion || !_pinDepth || !_pinArgs) return NO;
        _interpolator.fence=[device newFence];
    } else {
        _flow=fg_flow_new(device,compiler,library,width,height,error);
        if (!_flow) return NO;
    }
    _jobs=[NSMutableArray arrayWithCapacity:G3FGSlots];
    for (unsigned i=0;i<G3FGSlots;i++) {
        G3FGSlot *s=_slots[i]=[G3FGSlot new];
        MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                width:width height:height mipmapped:NO];
        desc.storageMode=MTLStorageModePrivate;
        desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget|_interpolator.colorTextureUsage;
        s->original=[device newTextureWithDescriptor:desc];
        s->generated=g3FXTexture(device,MTLPixelFormatBGRA8Unorm,(G3PlayExtent){(unsigned)width,(unsigned)height},_interpolator.outputTextureUsage);
        s->allocator=[device newCommandAllocator];
        s->buffer=[device newCommandBuffer];
        if (!s->original || !s->generated || !s->allocator || !s->buffer) return NO;
        if (_flow) {
            [_flow->resident addAllocation:s->original];
            [_flow->resident addAllocation:s->generated];
        }
    }
    if (_flow) [_flow->resident commit];
    sourceRate=source;
    _interval=1./source;
    _rate=target;
    _useLink=source>=60;
    _hz=target;
    if (target==48 || target==80) {
        BOOL exact=screenRate==target;
#if TARGET_OS_IOS
        exact|=screenRate>=120 && UIDevice.currentDevice.userInterfaceIdiom==UIUserInterfaceIdiomPhone;
#endif
        if (!exact) _hz=screenRate;
    }
    if (_useLink) {
        _metal=[[CAMetalDisplayLink alloc] initWithMetalLayer:layer];
        if (!_metal) return NO;
        _metal.delegate=self;
        _lastUpdate=CACurrentMediaTime();
        _metal.preferredFrameLatency=1;
        _metal.preferredFrameRateRange=CAFrameRateRangeMake(_hz,_hz,_hz);
        [_metal addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
    } else {
#if TARGET_OS_IOS
        _clock=[CADisplayLink displayLinkWithTarget:self selector:@selector(tick:)];
#else
        _clock=[screen displayLinkWithTarget:self selector:@selector(tick:)];
#endif
        if (!_clock) return NO;
        _clock.preferredFrameRateRange=CAFrameRateRangeMake(_hz,_hz,_hz);
        [_clock addToRunLoop:NSRunLoop.mainRunLoop forMode:NSRunLoopCommonModes];
    }
    g3RenderLog("framegen source=%u target=%d hz=%d mode=%s flow=%lux%lu share=%d",source,target,_hz,
                _useLink ? "display" : "pairs",(unsigned long)width,(unsigned long)height,_shareOriginal);
    return YES;
}

// The caller holds the ring monitor. Only the short snapshot reads the
// published slot. Do not put the flow search or drawable waits on g_pq4.
- (BOOL)capture:(G3PresentRing *)ring picture:(uint64_t)picture time:(double)time interpolate:(BOOL)interpolate {
    if (atomic_load(&_stopped)) return YES;
    if (time-_lastCapture>1.) _lastUpdate=CACurrentMediaTime();
    _lastCapture=time;
    if (_useLink && CACurrentMediaTime()-_lastUpdate>1.) {
        [self fail:@"Metal display link stopped supplying drawables"];
        return YES;
    }
    G3FGSlot *s=nil;
    for (unsigned i=0;i<G3FGSlots;i++) {
        bool idle=false;
        if (atomic_compare_exchange_strong(&_slots[i]->busy,&idle,true)) { s=_slots[i]; break; }
    }
    if (!s) return YES; // Bounded shedding. The ticket gap invalidates history.
    G3FGJob *job=[G3FGJob new];
    job->slot=s; job->ticket=picture; job->time=time; job->interval=_interval;
    job->interpolate=interpolate;
    G3Picture *source=&ring->g_pring[picture%3];
    job->scene=source->scene;
    id<MTLTexture> image=ring.current;
    const MTLTextureUsage usage=MTLTextureUsageShaderRead|_interpolator.colorTextureUsage;
    // VideoOut publishes only after successful GPU feedback. Share its
    // private scene-sized image with this job, never the logical surface.
    // The fallback still performs the crop/resize for other input sizes.
    if (_shareOriginal && image==source->enhanced && !source->enhancedReader &&
        image.width==width && image.height==height && image.pixelFormat==MTLPixelFormatBGRA8Unorm &&
        (image.usage & usage)==usage) {
        source->enhancedReader=job;
        job->original=image;
        ring->admitted=picture;
        dispatch_async(_worker, ^{
            if (!atomic_load(&self->_stopped)) [self captured:job];
        });
        return YES;
    }
    job->original=s->original;
    G3FGPresent *plan=[G3FGPresent new];
    plan.owner=self;
    plan.queue=ring->g_pq4;
    plan.deadline=INFINITY;
    plan.completed=^(NSError *error) {
        dispatch_async(self->_worker, ^{
            if (atomic_load(&self->_stopped)) return;
            if (error) [self fail:error.description];
            else [self captured:job];
        });
    };
    return submit(ring.current,s->original,nil,plan);
}

- (void)captured:(G3FGJob *)job {
#if TARGET_OS_OSX
    if (pin && g3_host_captured) g3_host_captured(job->original,job->scene ? job->scene->motion : nil,job->scene ? job->scene->motionDepth : nil,job->ticket,job->scene ? job->scene->frame : 0);
#endif
    if (job->original!=job->slot->original) ++_shared;
    [_jobs addObject:job];
    if (!job->interpolate) {
        _previous=0;
        _before=nil;
        [self ready];
        return;
    }
    BOOL reset=!_previous || job->ticket!=_previous+1 || !(job->time>_previousTime) ||
               job->time-_previousTime>1./15;
    G3FGSlot *s=job->slot;
    [s->allocator reset];
    id<MTL4CommandBuffer> cb=s->buffer;
    [cb beginCommandBufferWithAllocator:s->allocator];
    int result=pin ? [self interpolate:job reset:reset commands:cb] :
        fg_flow_encode(cb,_flow,s->original,!reset && _onscreen ? s->generated : nil,job->ticket,_previous,reset);
    [cb endCommandBuffer];
    if (result<0) { [self fail:@"flow encoding failed"]; return; }
    _previous=job->ticket; _previousTime=job->time;
    job->processing=YES;
    job->generated=result>0;
    MTL4CommitOptions *options=[MTL4CommitOptions new];
    [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
        NSError *error=feedback.error;
        if (!error && result>0 && self->flowCompleted)
            self->flowCompleted(feedback);
        dispatch_async(self->_worker, ^{
            job->processing=NO;
#if TARGET_OS_OSX
            if (feedback.GPUEndTime>feedback.GPUStartTime) self->_flowGPU+=feedback.GPUEndTime-feedback.GPUStartTime;
            if (!error && result>0 && g3_host_generated) g3_host_generated(job->slot->generated,job->original,
                job->before ? job->before->original : nil,job->scene ? job->scene->motion : nil,job->scene ? job->scene->motionDepth : nil);
#endif
            job->before=nil;
            self->_flowTime+=CACurrentMediaTime()-job->time;
            ++self->_flowSamples;
            if (error) [self fail:error.description];
            else [self ready];
        });
    }];
    if (!g3CommitMetal4(_flowQueue,&cb,1,options,NO,NULL,nil,nil)) [self fail:@"flow submission failed"];
}

// Returns 1 with a picture between the previous job and this one.
- (int)interpolate:(G3FGJob *)job reset:(BOOL)reset commands:(id<MTL4CommandBuffer>)cb {
    G3FGJob *before=_before;
    G3TemporalSource *scene=job->scene;
    _before=job;
    id<MTLTexture> motion=scene->motion,depth=scene->motionDepth;
    if (motion.width!=width/inputScale || motion.height!=height/inputScale) return 0;
    reset|=!before || scene->cut;
    id<MTLTexture> last=(before ?: job)->original;
    job->before=before;
    NSError *error=nil;
    NSArray<id<MTLTexture>> *textures=@[job->original,last,motion,depth,_pinMotion,_pinDepth];
    for (unsigned i=0;i<6;++i) [_pinArgs setTexture:textures[i].gpuResourceID atIndex:i];
    NSMutableArray<id<MTLAllocation>> *inputs=[NSMutableArray arrayWithArray:textures];
    [inputs addObject:job->slot->generated];
    G3TemporalSource *sceneBefore=before ? before->scene : nil;
    id<MTLTexture> depthBefore=sceneBefore ? sceneBefore->motionDepth : nil;
    if (middle) {
        // A first picture, or one after a picture without motion, has no pair.
        if (depthBefore.width!=depth.width || depthBefore.height!=depth.height) reset=YES;
        else [inputs addObject:depthBefore];
        [inputs addObject:_marks];
        for (unsigned i=0;i<G3FGSlots;++i) [inputs addObject:_range[i]];
    }
    const BOOL keep=g3RenderSwitch("G3_REUSE_PRESENT",false);
    id<MTLResidencySet> set=keep && _keptItems.count<64 ? _kept : nil;
    BOOL fresh=!set;
    if (!set) {
        set=[layer.device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
        if (!set) return -1;
        _kept=keep ? set : nil;
        _keptItems=keep ? [NSMutableSet set] : nil;
    }
    for (id<MTLAllocation> item in inputs) {
        if ([_keptItems containsObject:item]) continue;
        [_keptItems addObject:item];
        [set addAllocation:item];
        fresh=YES;
    }
    if (fresh) [set commit];
    job->resident=set;
    [cb useResidencySet:set];
    id<MTL4ComputeCommandEncoder> enc=[cb computeCommandEncoder];
    if (!enc) return -1;
    orderedCompute(enc);
#if TARGET_OS_OSX
    // Measurement only: what the pair costs without the interpolator.
    static int plain=-1;
    if (plain<0) { const char *probe=getenv("G3_FRAMEGEN_PROBE"); plain=probe && !strcmp(probe,"copy"); }
    if (plain) {
        [enc copyFromTexture:job->original toTexture:job->slot->generated];
        [enc endEncoding];
        return !reset && _onscreen;
    }
#endif
    [enc setComputePipelineState:pin];
    [enc setArgumentTable:_pinArgs];
    [enc dispatchThreads:MTLSizeMake(motion.width,motion.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    [enc barrierAfterStages:MTLStageDispatch beforeQueueStages:MTLStageAll visibilityOptions:MTL4VisibilityOptionDevice];
    [enc endEncoding];
    if (middle) {
        if (reset) return 0;
        id<MTLBuffer> range=_range[_rangeNext++%G3FGSlots];
        float planes[2]={scene->nearPlane,scene->farPlane};
        memcpy(range.contents,planes,sizeof(planes));
        NSArray<id<MTLTexture>> *inputs=@[job->original,last,_pinMotion,_pinDepth,depthBefore,job->slot->generated];
        for (unsigned i=0;i<6;++i) [_middleArgs setTexture:inputs[i].gpuResourceID atIndex:i];
        [_middleArgs setAddress:range.gpuAddress atIndex:0];
        [_middleArgs setAddress:_marks.gpuAddress atIndex:1];
        enc=[cb computeCommandEncoder];
        if (!enc) return -1;
        orderedCompute(enc);
        [enc setArgumentTable:_middleArgs];
        const MTLSize sizes[3]={MTLSizeMake(motion.width*motion.height,1,1),MTLSizeMake(motion.width,motion.height,1),MTLSizeMake(width,height,1)};
        for (unsigned i=0;i<3;++i) {
            if (i) [enc barrierAfterEncoderStages:MTLStageDispatch beforeEncoderStages:MTLStageDispatch visibilityOptions:MTL4VisibilityOptionDevice];
            [enc setComputePipelineState:middle[i]];
            [enc dispatchThreads:sizes[i] threadsPerThreadgroup:i ? MTLSizeMake(8,8,1) : MTLSizeMake(256,1,1)];
        }
        [enc barrierAfterStages:MTLStageDispatch beforeQueueStages:MTLStageAll visibilityOptions:MTL4VisibilityOptionDevice];
        [enc endEncoding];
        return _onscreen;
    }
    id<MTL4FXFrameInterpolator> fx=_interpolator;
    fx.colorTexture=job->original;
    fx.prevColorTexture=last;
    fx.motionTexture=_pinMotion;
    fx.depthTexture=_pinDepth;
    fx.outputTexture=job->slot->generated;
    static float unit=0;
    if (!unit) { const char *s=getenv("G3_FRAMEGEN_UNIT"); unit=s ? strtof(s,NULL) : 1; if (!(unit>0)) unit=1; }
    fx.motionVectorScaleX=fx.motionVectorScaleY=unit;
    fx.jitterOffsetX=fx.jitterOffsetY=0;
    fx.deltaTime=(float)(before && job->time>before->time ? job->time-before->time : job->interval);
    fx.nearPlane=scene->nearPlane; fx.farPlane=scene->farPlane;
    fx.fieldOfView=scene->fov;
    fx.aspectRatio=(float)width/height;
    fx.depthReversed=NO;
    fx.shouldResetHistory=reset;
    [fx encodeToCommandBuffer:cb];
    return !reset && _onscreen;
}

- (void)confirmed:(uint64_t)ticket time:(double)time ideal:(double)ideal {
    if (atomic_load(&_stopped)) return;
    if (!isfinite(time) || time<=0) {
        if (ticket) _skipped=ticket;
        return;
    }
    _shown++;
    if (!ticket) {
        if (!(_generatedShown++)) g3RenderLog("framegen first generated image confirmed");
        return;
    }
    _onscreen=YES;
    if (!_useLink && ticket>_refreshTicket && time>=_refreshAt) {
        // Correct the seed once. Snapping each 24 FPS original accumulates ceil bias.
        if (_seed && ticket>=_seed && ideal>0) {
            if (_lastOriginal>0) _lastOriginal+=time-ideal;
            _seed=0;
        }
        _refreshAt=time; _refreshTicket=ticket;
    }
}

// A negative result keeps the original queued for a later display update.
- (int)present:(G3FGJob *)job original:(BOOL)original drawable:(id<CAMetalDrawable>)drawable
            at:(double)at deadline:(double)deadline {
    if (!_useLink) drawable=[layer nextDrawable];
    if (atomic_load(&_stopped) || drawable.layer!=layer) return 0;
    if (CACurrentMediaTime()>=deadline) return -1;
    uint64_t ticket=original ? job->ticket : 0;
    double ideal=job->originalAt;
    G3FGPresent *p=[G3FGPresent new];
    p.owner=self;
    p.queue=_presentQueue;
    p.picture=ticket; p.at=at; p.deadline=deadline;
    __weak G3FrameGeneration *weak=self;
    p.shown=^(double time) {
        G3FrameGeneration *owner=weak;
        if (owner) dispatch_async(owner->_worker, ^{ [owner confirmed:ticket time:time ideal:ideal]; });
    };
    p.completed=^(NSError *error) {
        (void)job; // Retain both slot textures until the GPU has finished reading.
        dispatch_async(self->_worker, ^{
            self->_inFlight--;
            if (error) [self fail:error.description];
            else [self ready];
        });
    };
    if (!submit(original ? job->original : job->slot->generated,drawable.texture,drawable,p)) return -1;
    ++_inFlight;
    if (original) {
        if (++_originals%120==0)
        {
            g3RenderLog("framegen original_submits=%u generated_submits=%u generated_shown=%u total_shown=%u late=%u ready_ms=%.1f lag_ms=%.1f gpu_ms=%.2f shared=%u",
                        _originals,_generated,_generatedShown,_shown,_late,_flowSamples ? _flowTime*1e3/_flowSamples : 0,_lag*1e3,_flowSamples ? _flowGPU*1e3/_flowSamples : 0,_shared);
            _flowGPU=0; _flowTime=0; _flowSamples=0;
        }
    } else ++_generated;
    return 1;
}

- (void)pumpPairs {
    while (_jobs.count && _inFlight<G3FGInFlight && !atomic_load(&_stopped)) { @autoreleasepool {
        G3FGJob *job=_jobs.firstObject;
        if (job->processing) return;
        if (!job->originalAt) {
            if (_lastOriginal>0 && job->ticket==_lastTicket+1) job->originalAt=_lastOriginal+job->interval;
            else {
                job->originalAt=CACurrentMediaTime()+job->interval;
                _seed=job->ticket;
            }
        }
        double refresh=atomic_load(&_refreshNS)*1e-9;
        if (!refresh) refresh=1./screenRate;
        double original=g3PairTime(job->originalAt,_rate,_refreshAt,refresh);
        if (job->generated) {
            job->generated=NO;
            double mid=g3PairTime(job->originalAt-job->interval/2,_rate,_refreshAt,refresh);
            @autoreleasepool {
                if (![self canPair:job->ticket] || mid>=original || CACurrentMediaTime()>=original || _inFlight>=G3FGInFlight-1 ||
                    [self present:job original:NO drawable:nil at:mid deadline:original]<=0) ++_late;
            }
        }
        int sent=[self present:job original:YES drawable:nil at:original deadline:INFINITY];
        if (sent<0) return;
        [_jobs removeObjectAtIndex:0];
        if (sent) {
            _lastOriginal=CACurrentMediaTime()<job->originalAt ? job->originalAt : 0;
            _lastTicket=job->ticket;
        }
    }}
}

- (BOOL)canPair:(uint64_t)ticket {
    return _lastTicket && ticket==_lastTicket+1 && _skipped!=_lastTicket;
}
- (void)ready {
    if (atomic_load(&_stopped)) return;
    if (!_useLink) { [self pumpPairs]; return; }
    if (!_held) return;
    if (CACurrentMediaTime()>=_heldDeadline || _heldUpdate!=atomic_load(&_update)) {
        _held=nil; return;
    }
    G3FGJob *job=_jobs.firstObject;
    if (!job || !job->generated || job->processing || ![self canPair:job->ticket] || _inFlight>=G3FGInFlight-1) return;
    if (fg_frame_for_update(_heldTarget,1./_hz,_lastOriginal+job->interval,
                            _lastOriginal+job->interval/2,1,1)!=FG_TICK_GENERATED) return;
    job->generated=NO;
    if ([self present:job original:NO drawable:_held at:0 deadline:_heldDeadline]<=0) ++_late;
    _held=nil;
}
- (void)display:(id<CAMetalDrawable>)drawable target:(double)target deadline:(double)deadline update:(uint64_t)update {
    _held=nil;
    if (atomic_load(&_stopped) || !drawable || !isfinite(target) || !(CACurrentMediaTime()<deadline)) return;
    G3FGJob *job=_jobs.firstObject;
    double original=target,mid=INFINITY,refresh=1./_hz;
    if (!job || (job->interpolate && !(_lastOriginal && CACurrentMediaTime()-job->time>=job->interval+2/(double)_hz))) {
        if (!_lastOriginal) {
            if (!job) return;
            if (!_firstOriginal) _firstOriginal=target+_interval/2;
            original=_firstOriginal;
        } else {
            original=_lastOriginal+_interval;
            mid=_lastOriginal+_interval/2;
        }
    }
    BOOL pair=[self canPair:job ? job->ticket : _lastTicket+1] && (!job || job->generated);
    int frame=fg_frame_for_update(target,refresh,original,mid,1,pair);
    if (frame==FG_TICK_ORIGINAL && job && _inFlight<G3FGInFlight) {
        // Missed: finished too late for its refresh, or still on the GPU.
        const BOOL missed=job->interpolate && _onscreen && [self canPair:job->ticket] && (job->generated || job->processing);
        if (job->generated) ++_late;
        job->generated=NO;
        int sent=[self present:job original:YES drawable:drawable at:0 deadline:deadline];
        if (sent<0) return;
        [_jobs removeObjectAtIndex:0];
        if (sent) {
            _lastOriginal=fabs(target-original)<=refresh/2+1e-9 ? original : target;
            _lastTicket=job->ticket;
            _lateRun=missed ? _lateRun+1 : 0;
            const double age=CACurrentMediaTime()-job->time;
            if (_lateRun>=4 && age<job->interval+.9*refresh) {
                _lateRun=0;
                _lag=age+refresh;
                _lastOriginal+=refresh;
                g3RenderLog("framegen hold=%.1f ms ready=%.1f ms",_lag*1e3,_flowSamples ? _flowTime*1e3/_flowSamples : 0);
            }
        }
    } else if (frame==FG_TICK_GENERATED && update==atomic_load(&_update)) {
        _held=drawable; _heldTarget=target; _heldDeadline=deadline; _heldUpdate=update;
        double delay=fmax(0,deadline-CACurrentMediaTime());
        dispatch_after(dispatch_time(DISPATCH_TIME_NOW,(int64_t)(delay*NSEC_PER_SEC)),_worker,^{
            if (self->_heldUpdate==update) self->_held=nil;
        });
        [self ready];
    }
}

- (void)metalDisplayLink:(CAMetalDisplayLink *)link needsUpdate:(CAMetalDisplayLinkUpdate *)update {
    double target=update.targetPresentationTimestamp, deadline=update.targetTimestamp;
    if (link!=_metal || !(CACurrentMediaTime()<deadline)) return;
    if (update.drawable) _lastUpdate=CACurrentMediaTime();
    uint64_t number=atomic_fetch_add(&_update,1)+1;
    if (atomic_exchange(&_updatePending,true)) return;
    id<CAMetalDrawable> drawable=update.drawable;
    dispatch_async(_worker, ^{
        [self display:drawable target:target deadline:deadline update:number];
        atomic_store(&self->_updatePending,false);
    });
}
@end
