// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "SurfaceMap.h"
#include <stdio.h>

#define CHECK(expr) do { \
    if (!(expr)) { fprintf(stderr,"FAIL %s:%d: %s\n",__func__,__LINE__,#expr); return NO; } \
} while (0)

static unsigned dropped;
@interface G3SurfaceProbe : NSObject
@end
@implementation G3SurfaceProbe
- (void)dealloc { ++dropped; }
@end

static BOOL surfaceOwnership(void) {
    G3SurfaceMap map={0};
    g3SurfaceMapReset(&map);
    CHECK(map.n==0 && !map.keys && !map.vals);
    for (uintptr_t key=0;key<10000;key++) CHECK(!g3SurfaceMapGet(&map,key));
    CHECK(map.n==0 && !map.keys && !map.vals); // a miss never allocates or caches nil

    __weak G3SurfaceProbe *old=nil;
    __weak G3SurfaceProbe *replacement=nil;
    @autoreleasepool {
        G3SurfaceProbe *p=[G3SurfaceProbe new];
        old=p;
        g3SurfaceMapPut(&map,0,(id<MTLTexture>)p);
        g3SurfaceMapPut(&map,UINTPTR_MAX,(id<MTLTexture>)p);
    }
    @autoreleasepool {
        CHECK(old && dropped==0 && map.n==2 && g3SurfaceMapGet(&map,0)==(id)old);
    }
    g3SurfaceMapPut(&map,0,nil);
    @autoreleasepool {
        CHECK(!g3SurfaceMapGet(&map,0) && old && map.n==1 && dropped==0);
    }
    @autoreleasepool {
        G3SurfaceProbe *p=[G3SurfaceProbe new];
        replacement=p;
        g3SurfaceMapPut(&map,UINTPTR_MAX,(id<MTLTexture>)p);
        g3SurfaceMapPut(&map,UINTPTR_MAX,(id<MTLTexture>)p); // replacing by itself is safe
    }
    @autoreleasepool {
        CHECK(!old && replacement && dropped==1 && map.n==1);
        CHECK(g3SurfaceMapGet(&map,UINTPTR_MAX)==(id)replacement);
    }
    g3SurfaceMapPut(&map,UINTPTR_MAX,nil);
    CHECK(!replacement && dropped==2 && map.n==0);
    g3SurfaceMapPut(&map,UINTPTR_MAX,nil); // remove an absent key
    CHECK(map.n==0);
    g3SurfaceMapDestroy(&map);
    CHECK(!map.n && !map.cap && !map.keys && !map.vals);
    return YES;
}

static BOOL surfaceChurn(void) {
    G3SurfaceMap map={0};
    g3SurfaceMapReset(&map);
    __weak G3SurfaceProbe *weak=nil;
    @autoreleasepool {
        G3SurfaceProbe *p=[G3SurfaceProbe new];
        weak=p;
        for (uintptr_t i=0;i<257;i++)
            g3SurfaceMapPut(&map,((uintptr_t)1<<40)+i*4096,(id<MTLTexture>)p);
    }
    @autoreleasepool {
        CHECK(map.n==257 && weak);
        for (uintptr_t i=0;i<257;i++)
            CHECK(g3SurfaceMapGet(&map,((uintptr_t)1<<40)+i*4096)==(id)weak);
    }
    for (uintptr_t i=0;i<257;i+=2) g3SurfaceMapPut(&map,((uintptr_t)1<<40)+i*4096,nil);
    @autoreleasepool {
        CHECK(map.n==128 && weak);
        for (uintptr_t i=0;i<257;i++) {
            id<MTLTexture> found=g3SurfaceMapGet(&map,((uintptr_t)1<<40)+i*4096);
            CHECK(i&1 ? found==(id)weak : !found);
        }
    }
    uint8_t *keys=map.keys;
    void **values=map.vals;
    uint32_t cap=map.cap;
    for (uintptr_t i=0;i<10000;i++) CHECK(!g3SurfaceMapGet(&map,((uintptr_t)2<<40)+i));
    CHECK(map.n==128 && map.cap==cap && map.keys==keys && map.vals==values);
    g3SurfaceMapReset(&map);
    CHECK(!weak && dropped==3 && !map.n && !map.keys && !map.vals);
    CHECK(!g3SurfaceMapGet(&map,((uintptr_t)1<<40)+4096));
    g3SurfaceMapReset(&map);
    g3SurfaceMapDestroy(&map);
    g3SurfaceMapDestroy(&map);
    return YES;
}

static BOOL preflightedRenameAtCapacity(void) {
    G3SurfaceMap map={0};
    g3SurfaceMapReset(&map);
    id sentinel=[NSObject new], replacement=[NSObject new];
    for (uintptr_t key=0;key<48;key++) g3SurfaceMapPut(&map,key,sentinel);
    // The generic insertion path would grow a 64-slot map before it replaces
    // the next key. A fully checked adaptive rename must never do so.
    CHECK(map.cap==64 && map.n==48);
    void **values=map.vals;
    for (uint32_t i=0;i<map.cap;i++) if (map.vals[i]) g3SurfaceMapReplaceSlot(&map,i,replacement);
    CHECK(map.vals==values && map.cap==64 && map.n==48);
    for (uintptr_t key=0;key<48;key++) CHECK(g3SurfaceMapGet(&map,key)==replacement);
    g3SurfaceMapDestroy(&map);
    return YES;
}

static BOOL metalTexture(void) {
    id<MTLDevice> device=MTLCreateSystemDefaultDevice();
    CHECK(device);
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
        width:4 height:4 mipmapped:NO];
    id<MTLTexture> first=[device newTextureWithDescriptor:desc], second=[device newTextureWithDescriptor:desc];
    CHECK(first && second && first!=second);
    G3SurfaceMap map={0};
    g3SurfaceMapReset(&map);
    const uintptr_t address=((uintptr_t)1<<36)+256;
    g3SurfaceMapPut(&map,address,first);
    CHECK(g3SurfaceMapGet(&map,address)==first && map.n==1);
    g3SurfaceMapPut(&map,address,second);
    CHECK(g3SurfaceMapGet(&map,address)==second && map.n==1);
    g3SurfaceMapPut(&map,address,nil);
    CHECK(!g3SurfaceMapGet(&map,address) && map.n==0);
    g3SurfaceMapDestroy(&map);
    return YES;
}

static BOOL guestSamples(void) {
    G3TwoSampleSet set={0};
    g3TwoSampleReset(&set);
    // Same low 32 bits, distinct guest addresses. Grow and delete through
    // probe clusters, then reuse the same names with a new sample count.
    const uintptr_t base=0x1800, step=(uintptr_t)1<<32;
    for (unsigned i=0;i<193;i++) {
        uintptr_t address=base+step*i;
        CHECK(!g3HasTwoSamples(&set,address));
        g3SetTwoSamples(&set,address,true);
        g3SetTwoSamples(&set,address,true);
    }
    for (unsigned i=0;i<193;i+=2) g3SetTwoSamples(&set,base+step*i,false);
    for (unsigned i=0;i<193;i++) {
        uintptr_t address=base+step*i;
        CHECK(g3HasTwoSamples(&set,address)==(i%2!=0));
        g3SetTwoSamples(&set,address,i%2==0);
    }
    for (unsigned i=0;i<193;i++) CHECK(g3HasTwoSamples(&set,base+step*i)==(i%2==0));
    g3TwoSampleReset(&set);
    CHECK(!g3HasTwoSamples(&set,base));
    g3SetTwoSamples(&set,base,false);
    g3SetTwoSamples(&set,base,true);
    CHECK(g3HasTwoSamples(&set,base));
    g3TwoSampleReset(&set);
    return YES;
}

int main(void) {
    @autoreleasepool {
        if (!guestSamples() || !surfaceOwnership() || !surfaceChurn() || !preflightedRenameAtCapacity() || !metalTexture()) return 1;
        puts("PASS: Mac surface map ownership, replacement, removal and misses");
        return 0;
    }
}
