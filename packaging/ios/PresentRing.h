// SPDX-License-Identifier: GPL-2.0-or-later
// Apple adaptation of nxnative's DM_PRESENT_QUEUE and present_copy. See
// third_party/nxnative/README.md for the exact MIT-licensed source ranges.
#pragma once
#import <Metal/Metal.h>
#include <time.h>
#import "PresentRingError.h"
#include "VideoColor.h"
#include <stdlib.h>

#import <objc/runtime.h>

// Only a separate, scaled-to-logical VideoOut resolve has a closed set of
// writers. Tie their state to the allocation, not the reusable guest index.
// The replay worker marks each write before encoding. Ordered completion
// accounts for every write, including several resolves in one submission.
@class G3TemporalSource;
@interface G3ScanoutWrites : NSObject {
    unsigned _pending;
    BOOL _ready;
}
@property(atomic,strong) G3TemporalSource *temporal;
+ (instancetype)track:(id<MTLTexture>)texture;
+ (instancetype)forTexture:(id<MTLTexture>)texture;
- (void)beginWrite;
- (BOOL)finishWrite;
- (BOOL)invalidate;
- (BOOL)ready;
@end

@implementation G3ScanoutWrites
static const char g3ScanoutKey;
+ (instancetype)track:(id<MTLTexture>)texture {
    G3ScanoutWrites *state=[self new];
    objc_setAssociatedObject(texture,&g3ScanoutKey,state,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    return state;
}
+ (instancetype)forTexture:(id<MTLTexture>)texture {
    return texture ? objc_getAssociatedObject(texture,&g3ScanoutKey) : nil;
}
- (void)beginWrite {
    @synchronized(self) { ++_pending; _ready=NO; }
}
- (BOOL)finishWrite {
    @synchronized(self) {
        if (!_pending) return NO;
        --_pending;
        _ready=(_pending==0);
        return YES;
    }
}
- (BOOL)invalidate {
    @synchronized(self) {
        _ready=NO;
        return !_pending;
    }
}
// Caller holds this allocation's monitor through synchronous copy feedback.
- (BOOL)ready { return _ready; }
@end

// One serial VideoOut producer, one display consumer. The display can redraw
// the same picture multiple times, so each read needs a distinct ticket.
typedef struct {
    id<MTLTexture> tex;
    // The logical copy remains intact for screenshots, guest reads and tests.
    id<MTLTexture> enhanced;
    // The latest enhanced picture can be read directly by frame generation.
    // This job outlives all its GPU reads, including the next interpolation.
    __weak id enhancedReader;
    BOOL spatialAfterTemporal;
    id scene; // G3TemporalSource with motion, for the frame interpolator
    id<MTLBuffer> backing;
    id<MTL4CommandBuffer> cb;
    id<MTL4CommandAllocator> allocator;
    // Only the serial VideoOut copy reads these. The presentation queue
    // samples tex with its own table and residency set.
    id<MTLTexture> view;
    id<MTLBuffer> colorBuffer;
    id<MTL4ArgumentTable> args;
    id<MTLResidencySet> resident;
    uint64_t lastRead;
} G3Picture;

// nxnative present_copy (0c679a9:39329–39345). GNM applies a channel
// swizzle and gamma on the way into the slot, so cache the input view.
// Replace the residency set when the source changes. The previous copy
// has completed before reserveWrite returns its allocator and arguments.
static inline BOOL g3PictureBindings(G3Picture *slot,id<MTLTexture> view,G3VideoColor color,NSError **error) {
    id<MTLDevice> device=slot->tex.device;
    if (!view || !device) return NO;
    if (!slot->args) {
        MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
        layout.maxTextureBindCount=2;
        layout.maxBufferBindCount=1;
        slot->args=[device newArgumentTableWithDescriptor:layout error:error];
    }
    if (!slot->colorBuffer) slot->colorBuffer=[device newBufferWithLength:sizeof(color) options:MTLResourceStorageModeShared];
    if (!slot->args || !slot->colorBuffer.contents) return NO;
    if (view!=slot->view || !slot->resident) {
        id<MTLResidencySet> set=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
        if (!set) return NO;
        [set addAllocation:slot->colorBuffer];
        [set addAllocation:slot->tex];
        [set addAllocation:view.parentTexture ?: view];
        [set commit];
        [slot->args setTexture:view.gpuResourceID atIndex:0];
        [slot->args setTexture:slot->tex.gpuResourceID atIndex:1];
        [slot->args setAddress:slot->colorBuffer.gpuAddress atIndex:0];
        slot->resident=set;
        slot->view=view;
    }
    *(G3VideoColor *)slot->colorBuffer.contents=color;
    return YES;
}

// Benchmark-only linear surfaces, following nxnative's buffer-backed texture
// views. Each slot has an independent shared allocation and aligned row pitch.
static BOOL g3BenchmarkPictures(MTLTextureDescriptor *d,id<MTLDevice> device,
                                id<MTLTexture> __strong textures[3],id<MTLBuffer> __strong buffers[3]) {
    if (!d || !device.hasUnifiedMemory || ![device supportsFamily:MTLGPUFamilyApple1] ||
        d.pixelFormat!=MTLPixelFormatBGRA8Unorm || d.storageMode!=MTLStorageModeShared ||
        d.textureType!=MTLTextureType2D || d.sampleCount!=1 || d.mipmapLevelCount!=1 ||
        d.arrayLength!=1 || d.depth!=1 || !d.width || !d.height || d.width>NSUIntegerMax/4) return NO;
    NSUInteger alignment=[device minimumLinearTextureAlignmentForPixelFormat:d.pixelFormat];
    NSUInteger bytes=d.width*4;
    if (!alignment || bytes>NSUIntegerMax-(alignment-1)) return NO;
    NSUInteger row=((bytes+alignment-1)/alignment)*alignment;
    if (row>NSUIntegerMax/d.height || row*d.height>device.maxBufferLength) return NO;
    for (unsigned i=0;i<3;i++) {
        buffers[i]=[device newBufferWithLength:row*d.height options:MTLResourceStorageModeShared];
        if (!buffers[i] || buffers[i].storageMode!=MTLStorageModeShared || !buffers[i].contents) return NO;
        textures[i]=[buffers[i] newTextureWithDescriptor:d offset:0 bytesPerRow:row];
        if (!textures[i] || textures[i].buffer!=buffers[i] || textures[i].bufferOffset!=0 ||
            textures[i].bufferBytesPerRow!=row || textures[i].storageMode!=MTLStorageModeShared) return NO;
    }
    return YES;
}

@interface G3PresentRing : NSObject {
@public
    G3Picture g_pring[3];
    id<MTLSharedEvent> g_pring_ev, g_pres_ev;
    dispatch_queue_t _presentFeedback;
    id<MTL4CommandQueue> g_pq4;
    uint64_t picture, read, admitted;
    double publishedAt;
    // Keep the last confirmed frame available during VideoOut reconfiguration.
    id<MTLTexture> published, publishedRaw;
}
- (BOOL)open:(id<MTLDevice>)device;
- (BOOL)open:(id<MTLDevice>)device error:(NSError **)error;
- (BOOL)resize:(MTLTextureDescriptor *)descriptor device:(id<MTLDevice>)device;
- (BOOL)resize:(MTLTextureDescriptor *)descriptor device:(id<MTLDevice>)device error:(NSError **)error;
- (G3Picture *)reserveWrite;
- (void)waitForReaders:(G3Picture *)slot on:(id<MTL4CommandQueue>)queue;
- (BOOL)copyFrom:(id<MTLTexture>)source into:(G3Picture *)slot gameQueue:(id<MTL4CommandQueue>)game
       submitAndWait:(BOOL (^)(id<MTL4CommandQueue>))copy;
- (void)publishOn:(id<MTL4CommandQueue>)queue;
- (void)publishCompleted;
- (id<MTLTexture>)current;
- (uint64_t)nextPicture:(BOOL)buffered;
- (id<MTLTexture>)textureForPicture:(uint64_t)ticket;
- (void)beginRead:(uint64_t)ticket;
- (void)finishRead:(uint64_t)ticket presenting:(BOOL)presenting;
@end

@implementation G3PresentRing
- (BOOL)open:(id<MTLDevice>)device { return [self open:device error:NULL]; }
- (BOOL)open:(id<MTLDevice>)device error:(NSError **)error {
    // Same nxnative present_queue.inc objects/QoS; gather them first, so
    // a failed creation never publishes a partly initialized presenter.
    @synchronized(self) {
        if (g_pq4) return YES;
        dispatch_queue_attr_t attr=dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL,QOS_CLASS_USER_INTERACTIVE,0);
        // Match nxnative: one dedicated feedback queue per creation attempt.
        dispatch_queue_t feedback=dispatch_queue_create("dm.nvn.mtl4-present-feedback",attr);
        MTL4CommandQueueDescriptor *desc=[MTL4CommandQueueDescriptor new];
        desc.feedbackQueue=feedback;
        NSError *driverError=nil;
        id<MTL4CommandQueue> queue=[device newMTL4CommandQueueWithDescriptor:desc error:&driverError];
        // The descriptor exposes an assign feedback slot. Detach it after
        // queue creation and retain the dispatch queue with the live ring.
        desc.feedbackQueue=nil;
        if (!queue) return g3RingFailure(error,G3RingQueue,@"显示队列",driverError);
        id<MTL4CommandBuffer> commands[3]={};
        for (unsigned i=0;i<3;i++) {
            commands[i]=[device newCommandBuffer];
            if (!commands[i]) return g3RingFailure(error,G3RingCommandBuffer,@"显示命令缓冲区",nil);
        }
        id<MTLSharedEvent> ready=[device newSharedEvent], done=[device newSharedEvent];
        if (!ready || !done) return g3RingFailure(error,G3RingEvent,@"显示同步事件",nil);
        for (unsigned i=0;i<3;i++) g_pring[i].cb=commands[i];
        g_pring_ev=ready;
        g_pres_ev=done;
        _presentFeedback=feedback;
        g_pq4=queue;
        return YES;
    }
}
- (BOOL)resize:(MTLTextureDescriptor *)descriptor device:(id<MTLDevice>)device {
    return [self resize:descriptor device:device error:NULL];
}
- (BOOL)resize:(MTLTextureDescriptor *)descriptor device:(id<MTLDevice>)device error:(NSError **)error {
    // Old textures are retained by the in-flight display completion closures.
    @synchronized(self) {
        id<MTLTexture> textures[3]={};
        id<MTLBuffer> buffers[3]={};
        id<MTL4CommandAllocator> allocators[3]={};
        if (descriptor) {
            BOOL requested=getenv("G3_BENCH_NO_AUTO_CAPTURE")!=NULL &&
                !getenv("G3_BENCH_TEXTURE_READBACK");
            BOOL linear=requested && g3BenchmarkPictures(descriptor,device,textures,buffers);
            if (requested) NSLog(@"Mac benchmark VideoOut: %@",linear ? @"shared buffer-backed textures" : @"ordinary texture fallback");
            for (unsigned i=0;i<3;i++) {
                if (!linear) {
                    textures[i]=[device newTextureWithDescriptor:descriptor];
                    buffers[i]=nil;
                }
                if (!textures[i]) return g3RingFailure(error,G3RingTexture,@"显示纹理",nil);
                textures[i].label=@"GNM VideoOut copy";
                allocators[i]=g_pring[i].allocator ?: [device newCommandAllocator];
                if (!allocators[i]) return g3RingFailure(error,G3RingAllocator,@"显示命令分配器",nil);
            }
        }
        // Retain the last published image, never select a newly allocated
        // slot as the previous image of the old size.
        admitted=picture;
        for (unsigned i=0;i<3;i++) {
            G3Picture *p=&g_pring[i];
            p->tex=textures[i];
            p->enhanced=nil;
            p->backing=buffers[i];
            if (descriptor) p->allocator=allocators[i];
            p->view=nil;
            p->resident=nil;
        }
    }
    return YES;
}
- (G3Picture *)reserveWrite {
    @synchronized(self) {
        G3Picture *next=&g_pring[(picture+1)%3];
        if (!next->tex) return NULL;
        // VideoOut waits for the previous copy's feedback before returning.
        // The separate display queue may still be sampling that copy.
        [next->allocator reset];
        return next;
    }
}
// The next slot cannot acquire new readers until publication. Enqueue the
// wait on the actual copy queue, never on an unrelated game submission.
- (void)waitForReaders:(G3Picture *)slot on:(id<MTL4CommandQueue>)queue {
    if (slot->lastRead) [queue waitForEvent:g_pres_ev value:slot->lastRead];
}
- (BOOL)copyFrom:(id<MTLTexture>)source into:(G3Picture *)slot gameQueue:(id<MTL4CommandQueue>)game
       submitAndWait:(BOOL (^)(id<MTL4CommandQueue>))copy {
    // Hold only this allocation until GPU feedback. Another slot can be
    // written concurrently. No lock survives into refresh pacing.
    G3ScanoutWrites *writes=[G3ScanoutWrites forTexture:source];
    if (writes) @synchronized(writes) {
        if (writes.ready) {
            [self waitForReaders:slot on:g_pq4];
            return copy(g_pq4);
        }
    }
    [self waitForReaders:slot on:game];
    return copy(game);
}
- (void)publishOn:(id<MTL4CommandQueue>)queue {
    @synchronized(self) {
        [queue signalEvent:g_pring_ev value:++picture];
        publishedAt=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)*1e-9;
        publishedRaw=g_pring[picture%3].tex;
        published=g_pring[picture%3].enhanced ?: publishedRaw;
    }
}
// Only after successful GPU feedback for this copy. Signaling on the
// game queue at the publication deadline would put this ready picture
// behind unrelated work that was submitted while waiting for the beat.
- (void)publishCompleted {
    @synchronized(self) {
        g_pring_ev.signaledValue=++picture;
        publishedAt=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)*1e-9;
        publishedRaw=g_pring[picture%3].tex;
        published=g_pring[picture%3].enhanced ?: publishedRaw;
    }
}
// The caller holds the ring monitor from source selection to finishRead.
// No CPU-side GPU wait or drawable acquisition occurs under that monitor.
- (id<MTLTexture>)current { return published; }
// nxnative present FIFO: consume the older of two pending snapshots.
// A longer backlog drops everything before that pair. Neither slot is
// (picture+1)%3, which the producer may already be writing without the lock.
- (uint64_t)nextPicture:(BOOL)buffered {
    return buffered && picture-admitted>1 ? picture-1 : picture;
}
- (id<MTLTexture>)textureForPicture:(uint64_t)ticket {
    return ticket==picture ? published : (g_pring[ticket%3].enhanced ?: g_pring[ticket%3].tex);
}
- (void)beginRead:(uint64_t)ticket {
    if (ticket) [g_pq4 waitForEvent:g_pring_ev value:ticket];
}
- (void)finishRead:(uint64_t)ticket presenting:(BOOL)presenting {
    // Only a committed display submission consumes the snapshot. Readback
    // always sees the newest image without draining the display FIFO.
    if (presenting) admitted=ticket;
    g_pring[ticket%3].lastRead=++read;
    [g_pq4 signalEvent:g_pres_ev value:read];
}
@end
