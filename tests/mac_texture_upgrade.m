// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "TextureUpgrade.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

enum { W=16, H=16, MIPS=3, SLICES=2, ROW=256, PLANE=ROW*H, TOTAL=PLANE*MIPS*SLICES };
enum Failure { NoFailure, InitialVersion, Allocation, Requested, Alias, PreEncodeVersion, Encoding, PostEncodeVersion };
static NSUInteger offset(NSUInteger s, NSUInteger l) { return (s*MIPS+l)*PLANE; }
static MTLSize sizeFor(NSUInteger l) { return MTLSizeMake(W>>l,H>>l,1); }
static MTLOrigin zero(void) { return MTLOriginMake(0,0,0); }

static id<MTLTexture> requestedView(id<MTLTexture> base, MTLPixelFormat format) {
    return [base newTextureViewWithPixelFormat:format textureType:base.textureType
        levels:NSMakeRange(0,base.mipmapLevelCount) slices:NSMakeRange(0,base.arrayLength) swizzle:base.swizzle];
}

static id<MTLTexture> makeRoot(id<MTLDevice> d) {
    MTLTextureDescriptor *desc=[MTLTextureDescriptor new];
    desc.textureType=MTLTextureType2DArray; desc.pixelFormat=MTLPixelFormatRGBA8Unorm;
    desc.width=W; desc.height=H; desc.depth=1; desc.arrayLength=SLICES; desc.mipmapLevelCount=MIPS;
    desc.storageMode=MTLStorageModePrivate; desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
    id<MTLTexture> base=[d newTextureWithDescriptor:desc];
    assert(base && g3TextureUpgradeEligible(base) && !(base.usage&MTLTextureUsagePixelFormatView));
    return base;
}

static id<MTLTexture> child(id<MTLTexture> base) {
    return [base newTextureViewWithPixelFormat:base.pixelFormat textureType:MTLTextureType2DArray
        levels:NSMakeRange(1,1) slices:NSMakeRange(1,1)
        swizzle:MTLTextureSwizzleChannelsMake(MTLTextureSwizzleBlue,MTLTextureSwizzleGreen,
                                              MTLTextureSwizzleRed,MTLTextureSwizzleAlpha)];
}

static void checkFailures(id<MTLDevice> device,id<MTLTexture> base,id<MTLTexture> alias) {
    for (enum Failure f=InitialVersion; f<=PostEncodeVersion; ++f) {
        id<MTLTexture> fixed=makeRoot(device);
        NSArray *original=@[base,alias];
        NSArray *input=f==Alias ? @[base,alias,fixed] : original;
        __block NSArray *published=original;
        __block unsigned validate=0, allocate=0, request=0, encode=0, publish=0;
        id<MTLTexture> result=g3TextureUpgradeView(base,MTLPixelFormatRGBA8Uint,input,
            ^id<MTLTexture>(MTLTextureDescriptor *desc) {
                ++allocate; return f==Allocation ? nil : [device newTextureWithDescriptor:desc];
            }, ^id<MTLTexture>(id<MTLTexture> newBase,MTLPixelFormat format) {
                ++request; return f==Requested ? nil : requestedView(newBase,format);
            }, ^BOOL{
                ++validate;
                return !(f==InitialVersion || (f==PreEncodeVersion && validate==2) ||
                    (f==PostEncodeVersion && validate==3));
            }, ^BOOL(id<MTLTexture> old,id<MTLTexture> next,NSArray *pins) {
                ++encode; assert(old==base && next!=old && [pins containsObject:old] && [pins containsObject:next]);
                return f!=Encoding;
            }, ^(id<MTLTexture> next,NSArray *names) {
                ++publish; assert(next); published=names;
            });
        assert(!result && !publish && published==original && published[0]==base && published[1]==alias);
        assert(validate==(f==PostEncodeVersion ? 3u : f>=PreEncodeVersion ? 2u : 1u));
        assert(allocate==(f!=InitialVersion) && request==(f>=Requested) && encode==(f>=Encoding));
    }
}

static void upload(id<MTL4CommandBuffer> cmds,id<MTLBuffer> source,id<MTLTexture> to) {
    id<MTL4ComputeCommandEncoder> e=[cmds computeCommandEncoder]; assert(e);
    orderedCompute(e);
    for (NSUInteger s=0;s<SLICES;++s) for (NSUInteger l=0;l<MIPS;++l) {
        MTLSize size=sizeFor(l);
        [e copyFromBuffer:source sourceOffset:offset(s,l) sourceBytesPerRow:ROW sourceBytesPerImage:ROW*size.height
            sourceSize:size toTexture:to destinationSlice:s destinationLevel:l destinationOrigin:zero()];
    }
    [e endEncoding];
}

static void download(id<MTL4ComputeCommandEncoder> e,id<MTLTexture> from, NSUInteger s, NSUInteger l,
                     id<MTLBuffer> to,NSUInteger dst,MTLSize size) {
    [e copyFromTexture:from sourceSlice:s sourceLevel:l sourceOrigin:zero() sourceSize:size
        toBuffer:to destinationOffset:dst destinationBytesPerRow:ROW destinationBytesPerImage:ROW*size.height];
}

static void fill(id<MTLBuffer> src) {
    for (NSUInteger s=0;s<SLICES;++s) for (NSUInteger l=0;l<MIPS;++l) {
        MTLSize z=sizeFor(l);
        for (NSUInteger y=0;y<z.height;++y) for (NSUInteger x=0;x<z.width;++x) {
            uint8_t *p=(uint8_t *)src.contents+offset(s,l)+y*ROW+x*4;
            p[0]=(uint8_t)(7+60*s+x); p[1]=(uint8_t)(19+49*l+y);
            p[2]=(uint8_t)(9+s*3+l+x+y); p[3]=(uint8_t)(201-x-y);
        }
    }
}

static void samePlane(id<MTLBuffer> a, NSUInteger ao, id<MTLBuffer> b, NSUInteger bo, MTLSize z) {
    for (NSUInteger y=0;y<z.height;++y)
        assert(!memcmp((uint8_t *)a.contents+ao+y*ROW,(uint8_t *)b.contents+bo+y*ROW,z.width*4));
}

int main(void) { @autoreleasepool {
    id<MTLDevice> d=MTLCreateSystemDefaultDevice();
    if (![d supportsFamily:MTLGPUFamilyMetal4] || ![d supportsFamily:MTLGPUFamilyApple5]) return 77;
    id<MTL4CommandQueue> queue=[d newMTL4CommandQueue]; id<MTL4CommandBuffer> cmds=[d newCommandBuffer];
    id<MTL4CommandAllocator> allocator=[d newCommandAllocator];
    id<MTLResidencySet> set=[d newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    id<MTLBuffer> src=[d newBufferWithLength:TOTAL options:MTLResourceStorageModeShared];
    id<MTLBuffer> dst=[d newBufferWithLength:TOTAL+2*PLANE options:MTLResourceStorageModeShared];
    id<MTLSharedEvent> gate=[d newSharedEvent];
    assert(queue && cmds && allocator && set && src && dst && gate);
    fill(src); memset(dst.contents,0xa9,dst.length);
    [set addAllocation:src]; [set addAllocation:dst];
    [cmds beginCommandBufferWithAllocator:allocator]; [cmds useResidencySet:set];
    __block NSArray *pins=nil;
    __weak id<MTLTexture> weakOld=nil;
    __weak id<MTLTexture> weakAlias=nil;
    @autoreleasepool {
        id<MTLTexture> base=makeRoot(d), alias=child(base);
        assert(alias && alias.parentRelativeLevel==1 && alias.parentRelativeSlice==1);
        weakOld=base; weakAlias=alias;
        checkFailures(d,base,alias);
        upload(cmds,src,base);
        __block NSArray *published=@[base,alias];
        __block unsigned count=0;
        id<MTLTexture> view=g3TextureUpgradeView(base,MTLPixelFormatRGBA8Uint,published,
            ^id<MTLTexture>(MTLTextureDescriptor *desc){return [d newTextureWithDescriptor:desc];},
            ^id<MTLTexture>(id<MTLTexture> texture,MTLPixelFormat format){return requestedView(texture,format);},
            ^BOOL{return YES;},
            ^BOOL(id<MTLTexture> old,id<MTLTexture> next,NSArray *retain) {
                if (!g3TextureCopyUsageUpgrade(cmds,set,old,next)) return NO;
                pins=retain; return YES;
            },
            ^(id<MTLTexture> next,NSArray *names) {
                assert(next!=base && (next.usage&MTLTextureUsagePixelFormatView) && names[0]==next);
                ++count; published=names;
            });
        assert(count==1 && view && view.pixelFormat==MTLPixelFormatRGBA8Uint && view.parentTexture==published[0]);
        id<MTLTexture> newAlias=published[1];
        assert(newAlias.parentTexture==published[0] && newAlias.parentRelativeSlice==1 && newAlias.parentRelativeLevel==1);
        assert(newAlias.swizzle.red==MTLTextureSwizzleBlue && newAlias.swizzle.blue==MTLTextureSwizzleRed);
        id<MTL4ComputeCommandEncoder> e=[cmds computeCommandEncoder]; assert(e);
        orderedCompute(e);
        for (NSUInteger s=0;s<SLICES;++s) for (NSUInteger l=0;l<MIPS;++l)
            download(e,view,s,l,dst,offset(s,l),sizeFor(l));
        [e endEncoding];

        // Update only the new generation. Read both generations in the same
        // ordered following encoder, using a differently laid out documented
        // R32Uint view for the new RGBA8 storage, not merely a color-space twin.
        id<MTLTexture> scalarView=requestedView(published[0],MTLPixelFormatR32Uint);
        assert(scalarView && scalarView.pixelFormat==MTLPixelFormatR32Uint);
        pins=[pins arrayByAddingObject:scalarView];
        id<MTL4ComputeCommandEncoder> write=[cmds computeCommandEncoder]; assert(write);
        orderedCompute(write);
        MTLSize changed=sizeFor(1);
        [write copyFromBuffer:src sourceOffset:offset(0,1) sourceBytesPerRow:ROW sourceBytesPerImage:ROW*changed.height
            sourceSize:changed toTexture:published[0] destinationSlice:1 destinationLevel:1 destinationOrigin:zero()];
        [write endEncoding];
        id<MTL4ComputeCommandEncoder> read=[cmds computeCommandEncoder]; assert(read);
        orderedCompute(read);
        download(read,base,1,1,dst,TOTAL,changed);
        download(read,scalarView,1,1,dst,TOTAL+PLANE,changed);
        [read endEncoding];
    }
    assert(weakOld && weakAlias && [pins containsObject:weakOld] && [pins containsObject:weakAlias]);
    [cmds endCommandBuffer]; [set commit];
    MTL4CommitOptions *opts=[MTL4CommitOptions new];
    dispatch_semaphore_t done=dispatch_semaphore_create(0);
    __block unsigned completions=0;
    [opts addFeedbackHandler:^(id<MTL4CommitFeedback> result){
        assert(!result.error && pins);
        pins=nil; ++completions; dispatch_semaphore_signal(done);
    }];
    [queue waitForEvent:gate value:1];
    [queue commit:&cmds count:1 options:opts];
    assert(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,25*NSEC_PER_MSEC))!=0);
    assert(gate.signaledValue==0 && weakOld && weakAlias && ((uint8_t *)dst.contents)[0]==0xa9);
    gate.signaledValue=1;
    // Effect and retirement callback occur without any subsequent GPU submission.
    assert(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))==0);
    assert(completions==1 && !pins);
    for (NSUInteger s=0;s<SLICES;++s) for (NSUInteger l=0;l<MIPS;++l)
        samePlane(src,offset(s,l),dst,offset(s,l),sizeFor(l));
    samePlane(src,offset(1,1),dst,TOTAL,sizeFor(1));
    samePlane(src,offset(0,1),dst,TOTAL+PLANE,sizeFor(1));
    puts("PASS: 7 no-publication faults; 6 exact mip/slice readbacks; R32Uint new and unchanged old generations in one encoder; held GPU gate and completion without later submission");
    return 0;
} }
