// SPDX-License-Identifier: GPL-2.0-or-later
// Real Metal 4 queues and the production ring/comparator, with synthetic pixels.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "PresentRing.h"
#import "PixelCompare.h"
#import "QueueOrder.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); return NO; } } while (0)
enum { Width=7, Height=5, Row=Width*4, Bytes=Row*Height };

// Fail the third allocation after two successful ones to exercise the real
// all-or-nothing fallback, including allocator/ordinary-texture creation.
@interface PartialDevice : NSObject
@property(nonatomic,strong) id<MTLDevice> base;
@property(nonatomic) unsigned attempts;
@property(nonatomic) BOOL noUnifiedMemory;
@end
@implementation PartialDevice
- (BOOL)hasUnifiedMemory { return !_noUnifiedMemory; }
- (BOOL)supportsFamily:(MTLGPUFamily)family { (void)family; return YES; }
- (NSUInteger)minimumLinearTextureAlignmentForPixelFormat:(MTLPixelFormat)format {
    return [_base minimumLinearTextureAlignmentForPixelFormat:format];
}
- (NSUInteger)maxBufferLength { return _base.maxBufferLength; }
- (id<MTLBuffer>)newBufferWithLength:(NSUInteger)length options:(MTLResourceOptions)options {
    if (++_attempts==3) return nil;
    return [_base newBufferWithLength:length options:options];
}
- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)descriptor {
    return [_base newTextureWithDescriptor:descriptor];
}
- (id<MTL4CommandAllocator>)newCommandAllocator { return [_base newCommandAllocator]; }
@end

static BOOL equalResult(G3PixelCompare *comparison,id<MTLTexture> texture,BOOL changed,BOOL direct) {
    BOOL observed=NO,usedDirect=NO;
    return [comparison compare:texture different:&observed direct:&usedDirect] &&
        observed==changed && usedDirect==direct;
}

static void setPixels(id<MTLTexture> texture,const uint8_t *pixels) {
    [texture replaceRegion:MTLRegionMake2D(0,0,texture.width,texture.height) mipmapLevel:0
                withBytes:pixels bytesPerRow:texture.width*4];
}

static BOOL sendPixels(id<MTLDevice> device,G3PresentRing *ring,id<MTL4CommandQueue> queue,
                       id<MTLTexture> source,G3Picture **slot) {
    *slot=[ring reserveWrite];
    if (!*slot) return NO;
    [ring waitForReaders:*slot on:queue];
    NSError *error=nil;
    id<MTLResidencySet> set=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    if (!set) return NO;
    // Match scanout exactly: the texture view itself is the allocation added.
    [set addAllocation:(*slot)->tex]; [set addAllocation:source]; [set commit];
    id<MTL4CommandBuffer> commands=(*slot)->cb;
    [commands beginCommandBufferWithAllocator:(*slot)->allocator];
    [commands useResidencySet:set];
    id<MTL4ComputeCommandEncoder> copy=[commands computeCommandEncoder];
    if (!copy) return NO;
    orderedCompute(copy);
    [copy copyFromTexture:source toTexture:(*slot)->tex];
    [copy endEncoding];
    [commands endCommandBuffer];
    id<MTL4CommandBuffer> batch[]={commands};
    [queue commit:batch count:1];
    [ring publishOn:queue];
    return [ring->g_pring_ev waitUntilSignaledValue:ring->picture timeoutMS:5000];
}

static BOOL clearPicture(id<MTLDevice> device,G3PresentRing *ring,id<MTL4CommandQueue> queue,G3Picture **slot) {
    *slot=[ring reserveWrite];
    if (!*slot) return NO;
    [ring waitForReaders:*slot on:queue];
    NSError *error=nil;
    id<MTLResidencySet> set=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    if (!set) return NO;
    [set addAllocation:(*slot)->tex]; [set commit];
    id<MTL4CommandBuffer> commands=(*slot)->cb;
    [commands beginCommandBufferWithAllocator:(*slot)->allocator];
    [commands useResidencySet:set];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=(*slot)->tex;
    pass.colorAttachments[0].loadAction=MTLLoadActionClear;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    pass.colorAttachments[0].clearColor=MTLClearColorMake(0,0,1,1);
    id<MTL4RenderCommandEncoder> render=[commands renderCommandEncoderWithDescriptor:pass];
    if (!render) return NO;
    orderedRender(render);
    [render endEncoding];
    [commands endCommandBuffer];
    id<MTL4CommandBuffer> batch[]={commands};
    [queue commit:batch count:1];
    [ring publishOn:queue];
    return [ring->g_pring_ev waitUntilSignaledValue:ring->picture timeoutMS:5000];
}

static BOOL run(id<MTLDevice> device) {
    G3PresentRing *ring=[G3PresentRing new];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    CHECK(ring && queue && [ring open:device]);
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                 width:Width height:Height mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageRenderTarget|MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite;
    unsetenv("G3_BENCH_NO_AUTO_CAPTURE");
    CHECK([ring resize:desc device:device]);
    for (unsigned i=0;i<3;i++) CHECK(!ring->g_pring[i].backing && !ring->g_pring[i].tex.buffer);
    puts("PASS: normal texture");

    setenv("G3_BENCH_NO_AUTO_CAPTURE","1",1);
    MTLTextureDescriptor *unsupported=[desc copy];
    unsupported.pixelFormat=MTLPixelFormatRGBA8Unorm;
    CHECK([ring resize:unsupported device:device]);
    for (unsigned i=0;i<3;i++) CHECK(!ring->g_pring[i].backing && !ring->g_pring[i].tex.buffer);
    PartialDevice *partial=[PartialDevice new]; partial.base=device;
    partial.noUnifiedMemory=YES;
    CHECK([ring resize:desc device:(id<MTLDevice>)partial] && partial.attempts==0);
    for (unsigned i=0;i<3;i++) CHECK(!ring->g_pring[i].backing && !ring->g_pring[i].tex.buffer);
    partial.noUnifiedMemory=NO;
    CHECK([ring resize:desc device:(id<MTLDevice>)partial] && partial.attempts==3);
    for (unsigned i=0;i<3;i++) CHECK(!ring->g_pring[i].backing && !ring->g_pring[i].tex.buffer);
    CHECK([ring resize:desc device:device]);
    for (unsigned i=0;i<3;i++) {
        CHECK(ring->g_pring[i].backing && ring->g_pring[i].tex.buffer==ring->g_pring[i].backing);
        for (unsigned j=0;j<i;j++) CHECK(ring->g_pring[i].backing!=ring->g_pring[j].backing);
    }
    puts("PASS: benchmark ring");
    uint8_t pixels[Bytes]; memset(pixels,0x11,sizeof(pixels));
    id<MTLTexture> source=[device newTextureWithDescriptor:desc];
    CHECK(source && !source.buffer);
    setPixels(source,pixels);
    G3PixelCompare *compare=[G3PixelCompare new];
    G3Picture *slot=NULL;
    CHECK(sendPixels(device,ring,queue,source,&slot));
    CHECK(equalResult(compare,slot->tex,YES,YES));
    CHECK(sendPixels(device,ring,queue,source,&slot));
    CHECK(equalResult(compare,slot->tex,NO,YES));
    pixels[Bytes-1]^=0x7f; // last byte of the last pixel
    setPixels(source,pixels);
    CHECK(sendPixels(device,ring,queue,source,&slot));
    CHECK(equalResult(compare,slot->tex,YES,YES));
    CHECK(sendPixels(device,ring,queue,source,&slot)); // first slot is reused
    CHECK(equalResult(compare,slot->tex,NO,YES));
    puts("PASS: GPU and pixel comparison");

    // Modifying the former ring slot must not modify the saved previous frame.
    memset(slot->backing.contents,0xaa,slot->backing.length);
    CHECK(equalResult(compare,source,NO,NO));
    pixels[Row+5]^=1;
    setPixels(source,pixels);
    CHECK(equalResult(compare,source,YES,NO));
    CHECK(equalResult(compare,source,NO,NO));
    CHECK(sendPixels(device,ring,queue,source,&slot));
    CHECK(equalResult(compare,slot->tex,NO,YES));
    // A manually padded view checks that padding is never considered pixels.
    NSUInteger align=[device minimumLinearTextureAlignmentForPixelFormat:MTLPixelFormatBGRA8Unorm];
    CHECK(align && Row<NSUIntegerMax-align);
    NSUInteger pitch=((Row+align-1)/align+1)*align;
    id<MTLBuffer> padded=[device newBufferWithLength:align+pitch*Height options:MTLResourceStorageModeShared];
    id<MTLTexture> view=[padded newTextureWithDescriptor:desc offset:align bytesPerRow:pitch];
    CHECK(view && pitch>Row && view.bufferOffset==align);
    memset(padded.contents,0x55,padded.length);
    for (NSUInteger y=0;y<Height;y++) memcpy((uint8_t *)padded.contents+align+y*pitch,pixels+y*Row,Row);
    CHECK(equalResult(compare,view,NO,YES));
    for (NSUInteger y=0;y<Height;y++) memset((uint8_t *)padded.contents+align+y*pitch+Row,0xff,pitch-Row);
    CHECK(equalResult(compare,view,NO,YES));
    ((uint8_t *)padded.contents)[align+4*pitch+Row-1]^=1;
    CHECK(equalResult(compare,view,YES,YES));
    puts("PASS: padded and mixed paths");

    // The ring is also used as a render-pass clear target on empty flips.
    CHECK(clearPicture(device,ring,queue,&slot));
    CHECK(equalResult(compare,slot->tex,YES,YES));
    NSUInteger clearPitch=slot->tex.bufferBytesPerRow;
    const uint8_t *clear=slot->backing.contents;
    for (NSUInteger y=0;y<Height;y++) for (NSUInteger x=0;x<Width;x++) {
        const uint8_t *p=clear+y*clearPitch+x*4;
        CHECK(p[0]==255 && p[1]==0 && p[2]==0 && p[3]==255);
    }
    CHECK(clearPicture(device,ring,queue,&slot));
    CHECK(equalResult(compare,slot->tex,NO,YES));

    // Same total byte length but a different shape is a new frame.
    MTLTextureDescriptor *resized=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                    width:Height height:Width mipmapped:NO];
    resized.storageMode=MTLStorageModeShared;
    resized.usage=desc.usage;
    id<MTLTexture> last=[ring current];
    id<MTLBuffer> lastBacking=last.buffer;
    CHECK([ring resize:resized device:device]);
    CHECK([ring current]==last && last.buffer==lastBacking && lastBacking.contents);
    CHECK(equalResult(compare,last,NO,YES));
    for (unsigned i=0;i<3;i++) CHECK(ring->g_pring[i].backing && ring->g_pring[i].tex.width==Height);
    id<MTLTexture> other=[device newTextureWithDescriptor:resized];
    CHECK(other);
    setPixels(other,pixels);
    CHECK(equalResult(compare,other,YES,NO));
    CHECK(equalResult(compare,other,NO,NO));
    unsetenv("G3_BENCH_NO_AUTO_CAPTURE");
    CHECK([ring resize:desc device:device]);
    for (unsigned i=0;i<3;i++) CHECK(!ring->g_pring[i].backing);
    puts("PASS: resize");
    return YES;
}

int main(void) {
    @autoreleasepool {
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
            fprintf(stderr,"A Metal 4 device is required\n"); return 77;
        }
        printf("Metal device: %s\n",device.name.UTF8String);
        return run(device) ? 0 : 1;
    }
}
