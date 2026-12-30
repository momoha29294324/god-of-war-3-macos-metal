// SPDX-License-Identifier: GPL-2.0-or-later
#import <Metal/Metal.h>
#import <objc/runtime.h>
#import "MetalReplay.h"
#import "ReplayTiming.h"
#import "SurfaceMap.h"
#import "LiveShader.h"
#include "TextureReduction.h"
#include "TileLayout.h"
#include "DualColorLayout.h"
#include "AirNativeDualPadded.h"
#include <stdatomic.h>
#import "TextureUsage.h"
#import "TextureUpgrade.h"
#import "DepthResolve.h"
#import "TextureOwnerState.h"
#import "Bootstrap.h"
#import "PassPlanner.h"
#import "QueueOrder.h"
#import "OwnerHelpers.inc"
#include "GeometryPass.inc"
#include <string.h>
#include <time.h>

// This fixture links MetalReplay without the Submit.c producer.
_Thread_local G3ProducerTimes g3ProducerTimes;

enum { SmallTargets=0x10000, SceneTarget=0x40000 };
static uintptr_t remap=0x100;
static uintptr_t aliasShift;
static uint64_t generation=2;
static BOOL failMapping, movingMapping;
static unsigned finishMappingOnRead;
static uint8_t physicalBytes[1u<<16];
enum { DualWidth=1564,DualHeight=720,DualPitch=1664,DualBytes=DualPitch*768*8,DualBase=0x200000 };
static unsigned dualReads,changeOnRead;
static BOOL dualPattern,dualUniform,dualRemap;
G3PlayExtent g3PlayBoundExtent(void) { return (G3PlayExtent){DualWidth,DualHeight}; }
bool g3ReadDualPixel(uintptr_t address,size_t bytes,G3DualPixel *result) { abort(); }
bool g3PlayDualLease(uintptr_t a,uintptr_t b,uintptr_t src,size_t bytes,G3DualPixel *result) {
    if (a!=0x1000000 || b!=0x2000000 || src!=DualBase || bytes!=DualBytes || !result) return false;
    if (dualRemap) generation+=2;
    *result=(G3DualPixel){0xff123456,dualUniform};
    return true;
}
bool g3ReadMappedBand(uintptr_t address,uint64_t physical,void *out,size_t length) {
    if (length!=DualPitch*64*8 || address<DualBase || address-DualBase>DualBytes-length) return 0;
    generation+=2; // unrelated edits between bands are harmless
    if (++dualReads==changeOnRead || physical!=address-DualBase) return false;
    unsigned *words=out;
    if (dualPattern) {
        for (unsigned i=0;i<length/4;i++) words[i]=(unsigned)(physical/4+i)*2654435761u;
        return true;
    }
    memset(out,0,length);
    if (address==DualBase) {
        words[0]=words[32768/4]=0xff990011;
        words[806484/4]=0x12345678; // padding
    } else if (address==DualBase+DualBytes-length) {
        words[(10165180+32768)%length/4]=0xffffffff;
    }
    return 1;
}
unsigned gow3_ios_slot(uintptr_t address) { (void)address; return 16; }
uint64_t runtime_memory_metal_generation(void) { return generation; }
int runtime_memory_metal_window(uintptr_t address,uint64_t bytes,uint64_t *physical,uint64_t *capacity) {
    if (movingMapping) generation+=2;
    if (finishMappingOnRead && !--finishMappingOnRead) ++generation;
    if (failMapping || !bytes) return -1;
    *capacity=1<<24;
    if (address==DualBase && bytes<=DualBytes) { *physical=0; return 0; }
    if (address>=SmallTargets && address<=SceneTarget) {
        *physical=address;
        return 0;
    }
    if (address<0x1000 || address>0x3000) return -1;
    *physical=address<0x2000 ? remap+address-0x1000 : remap+aliasShift+address-0x2000;
    return 0;
}

// These virtual addresses deliberately alias the same byte array. The
// extracted production publisher writes through this mapping; no test-side
// texture invalidation is performed when its deferred action completes.
int runtime_memory_write_backing_tracked(uintptr_t address,const void *bytes,uint64_t length,uint64_t *result) {
    uint64_t physical,capacity;
    if (!bytes || runtime_memory_metal_window(address,length,&physical,&capacity)<0 ||
        physical>sizeof(physicalBytes) || length>sizeof(physicalBytes)-physical) return 0;
    memcpy(physicalBytes+physical,bytes,(size_t)length);
    *result=physical;
    // A different MMU mutation before notification must not evict disjoint targets.
    generation+=2;
    return 1;
}
void g3_submit_failed(void) { abort(); }
void gow3_ios_post_stop(const char *reason) { fprintf(stderr,"unexpected stop: %s\n",reason); abort(); }
void gow3_ios_eop(void) { abort(); }
uint64_t runtime_read_tsc(void) { abort(); }
uint64_t runtime_tsc_frequency(void) { abort(); }
#include "OwnerPublish.inc"

#define G3_SURFACE_GET(a) g3SurfaceMapGet(&_surfaceMap,(a))
#define G3_SURFACE_PUT(a,t) g3SurfaceMapPut(&_surfaceMap,(a),(t))
#define G3_SURFACE_REMOVE(a) G3_SURFACE_PUT(a,nil)
#define G3_SURFACE_COUNT (_surfaceMap.n)
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"owner invariant line %d: %s\n",__LINE__,#x); return NO; } } while (0)

#define g3ProcessHeadroom() (-1LL)
#define g3RenderLog(...) do { fprintf(stderr,__VA_ARGS__); fputc('\n',stderr); } while (0)

@interface RenderProbe : NSObject
@property(nonatomic) id<MTLDevice> device;
@property(nonatomic) unsigned attempts;
@end
@implementation RenderProbe
- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)desc {
    return ++_attempts==1 ? nil : [_device newTextureWithDescriptor:desc];
}
@end

@interface OwnerFixture : NSObject {
    id<MTLDevice> _device;
    G3MetalReplay *_replay;
    G3SurfaceMap _surfaceMap;
    G3PlayExtent _guestSize, _scene;
    BOOL _traceRejectedColor;
    G3TextureUsageMode _textureUsageMode;
    BOOL _textureApple5,_textureUsageTrace,_traceFetch,_singleSample,_strictWaits,_pendingDepth;
    uint64_t _textureAllocated,_textureMinimal,_textureReused,_textureUpgrades,_textureUpgradeBytes,_textureUpgradeAliases,_textureUpgradeRejected;
    id<MTLTexture> _targets[16];
    NSMapTable *_resolvedSources;
    NSMutableDictionary<NSNumber *,NSNumber *> *_resolvedEpochs,*_stencilAddresses;
    NSMutableDictionary<NSNumber *,id<MTLTexture>> *_resolved;
    G3TwoSampleSet _twoSampleSurfaces;
    G3Pass *_pass;
    G3DepthResolve _depthResolve;
}
- (BOOL)exercise:(id<MTLDevice>)device recording:(BOOL)recording;
- (BOOL)ownership:(id<MTLDevice>)device mode:(G3TextureUsageMode)mode recording:(BOOL)recording;
@end

@implementation OwnerFixture
- (void)dealloc {
    g3SurfaceMapDestroy(&_surfaceMap);
    g3TwoSampleReset(&_twoSampleSurfaces);
}
- (BOOL)landClear:(NSError **)error { (void)error; abort(); }
- (BOOL)updateScanout:(unsigned)slot error:(NSError **)error { (void)slot; (void)error; abort(); }
#include "OwnerFinish.inc"
#include "TextureOwnership.inc"
#include "OwnerResolve.inc"
#include "OwnerCopy.inc"

- (BOOL)exercise:(id<MTLDevice>)device recording:(BOOL)recording {
    // A boundary must land an unjoined depth draw once, with no colors.
    G3Pass *pending=[G3Pass new];
    __block unsigned starts=0;
    pending->openDepth=^BOOL(G3Pass *batch,id<MTLTexture> first,id<MTLTexture> second) {
        ++starts;
        return batch && !first && !second;
    };
    CHECK(g3LandParticleDepth(pending,nil,nil));
    CHECK(g3LandParticleDepth(pending,nil,nil) && starts==1 && !pending->openDepth);
    NSError *error=nil;
    remap=0x100; generation=2; failMapping=movingMapping=NO; finishMappingOnRead=0;
    _device=device;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    _replay=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    CHECK(_replay && (!recording || [_replay enableRecording]));
    g3SurfaceMapReset(&_surfaceMap);
    g3TwoSampleReset(&_twoSampleSurfaces);
    _textureUsageMode=G3TextureAdaptive;
    _textureApple5=YES;
    _resolved=[NSMutableDictionary new]; _resolvedEpochs=[NSMutableDictionary new];
    _resolvedSources=[NSMapTable strongToWeakObjectsMapTable];
    _stencilAddresses=[NSMutableDictionary new];

    MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
         width:8 height:8 mipmapped:NO];
    d.storageMode=MTLStorageModePrivate; d.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
    // A fullscreen indexed composite can precede the first Metal write.
    // Use the padded 1564x720 layout and read back both sample planes.
    _guestSize=g3PlayBoundExtent();
    uint32_t c[0x330]={0};
    c[0x8e]=c[0x8f]=255;
    c[0x319]=c[0x328]=207u|(207u<<20);
    c[0x31a]=c[0x329]=DualBytes/512-1;
    c[0x31d]=0x1ca; c[0x32c]=0x1ce;
    c[0x327]=0x2000000>>8; c[0x32b]=0x28e28;
    G3Draw composite={.context=c,.address=0x1000000,.width=DualWidth,.height=DualHeight,
                      .format=0x28e28,.color_samples=1};
    uint32_t sceneTex[8]={DualBase>>8,0x24au<<20,(DualWidth-1)|((DualHeight-1)<<14),
                          0xe4e10f2e,(DualPitch-1)<<13};
    id<MTLTexture> output=[device newTextureWithDescriptor:[MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB width:DualWidth height:DualHeight mipmapped:NO]];
    dualReads=changeOnRead=0;
    id<MTLTexture> sceneImage=[self indexedGuestColor:sceneTex draw:&composite target:output];
    CHECK(sceneImage && dualReads==12 && !G3_SURFACE_GET(DualBase));
    uint32_t pixel=0;
    [sceneImage getBytes:&pixel bytesPerRow:4 fromRegion:MTLRegionMake2D(DualWidth-1,DualHeight-1,1,1) mipmapLevel:0];
    CHECK(pixel==0x80bcbcbc);
    dualUniform=YES;
    id<MTLTexture> scaledTarget=[device newTextureWithDescriptor:[MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:1172 height:540 mipmapped:NO]];
    g3TagScene(scaledTarget,_guestSize);
    sceneImage=[self indexedGuestColor:sceneTex draw:&composite target:scaledTarget];
    CHECK(sceneImage.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB && dualReads==12);
    CHECK(sceneImage.width==1172 && sceneImage.height==540 && g3Matches(sceneImage,DualWidth,DualHeight));
    [sceneImage getBytes:&pixel bytesPerRow:4 fromRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0];
    CHECK(pixel==0xff123456);
    dualRemap=YES;
    CHECK(![self indexedGuestColor:sceneTex draw:&composite target:output]);
    dualRemap=dualUniform=NO;
    sceneTex[3]^=1;
    CHECK(![self indexedGuestColor:sceneTex draw:&composite target:output]);
    sceneTex[3]^=1;
    c[0x329]--;
    CHECK(![self indexedGuestColor:sceneTex draw:&composite target:output]);
    c[0x329]++;
    CHECK(dualReads==12);
    // A direct fetch is safe only for the reflected slot, current shape
    // and a source distinct from every live attachment (including views).
    MTLTextureDescriptor *ms=[d copy];
    ms.pixelFormat=MTLPixelFormatBGRA8Unorm;
    ms.textureType=MTLTextureType2DMultisample;
    ms.sampleCount=2;
    ms.usage|=MTLTextureUsagePixelFormatView;
    id<MTLTexture> source=[device newTextureWithDescriptor:ms];
    CHECK(source);
    G3_SURFACE_PUT(0x3000,source);
    G3Stage stage={.images=1};
    uint32_t *t=stage.descriptors;
    t[0]=0x30; t[1]=10u<<20; t[2]=7|(7<<14); t[3]=(14u<<28)|(1<<16);
    _pass=[G3Pass new];
    CHECK(![self needsResolve:&stage direct:1]);
    CHECK([self needsResolve:&stage direct:2]);
    _pass.base=source;
    CHECK([self needsResolve:&stage direct:1]);
    _pass.base=nil;
    _pass.secondary=[source newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB];
    CHECK(_pass.secondary && [self needsResolve:&stage direct:1]);
    _pass.secondary=nil;
    t[2]++;
    CHECK([self needsResolve:&stage direct:1]);
    t[2]--;
    t[3]+=1<<16;
    CHECK([self needsResolve:&stage direct:1]);
    t[3]-=1<<16;
    G3_SURFACE_REMOVE(0x3000);
    CHECK([self needsResolve:&stage direct:1]);
    _pass=nil;
    id<MTLTexture> old=[device newTextureWithDescriptor:d], replacement=[device newTextureWithDescriptor:d];
    CHECK(old && replacement);
    CHECK([self installAdaptiveSurface:old address:0x1000 bytes:256 upgradeable:YES]);
    CHECK(![self indexedGuestColor:sceneTex draw:&composite target:output] && dualReads==12);
    // Even an unregistered source must not shadow a valid physical alias.
    CHECK(![_replay dualColorBacking:0x2000 bytes:512 physical:NULL]);
    CHECK([_replay dualColorBacking:0x1400 bytes:512 physical:NULL]==generation);
    // The original allocation is still live. A partial remap and a live
    // GPU owner at the new VA must both prevent the uniform clear path.
    CHECK(![_replay dualColorBacking:0x1000 bytes:512 physical:NULL]);
    remap+=128; generation+=2;
    CHECK(![_replay dualColorBacking:0x1000 bytes:512 physical:NULL]);
    remap+=1024; generation+=2;
    CHECK([_replay dualColorBacking:0x1000 bytes:512 physical:NULL]==generation);
    CHECK([_replay registerTextureTarget:0x2000 bytes:256 owner:nil]);
    CHECK([_replay registerTextureTarget:0x1200 bytes:256 owner:nil]);
    CHECK([_replay independentFill:0x1200 depth:0x2000 stencil:0x1100]);
    // 0x2xxx aliases 0x1xxx. Test exact boundaries and a one-byte
    // intrusion of the final mip into each plane of the pending pass.
    CHECK([_replay motionMaterial:0x2140 bytes:192 color:0x1200 depth:0x2000 stencil:0x1100]);
    CHECK(![_replay motionMaterial:0x2140 bytes:193 color:0x1200 depth:0x2000 stencil:0x1100]);
    CHECK(![_replay motionMaterial:0x213f bytes:1 color:0x1200 depth:0x2000 stencil:0x1100]);
    CHECK(![_replay motionMaterial:0x10ff bytes:1 color:0x1200 depth:0x2000 stencil:0x1100]);
    CHECK(![_replay motionMaterial:0x2140 bytes:192 color:0x1200 depth:0x2000 stencil:0]);
    CHECK(![_replay motionMaterial:0x3500 bytes:192 color:0x1200 depth:0x2000 stencil:0x1100]);
    movingMapping=YES;
    CHECK(![_replay motionMaterial:0x2140 bytes:192 color:0x1200 depth:0x2000 stencil:0x1100]);
    movingMapping=NO;
    CHECK(![_replay independentFill:0x1200 depth:0x2000 stencil:0x11ff]);
    CHECK(![_replay independentFill:0x1200 depth:0x2000 stencil:0x2200]);
    CHECK(![_replay independentFill:0x1200 depth:0x2000 stencil:0]);
    CHECK(![_replay independentFill:0x1200 depth:0x1200 stencil:0x1100]);
    CHECK(![_replay independentFill:0x1200 depth:0x1800 stencil:0x1100]);
    CHECK([_replay registerTextureTarget:0x2080 bytes:512 owner:nil]);
    CHECK(![_replay independentFill:0x1200 depth:0x2080 stencil:0x1800]);
    movingMapping=YES;
    CHECK(![_replay independentFill:0x1200 depth:0x2000 stencil:0x1100]);
    movingMapping=NO;
    [_replay forget:@0x2080];
    [_replay forget:@0x1200];
    CHECK(![_replay dualColorBacking:0x1000 bytes:512 physical:NULL]);
    [_replay forget:@0x2000];
    movingMapping=YES;
    CHECK(![_replay dualColorBacking:0x1000 bytes:512 physical:NULL]);
    movingMapping=NO; remap=0x100; generation+=2;
    CHECK([self validColorSource:old address:0x1000]);
    // Warm both attachment lookups. A replacement at the same address
    // must evict both hints, and a hit still observes remaps and stores.
    {
        G3ColorStatus color;
        G3DepthOwnerState depth;
        CHECK([_replay registerTextureTarget:0x2800 bytes:256 owner:old]);
        for (unsigned i=0;i<2;i++) {
            CHECK([_replay validTextureTarget:0x2800 owner:old status:&color]);
            CHECK([_replay validDepthAt:0x2800 owner:&depth]);
        }
        CHECK([_replay registerTextureTarget:0x2800 bytes:256 owner:replacement]);
        CHECK(![_replay validTextureTarget:0x2800 owner:old status:&color] && color.cause==G3ColorOwnerMismatch);
        CHECK([_replay validTextureTarget:0x2800 owner:replacement status:&color]);
        CHECK([_replay validDepthAt:0x2800 owner:&depth]);
        aliasShift=0x400; generation+=2;
        CHECK(![_replay validTextureTarget:0x2800 owner:replacement status:&color] && color.owner==G3DepthOwnerRemapped);
        CHECK(![_replay validDepthAt:0x2800 owner:&depth] && depth==G3DepthOwnerRemapped);
        aliasShift=0; generation+=2;
        CHECK([_replay validDepthAt:0x2800 owner:&depth]);
        CHECK([_replay registerTextureTarget:0x1800 bytes:256 owner:old]);
        [_replay storedTextureTarget:0x1800 owner:old];
        CHECK(![_replay validDepthAt:0x2800 owner:&depth] && depth==G3DepthOwnerInvalidated);
        CHECK(![_replay validTextureTarget:0x2800 owner:replacement status:&color] && color.cause==G3ColorTargetStore);
        [_replay forget:@0x2800];
        CHECK(![_replay validDepthAt:0x2800 owner:&depth] && depth==G3DepthOwnerUnregistered);
        CHECK(![_replay validTextureTarget:0x2800 owner:replacement status:&color] && color.cause==G3ColorNoWrite);
        [_replay forget:@0x1800];
    }
    // Exercise the production upload on a real Metal texture at native
    // resolution and with a larger physical scene. Check both end pixels.
    G3Draw dual={.width=DualWidth,.height=DualHeight,.tex_pitch=DualPitch,.color_source=DualBase};
    G3DualStage failure;
    for (unsigned scale=1;scale<=2;scale++) {
        MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB
                                     width:DualWidth*scale height:DualHeight*scale mipmapped:NO];
        id<MTLTexture> target=[device newTextureWithDescriptor:desc];
        dualReads=changeOnRead=0;
        id<MTLTexture> image=[self newTiledDualColor:&dual target:target bytes:DualBytes physical:0 failure:&failure];
        CHECK(image && image.width==target.width && image.height==target.height && dualReads==12);
        unsigned word=0;
        [image getBytes:&word bytesPerRow:4 fromRegion:MTLRegionMake2D(scale-1,scale-1,1,1) mipmapLevel:0];
        CHECK(word==0xff990011);
        [image getBytes:&word bytesPerRow:4 fromRegion:MTLRegionMake2D(target.width-1,target.height-1,1,1) mipmapLevel:0];
        CHECK(word==0x80bcbcbc);
        [image getBytes:&word bytesPerRow:4 fromRegion:MTLRegionMake2D(target.width-1,0,1,1) mipmapLevel:0];
        CHECK(!word);
        dualReads=0; changeOnRead=2;
        CHECK(![self newTiledDualColor:&dual target:target bytes:DualBytes physical:0 failure:&failure]);
        CHECK(failure==G3DualRead && dualReads==2);
        CHECK(![self newTiledDualColor:&dual target:target bytes:DualBytes-1 physical:0 failure:&failure]);
        CHECK(failure==G3DualLayout && dualReads==2);
    }
    // Use the native upload as the oracle for every scaled pixel, including
    // mixed samples, skipped bands, multiple flushes and the partial tail.
    dualPattern=YES;
    changeOnRead=0;
    const unsigned sizes[][2]={{DualWidth,DualHeight},{1172,540},{1601,777},{313,7},{1564,1440}};
    NSMutableData *native=[NSMutableData dataWithLength:DualWidth*DualHeight*4];
    for (unsigned i=0;i<sizeof sizes/sizeof sizes[0];i++) @autoreleasepool {
        unsigned width=sizes[i][0],height=sizes[i][1];
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB
                                                   width:width height:height mipmapped:NO];
        dualReads=0;
        id<MTLTexture> image=[self newTiledDualColor:&dual target:[device newTextureWithDescriptor:d]
                                              bytes:DualBytes physical:0 failure:&failure];
        CHECK(image && dualReads==12);
        NSMutableData *out=i ? [NSMutableData dataWithLength:width*height*4] : native;
        [image getBytes:out.mutableBytes bytesPerRow:width*4 fromRegion:MTLRegionMake2D(0,0,width,height) mipmapLevel:0];
        const unsigned *src=native.bytes,*dst=out.bytes;
        for (unsigned y=0;y<height;y++) {
            unsigned row=(2*y+1)*DualHeight/(2*height);
            for (unsigned x=0;x<width;x++)
                CHECK(dst[y*width+x]==src[row*DualWidth+(2*x+1)*DualWidth/(2*width)]);
        }
    }
    dualPattern=NO;
    _pass=[G3Pass new]; _pass->videoSlot=16;
    _pass.base=old;
    _pass->logicalColor=(G3PlayExtent){16,12};
    CHECK(g3PassSize(_pass,old).width==16 && g3PassSize(_pass,old).height==12);
    CHECK(g3PassSize(_pass,replacement).width==8);
    _pass.depth=replacement;
    _pass->logicalDepth=(G3PlayExtent){32,24};
    CHECK(g3PassSize(_pass,replacement).height==24);
    _pass.depth=nil;
    id<MTLTexture> firstView=[self colorView:old address:0x1000 format:old.pixelFormat swizzle:YES];
    CHECK(firstView && firstView.parentTexture==old);
    CHECK([self colorView:old address:0x1000 format:old.pixelFormat swizzle:YES]==firstView);
    CHECK(g3PassBGR(_pass,replacement,old.pixelFormat).parentTexture==replacement);
    CHECK(g3PassBGR(_pass,old,MTLPixelFormatRGBA8Unorm_sRGB).pixelFormat==MTLPixelFormatRGBA8Unorm_sRGB);
    CHECK(g3PassBGR(_pass,old,old.pixelFormat)==firstView);
    MTLTextureDescriptor *cubeDesc=[MTLTextureDescriptor textureCubeDescriptorWithPixelFormat:old.pixelFormat
                                                                                         size:8 mipmapped:NO];
    cubeDesc.usage=MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
    id<MTLTexture> cube=[device newTextureWithDescriptor:cubeDesc],otherCube=[device newTextureWithDescriptor:cubeDesc];
    id<MTLTexture> array=g3PassCubeArray(_pass,cube);
    CHECK(array && array.textureType==MTLTextureType2DArray && array.arrayLength==6);
    CHECK(g3PassCubeArray(_pass,cube)==array && g3PassCubeArray(_pass,otherCube).parentTexture==otherCube);
    CHECK(array.parentTexture==cube && g3PassCubeArray(nil,cube).parentTexture==cube);
    MTLTextureDescriptor *volumeDesc=[cubeDesc copy];
    volumeDesc.textureType=MTLTextureType3D;
    volumeDesc.depth=4;
    id<MTLTexture> volume=[device newTextureWithDescriptor:volumeDesc];
    id<MTLTexture> abgr=g3PassVolumeABGR(_pass,volume);
    CHECK(abgr && abgr.parentTexture==volume && abgr.swizzle.red==MTLTextureSwizzleAlpha &&
          abgr.swizzle.alpha==MTLTextureSwizzleRed && g3PassVolumeABGR(_pass,volume)==abgr);
    CHECK(g3PassVolumeABGR([G3Pass new],volume)!=abgr);
    _resolved[@0x1000]=old; _resolvedEpochs[@0x1000]=@1; [_resolvedSources setObject:old forKey:@0x1000];
    failMapping=YES;
    CHECK(![self installAdaptiveSurface:replacement address:0x1000 bytes:256 upgradeable:YES]);
    failMapping=NO;
    CHECK(G3_SURFACE_GET(0x1000)==old && _resolved[@0x1000]==old && [_replay valid:@0x1000]);

    // Simulate the guest video thread completing an unrelated MMU map
    // while the cached color allocation has the same full physical backing.
    ++generation; finishMappingOnRead=1;
    CHECK([self validColorSource:old address:0x1000] && !(generation&1));
    ++generation;
    CHECK(![self validColorSource:old address:0x1000]); // permanently odd
    CHECK(![self colorView:old address:0x1000 format:old.pixelFormat swizzle:YES]);
    _pass=nil;
    ++generation;
    CHECK([self validColorSource:old address:0x1000]);
    ++generation; finishMappingOnRead=1;
    CHECK([self installAdaptiveSurface:replacement address:0x1700 bytes:256 upgradeable:YES]);
    CHECK([self validColorSource:replacement address:0x1700]);
    G3_SURFACE_REMOVE(0x1700);
    [_replay forget:@0x1700];
    movingMapping=YES; generation+=2;
    CHECK(![self validColorSource:old address:0x1000]);
    CHECK(![self installAdaptiveSurface:replacement address:0x1000 bytes:256 upgradeable:YES]);
    movingMapping=NO;
    CHECK([self validColorSource:old address:0x1000] && G3_SURFACE_GET(0x1000)==old);

    // A stray virtual alias and a differently sized physical subrange are
    // not the full, registered owner. No format upgrade may publish either.
    G3_SURFACE_PUT(0x2000,old);
    CHECK(![self adaptiveUpgradeView:old address:0x1000 format:MTLPixelFormatRGBA8Uint swizzle:NO]);
    CHECK(G3_SURFACE_GET(0x1000)==old && _resolved[@0x1000]==old);
    G3_SURFACE_REMOVE(0x2000);
    CHECK([_replay track:@0x2010 kind:G3TargetRange address:0x2010 bytes:16]);
    G3_SURFACE_PUT(0x2010,old);
    CHECK(![self adaptiveUpgradeView:old address:0x1000 format:MTLPixelFormatRGBA8Uint swizzle:NO]);
    CHECK(G3_SURFACE_GET(0x1000)==old && G3_SURFACE_GET(0x2010)==old);
    G3_SURFACE_REMOVE(0x2010);
    [_replay forget:@0x2010];

    CHECK([_replay begin:&error]);
    [_replay.residency addAllocation:old];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=old;
    pass.colorAttachments[0].loadAction=MTLLoadActionClear;
    pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    pass.colorAttachments[0].clearColor=MTLClearColorMake(1,0,1,1);
    _pass=[G3Pass new]; _pass->videoSlot=16; _pass.base=old; _pass->colorAddress=0x1000;
    _pass.encoder=[_replay.commands renderCommandEncoderWithDescriptor:pass];
    _pass.objects=[NSMutableArray arrayWithObject:old];
    CHECK(_pass.encoder);
    G3TextureTargetStamp stampBefore={0},stampAfter={0};
    CHECK([_replay textureTargetStamp:&stampBefore address:0x1000]);
    id<MTLTexture> view=[self adaptiveUpgradeView:old address:0x1000 format:MTLPixelFormatRGBA8Uint swizzle:NO];
    if (!view) {
        BOOL live=[_replay textureTargetStamp:&stampAfter address:0x1000];
        fprintf(stderr,"upgrade rejected: pass_open=%d owner_live=%d lastWrite=%llu->%llu\n", _pass!=nil,live,stampBefore.lastWrite,stampAfter.lastWrite);
    }
    CHECK(view && !_pass && G3_SURFACE_GET(0x1000)!=old && !_resolved[@0x1000] && !_resolvedEpochs[@0x1000]);
    id<MTLBuffer> check=[device newBufferWithLength:4096 options:MTLResourceStorageModeShared];
    [_replay.residency addAllocation:check];
    id<MTL4ComputeCommandEncoder> copy=[_replay.commands computeCommandEncoder];
    CHECK(copy);
    [copy barrierAfterQueueStages:MTLStageAll beforeStages:MTLStageBlit visibilityOptions:MTL4VisibilityOptionDevice];
    for (NSUInteger i=0;i<2;++i) {
        id<MTLTexture> source=i ? G3_SURFACE_GET(0x1000) : old;
        [copy copyFromTexture:source sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                   sourceSize:MTLSizeMake(8,8,1) toBuffer:check destinationOffset:i*2048
         destinationBytesPerRow:256 destinationBytesPerImage:2048];
    }
    [copy endEncoding];
    [_replay encoded:@[old,view,check]];
    if (recording) {
        id<MTLSharedEvent> gate=[device newSharedEvent];
        CHECK(gate);
        memset(check.contents,0xa9,4096);
        dispatch_semaphore_t done=dispatch_semaphore_create(0);
        [_replay onCompletion:^BOOL { dispatch_semaphore_signal(done); return YES; }];
        [queue waitForEvent:gate value:1];
        BOOL submitted=[_replay submit:NO error:&error];
        BOOL held=dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,25*NSEC_PER_MSEC))!=0;
        BOOL untouched=((const uint8_t *)check.contents)[0]==0xa9;
        gate.signaledValue=1;
        CHECK(submitted && held && untouched);
        CHECK(dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC))==0);
    } else {
        CHECK([_replay submit:YES error:&error]);
    }
    for (NSUInteger i=0;i<2;++i)
        for (NSUInteger y=0;y<8;++y)
            for (NSUInteger x=0;x<8;++x)
                CHECK(((const uint32_t *)check.contents)[i*512+y*64+x]==UINT32_C(0xffff00ff));

    for (unsigned i=0;i<64;++i) {
        uintptr_t address=0x2200+(i*4);
        NSNumber *key=@(address);
        _resolved[key]=old; _resolvedEpochs[key]=@(i);
        [_resolvedSources setObject:old forKey:key];
        [self invalidateColorResolveAt:address];
        CHECK(!_resolved.count && !_resolvedEpochs.count && !_resolvedSources.count);
    }
    [_replay wrote:0x2000 bytes:16];
    CHECK(![_replay valid:@0x1000]);
    CHECK([self installAdaptiveSurface:replacement address:0x1000 bytes:256 upgradeable:YES]);
    CHECK([_replay begin:&error]);
    __block unsigned labelWrites=0;
    CHECK([_replay afterGPU:^BOOL(uint64_t *physical) { *physical=remap; ++labelWrites; return YES; } defer:YES reason:G3ReleaseLabel
                        write:0x2000 bytes:8 error:&error]);
    CHECK(![self adaptiveUpgradeView:replacement address:0x1000 format:MTLPixelFormatRGBA8Uint swizzle:NO]);
    CHECK([_replay submit:YES error:&error] && labelWrites==1);
    CHECK(![_replay valid:@0x1000]);
    CHECK([self surface:&((G3Draw){.address=0x1000,.width=8,.height=8,.color_samples=1})
                    policy:G3SurfaceDiscardStale]);
    id<MTLTexture> mapped=G3_SURFACE_GET(0x1000);
    remap+=0x400; generation+=2;
    CHECK(![self validColorSource:mapped address:0x1000]);
    G3Draw draw={.address=0x1000,.width=8,.height=8,.color_samples=1};
    id<MTLTexture> fresh=[self surface:&draw policy:G3SurfaceDiscardStale];
    CHECK(fresh && fresh!=mapped);
    CHECK([_replay valid:@0x1000]);
    printf("PASS: actual texture owner and in-flight readbacks recording=%d\n",recording);
    return YES;
}

- (void)forgetSurface:(uintptr_t)address {
    G3_SURFACE_REMOVE(address);
    [self invalidateColorResolveAt:address];
    [_replay forget:@(address)];
}

// Encode a real Metal clear and finish it through the production pass method.
// A changing guest mapping is injected only while that completed write is
// reported, never while the initial target or encoder is being constructed.
- (BOOL)clearTexture:(id<MTLTexture>)texture address:(uintptr_t)address depth:(BOOL)depth
       mappingChange:(unsigned)changing error:(NSError **)error {
    CHECK([_replay begin:error]);
    [_replay.residency addAllocation:texture];
    MTL4RenderPassDescriptor *desc=[MTL4RenderPassDescriptor new];
    if (depth) {
        desc.depthAttachment.texture=texture;
        desc.depthAttachment.loadAction=MTLLoadActionClear;
        desc.depthAttachment.storeAction=MTLStoreActionUnknown;
        desc.depthAttachment.clearDepth=0.25;
    } else {
        desc.colorAttachments[0].texture=texture;
        desc.colorAttachments[0].loadAction=MTLLoadActionClear;
        desc.colorAttachments[0].storeAction=MTLStoreActionStore;
        desc.colorAttachments[0].clearColor=MTLClearColorMake(0.5,1,0.25,1);
    }
    _pass=[G3Pass new]; _pass->videoSlot=16;
    if (depth) {
        _depthResolve=(G3DepthResolve){texture,YES};
        _pass.depth=texture;
        _pass->depthAddress=address;
        _pass->discardDepth=NO;
    } else {
        _pass.base=texture;
        _pass->colorAddress=address;
    }
    _pass.objects=[NSMutableArray arrayWithObject:texture];
    _pass.encoder=[_replay.commands renderCommandEncoderWithDescriptor:desc];
    CHECK(_pass.encoder);
    // The encoder still owns the original physical storage when its VA is
    // remapped. Mode 2 also keeps the mapping epoch changing while storing.
    if (changing) { aliasShift=0x400; movingMapping=changing==2; generation+=2; }
    BOOL finished=[self finishGeometry:G3Hazard error:error];
    movingMapping=NO;
    CHECK(finished);
    if (depth) CHECK(!g3DepthResolved(&_depthResolve,texture,NO));
    return [_replay submit:YES error:error];
}

- (BOOL)ownership:(id<MTLDevice>)device mode:(G3TextureUsageMode)mode recording:(BOOL)recording {
    NSError *error=nil;
    remap=0x100; aliasShift=0; generation=2; failMapping=movingMapping=NO; finishMappingOnRead=0;
    memset(physicalBytes,0,sizeof(physicalBytes));
    _device=device;
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    _replay=[[G3MetalReplay alloc] initWithDevice:device queue:queue error:&error];
    CHECK(_replay && (!recording || [_replay enableRecording]));
    g3SurfaceMapReset(&_surfaceMap);
    g3TwoSampleReset(&_twoSampleSurfaces);
    _textureUsageMode=mode; _textureApple5=YES;
    _resolved=[NSMutableDictionary new]; _resolvedEpochs=[NSMutableDictionary new];
    _resolvedSources=[NSMapTable strongToWeakObjectsMapTable];
    _stencilAddresses=[NSMutableDictionary new];

    // Force a failed allocation before and after the cache reader retires.
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB
                                                     width:1564 height:23 mipmapped:NO];
    desc.storageMode=MTLStorageModePrivate;
    desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
    CHECK([_replay begin:&error]);
    NSData *key=[@"sample" dataUsingEncoding:NSUTF8StringEncoding];
    CHECK([_replay cacheSampled:[device newTextureWithDescriptor:desc] key:key address:0x1000 bytes:256 generation:generation]);
    RenderProbe *probe=[RenderProbe new]; probe.device=device; _device=(id)probe;
    CHECK(![self newRenderTexture:desc] && probe.attempts==1);
    CHECK([_replay sampled:key]!=nil);
    [_replay encoded:@[]];
    CHECK([_replay submit:YES error:&error] && [_replay begin:&error]);
    probe.attempts=0;
    id<MTLTexture> target=[self newRenderTexture:desc];
    CHECK(target && probe.attempts==2 && ![_replay sampled:key]);
    CHECK(target.storageMode==desc.storageMode && target.pixelFormat==desc.pixelFormat && target.usage==desc.usage);
    _device=device;
    const uint32_t color=0x8dfeed19;
    id<MTLTexture> image=[self newUniformColor:color target:target];
    CHECK(image.width==1564 && image.height==23 && image.pixelFormat==target.pixelFormat);
    uint32_t row[1564];
    for (unsigned y=0;y<23;y++) {
        [image getBytes:row bytesPerRow:sizeof(row) fromRegion:MTLRegionMake2D(0,y,1564,1) mipmapLevel:0];
        for (unsigned x=0;x<1564;x++) CHECK(row[x]==color);
    }
    CHECK([_replay submit:YES error:&error]);

    G3Draw base={.address=0x1000,.width=8,.height=8,.color_samples=1};
    G3Draw unrelated={.address=0x1400,.width=8,.height=8,.color_samples=1};
    id<MTLTexture> watched=[self surface:&base policy:G3SurfaceDiscardStale];
    id<MTLTexture> untouched=[self surface:&unrelated policy:G3SurfaceDiscardStale];
    CHECK(watched && untouched && watched!=untouched);
    CHECK([self surface:&base policy:G3SurfacePreserve]==watched);
    CHECK([self surface:&unrelated policy:G3SurfacePreserve]==untouched);

    // A transfer replaces a single-sample, native MSAA or collapsed MSAA
    // target. Keep the old target until a row actually invalidates it.
    G3Draw reused={.address=0x1800,.width=8,.height=8};
    for (unsigned samples=1;samples<=2;samples++)
    for (unsigned single=0;single<=1;single++) {
        reused.color_samples=samples;
        _singleSample=single;
        id<MTLTexture> previous=[self surface:&reused policy:G3SurfaceDiscardStale];
        CHECK(previous && previous.sampleCount==(single ? 1 : samples));
        [self retireTransferredColor:reused.address];
        CHECK(G3_SURFACE_GET(reused.address)==previous);
        _resolved[@0x1800]=previous;
        [_resolvedSources setObject:previous forKey:@0x1800];
        _resolvedEpochs[@0x1800]=@1;
        uint32_t row[]={12,4};
        uint64_t at=remap+reused.address-0x1000+row[0];
        generation+=2; // VM activity after the store, before publication
        [_replay wroteRuns:row count:1 physical:&at];
        G3ColorStatus status;
        CHECK(![self validColorSource:previous address:reused.address status:&status]);
        CHECK(status.owner==G3DepthOwnerInvalidated && status.cause==G3ColorWriteback);
        G3SurfaceFailure failure={0};
        CHECK(![self surface:&reused policy:G3SurfacePreserve failure:&failure]);
        CHECK(failure.stage==G3IxSurfaceOwner && failure.status.owner==status.owner &&
              failure.status.cause==status.cause && failure.samples==previous.sampleCount &&
              failure.hostSamples==(single ? 1 : samples) && failure.width==8 && failure.height==8);
        CHECK(G3_SURFACE_GET(reused.address)==previous);
        [self retireTransferredColor:reused.address];
        CHECK(!G3_SURFACE_GET(reused.address) && !_resolved[@0x1800]);
        CHECK(![_resolvedSources objectForKey:@0x1800] && !_resolvedEpochs[@0x1800]);
        CHECK(!g3HasTwoSamples(&_twoSampleSurfaces,0x1800));
        CHECK([_replay backingCurrent:reused.address bytes:256]);
        [self retireTransferredColor:unrelated.address];
        CHECK([self surface:&unrelated policy:G3SurfacePreserve]==untouched);
        CHECK([self surface:&base policy:G3SurfacePreserve]==watched);
    }
    _singleSample=NO;

    // Exceed the completion ring in one submission. The only overlapping
    // label lands in the overflow batch. Both live color targets survive.
    G3Draw labelTarget={.address=0x1800,.width=8,.height=8,.color_samples=1};
    id<MTLTexture> labeled=[self surface:&labelTarget policy:G3SurfaceDiscardStale];
    CHECK(labeled && [_replay begin:&error]);
    for (unsigned i=0;i<300;i++) {
        uintptr_t addr=i==299 ? 0x2800 : 0x2c00;
        G3Release value={.address=addr,.value=i,.source=2};
        CHECK([_replay afterGPU:^BOOL(uint64_t *physical) { return gow3_ios_publish(value,physical)!=0; }
                         defer:YES reason:G3ReleaseLabel write:addr bytes:8 error:&error]);
    }
    CHECK([_replay submit:YES error:&error]);
    G3ColorStatus state;
    CHECK([self validColorSource:watched address:base.address status:&state]);
    CHECK(state.owner==G3DepthOwnerValid && state.cause==G3ColorNoWrite);
    CHECK([self validColorSource:untouched address:unrelated.address]);
    CHECK(![self validColorSource:labeled address:labelTarget.address status:&state]);
    CHECK(state.owner==G3DepthOwnerInvalidated && state.cause==G3ColorLabel);
    [_replay wrote:labelTarget.address bytes:4];
    CHECK(![self validColorSource:labeled address:labelTarget.address status:&state]);
    CHECK(state.cause==G3ColorLabel); // Preserve the first invalidating write.

    // The label VA 0x2000 aliases the first 8 bytes at 0x1000. Gate the
    // queue so this is an actual deferred Metal completion, then exercise
    // the real publisher. In particular there is no artificial wrote: call.
    id<MTLSharedEvent> gate=[device newSharedEvent];
    CHECK(gate && [_replay begin:&error]);
    [queue waitForEvent:gate value:1];
    G3Release label={.address=0x2000,.value=UINT64_C(0x123456789abcdef0),.source=2};
    CHECK([_replay afterGPU:^BOOL(uint64_t *physical) { return gow3_ios_publish(label,physical)!=0; }
                       defer:YES reason:G3ReleaseLabel write:label.address bytes:8 error:&error]);
    CHECK([_replay submit:NO error:&error]);
    uint64_t labelBytes=0;
    memcpy(&labelBytes,physicalBytes+remap,sizeof(labelBytes));
    CHECK(labelBytes==0);
    CHECK(![_replay valid:@(base.address)]);
    CHECK([_replay valid:@(unrelated.address)]);
    gate.signaledValue=1;
    CHECK([_replay submit:YES error:&error]);
    memcpy(&labelBytes,physicalBytes+remap,sizeof(labelBytes));
    CHECK(labelBytes==label.value);
    id<MTLTexture> after=[self surface:&base policy:G3SurfacePreserve];
    CHECK(!after || after!=watched);
    CHECK([self surface:&unrelated policy:G3SurfacePreserve]==untouched);
    printf("PASS: label invalidates overlap mode=%u recording=%d\n",mode,recording);

    // Move the label VA after submission but before GPU completion. The
    // publisher must invalidate its new physical destination, not the old
    // scheduling address, while preserving the original target's cache hit.
    [self forgetSurface:base.address];
    watched=[self surface:&base policy:G3SurfaceDiscardStale];
    CHECK(watched);
    id<MTLSharedEvent> remapGate=[device newSharedEvent];
    CHECK(remapGate && [_replay begin:&error]);
    [queue waitForEvent:remapGate value:1];
    G3Release movedLabel={.address=0x2000,.value=UINT64_C(0x0fedcba987654321),.source=2};
    CHECK([_replay afterGPU:^BOOL(uint64_t *physical) { return gow3_ios_publish(movedLabel,physical)!=0; }
                       defer:YES reason:G3ReleaseLabel write:movedLabel.address bytes:8 error:&error]);
    CHECK([_replay submit:NO error:&error]);
    aliasShift=0x400; generation+=2;
    remapGate.signaledValue=1;
    CHECK([_replay submit:YES error:&error]);
    memcpy(&labelBytes,physicalBytes+remap+aliasShift,sizeof(labelBytes));
    CHECK(labelBytes==movedLabel.value);
    CHECK([self surface:&base policy:G3SurfacePreserve]==watched);
    after=[self surface:&unrelated policy:G3SurfacePreserve];
    CHECK(!after || after!=untouched);
    [self forgetSurface:unrelated.address];
    untouched=[self surface:&unrelated policy:G3SurfaceDiscardStale];
    CHECK(untouched);
    aliasShift=0; generation+=2;
    printf("PASS: remapped label follows publication mode=%u recording=%d\n",mode,recording);

    // Two names explicitly registered to one root are a valid cache hit.
    // Re-register both with the same logical owner before the GPU write.
    [self forgetSurface:base.address];
    G3Draw alias=base; alias.address=0x2000;
    [self forgetSurface:alias.address];
    watched=[self surface:&base policy:G3SurfaceDiscardStale];
    CHECK(watched);
    G3TextureContent *owner=g3TextureContent(watched);
    if (!owner) {
        owner=[G3TextureContent new];
        objc_setAssociatedObject(watched,&g3TextureContentTag,owner,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    }
    CHECK([_replay registerTextureTarget:base.address bytes:256 owner:owner]);
    CHECK([_replay registerTextureTarget:alias.address bytes:256 owner:owner]);
    G3_SURFACE_PUT(alias.address,watched);
    CHECK([self clearTexture:watched address:alias.address depth:NO mappingChange:0 error:&error]);
    CHECK([self surface:&base policy:G3SurfacePreserve]==watched);
    CHECK([self surface:&alias policy:G3SurfacePreserve]==watched);
    CHECK([self surface:&unrelated policy:G3SurfacePreserve]==untouched);
    printf("PASS: same root and disjoint hits mode=%u recording=%d\n",mode,recording);

    // Independent roots covering the same physical bytes must invalidate one
    // another for BGRA, RG16Float, a changing mapping, and a depth store.
    const char *cases[]={"bgra","rg16","depth","remap","mapping"};
    for (unsigned which=0;which<5;++which) {
        if (aliasShift) { aliasShift=0; generation+=2; }
        [self forgetSurface:base.address];
        [self forgetSurface:alias.address];
        watched=[self surface:&base policy:G3SurfaceDiscardStale];
        CHECK(watched);
        G3Draw writer={.address=alias.address,.width=8,.height=8,.color_samples=1};
        if (which==1) writer.format=0x61714;
        if (which==2) { writer.color_samples=0; writer.depth_samples=1; }
        id<MTLTexture> other=[self surface:&writer policy:G3SurfaceDiscardStale];
        CHECK(other && other!=watched);
        CHECK([self clearTexture:other address:writer.address depth:which==2
                    mappingChange:which==3 ? 1 : which==4 ? 2 : 0 error:&error]);
        after=[self surface:&base policy:G3SurfacePreserve];
        CHECK(!after || after!=watched);
        // With a stable mapping the disjoint target must remain cached. A
        // continuously changing mapping may conservatively invalidate all.
        if (which!=4) CHECK([self surface:&unrelated policy:G3SurfacePreserve]==untouched);
        printf("PASS: independent %s invalidates overlap mode=%u recording=%d\n",cases[which],mode,recording);
    }
    // Cross both the old 96-target stop and the next map growth with
    // distinct registered textures. Preserve a real load across each rehash.
    _singleSample=YES;
    _guestSize=(G3PlayExtent){1564,720};
    _scene=(G3PlayExtent){1172,540};
    G3Draw small={.address=SmallTargets,.width=8,.height=8,.color_samples=1};
    id<MTLTexture> first=[self surface:&small policy:G3SurfacePreserve];
    CHECK(first && [self clearTexture:first address:small.address depth:NO mappingChange:0 error:&error]);
    G3Draw item=small;
    while (G3_SURFACE_COUNT<96) {
        item.address+=256;
        CHECK(item.address<SceneTarget && [self surface:&item policy:G3SurfacePreserve]);
    }
    G3Draw scene={.address=SceneTarget,.width=1564,.height=720,.color_samples=2,.format=0x28e28};
    G3SurfaceFailure failure={0};
    id<MTLTexture> full=[self surface:&scene policy:G3SurfacePreserve failure:&failure];
    CHECK(full && !failure.stage && G3_SURFACE_COUNT==97);
    CHECK(full.width==1172 && full.height==540 && full.sampleCount==1 && g3Matches(full,1564,720));
    CHECK(g3HasTwoSamples(&_twoSampleSurfaces,SceneTarget));
    CHECK([self clearTexture:full address:scene.address depth:NO mappingChange:0 error:&error]);
    while (G3_SURFACE_COUNT<193) {
        item.address+=256;
        CHECK(item.address<SceneTarget && [self surface:&item policy:G3SurfacePreserve]);
    }
    CHECK([self surface:&small policy:G3SurfacePreserve]==first);
    CHECK([self surface:&scene policy:G3SurfacePreserve]==full);
    CHECK(G3_SURFACE_COUNT==193);
    // A genuine failed registration must not publish a new slot or evict a live one.
    item.address+=256;
    failMapping=YES;
    CHECK(![self surface:&item policy:G3SurfacePreserve failure:&failure]);
    failMapping=NO;
    CHECK(failure.stage==G3IxSurfaceRegistration && !G3_SURFACE_GET(item.address) && G3_SURFACE_COUNT==193);
    CHECK([self validColorSource:first address:small.address] && [self validColorSource:full address:scene.address]);
    CHECK([_replay begin:&error]);
    id<MTLBuffer> pixels=[device newBufferWithLength:512 options:MTLResourceStorageModeShared];
    CHECK(pixels);
    memset(pixels.contents,0,512);
    [_replay.residency addAllocation:pixels];
    [_replay.residency addAllocation:first];
    [_replay.residency addAllocation:full];
    id<MTL4ComputeCommandEncoder> copy=[_replay.commands computeCommandEncoder];
    CHECK(copy);
    for (unsigned i=0;i<2;i++)
        [copy copyFromTexture:i ? full : first sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                   sourceSize:MTLSizeMake(1,1,1) toBuffer:pixels destinationOffset:i*256
        destinationBytesPerRow:256 destinationBytesPerImage:256];
    [copy endEncoding];
    [_replay encoded:@[first,full,pixels]];
    CHECK([_replay submit:YES error:&error]);
    const uint8_t *pixel=pixels.contents;
    CHECK(pixel[1]==255 && pixel[3]==255 && pixel[257]==255 && pixel[259]==255);
    // Attachment feedback cannot recycle a live copy. After retirement,
    // verify the same physical texture receives all new pixels. A logical
    // resize must not inherit scene metadata from a previous borrower.
    MTLTextureDescriptor *spec=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                                                 width:64 height:2 mipmapped:NO];
    spec.storageMode=MTLStorageModeShared;
    spec.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> input=[device newTextureWithDescriptor:spec], previous=nil;
    CHECK(input);
    for (unsigned k=0;k<4;++k) {
        uint32_t pattern[128];
        for (unsigned i=0;i<128;++i) pattern[i]=(k+1)*65536+i;
        if (k==2) g3TagScene(input,(G3PlayExtent){128,4});
        if (k==3) {
            spec.pixelFormat=MTLPixelFormatRGBA8Unorm;
            input=[device newTextureWithDescriptor:spec];
            CHECK(input);
            g3TagScene(input,(G3PlayExtent){128,4});
        }
        [input replaceRegion:MTLRegionMake2D(0,0,64,2) mipmapLevel:0 withBytes:pattern bytesPerRow:256];
        CHECK([_replay begin:&error]);
        id<MTLTexture> snapshot=[self readableCopy:input];
        CHECK(snapshot && snapshot.pixelFormat==input.pixelFormat && snapshot.storageMode==MTLStorageModePrivate);
        CHECK((snapshot==previous)==(k==1));
        CHECK(g3SameSize(g3LogicalSize(input),g3LogicalSize(snapshot)));
        if (!k) {
            id<MTLTexture> secondCopy=[self readableCopy:input];
            CHECK(secondCopy && secondCopy!=snapshot);
        }
        [_replay.residency addAllocation:pixels];
        copy=[_replay.commands computeCommandEncoder];
        CHECK(copy);
        orderedCompute(copy);
        [copy copyFromTexture:snapshot sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                   sourceSize:MTLSizeMake(64,2,1) toBuffer:pixels destinationOffset:0
         destinationBytesPerRow:256 destinationBytesPerImage:512];
        [copy endEncoding];
        [_replay encoded:@[pixels,snapshot]];
        CHECK([_replay submit:YES error:&error]);
        CHECK(!memcmp(pixels.contents,pattern,sizeof(pattern)));
        previous=snapshot;
    }
    CHECK([_replay begin:&error]);
    CHECK([_replay reclaimSampledTextures]>=previous.allocatedSize && previous.allocatedSize);
    id<MTLTexture> fresh=[self readableCopy:input];
    CHECK(fresh && fresh!=previous);
    CHECK([_replay submit:YES error:&error]);

    // Exposure ping-pongs two guest addresses through four private sizes.
    // A reader in a later flight must delay recycling even after the writer retired.
    G3Draw exposure={.address=0x30000,.width=40,.height=45,.format=0x61714,.color_samples=1,.vertex_count=3};
    G3Draw block=exposure;
    block.width=8; block.height=9;
    id<MTLTexture> original=[self surface:&exposure];
    CHECK(original && [self clearTexture:original address:exposure.address depth:NO mappingChange:0 error:&error]);
    CHECK([_replay begin:&error]);
    [_replay.residency addAllocation:pixels];
    [_replay.residency addAllocation:original];
    copy=[_replay.commands computeCommandEncoder];
    CHECK(copy);
    orderedCompute(copy);
    [copy copyFromTexture:original sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
               sourceSize:MTLSizeMake(1,1,1) toBuffer:pixels destinationOffset:0
     destinationBytesPerRow:256 destinationBytesPerImage:256];
    [copy endEncoding];
    [_replay encoded:@[pixels,original]];
    failMapping=YES;
    CHECK(![self surface:&block] && G3_SURFACE_GET(exposure.address)==original);
    failMapping=NO;
    id<MTLTexture> tiny=[self surface:&block];
    CHECK(tiny && (tiny.usage&MTLTextureUsageShaderWrite));
    G3Draw second=exposure;
    second.address=0x32000;
    id<MTLTexture> busy=[self surface:&second];
    CHECK(busy && busy!=original);
    CHECK([_replay submit:YES error:&error] && *(uint32_t *)pixels.contents==0x3c003800);
    CHECK([_replay begin:&error]);
    id<MTLTexture> nextExposure=[self surface:&exposure];
    CHECK(nextExposure && (nextExposure==original)==_replay.reuseExposure);
    if (!_replay.reuseExposure) {
        CHECK([_replay submit:YES error:&error]);
        puts("PASS: exposure reuse disabled");
        return YES;
    }
    CHECK([self validColorSource:original address:exposure.address] && ![self validColorSource:tiny address:exposure.address]);
    // A view at another address keeps its parent live beyond the next fence.
    id<MTLTexture> aliasView=[original newTextureViewWithPixelFormat:original.pixelFormat];
    CHECK(aliasView && aliasView.parentTexture==original);
    G3_SURFACE_PUT(0x34000,aliasView);
    CHECK([self surface:&block] && [self readableCopy:input]);
    CHECK([_replay submit:YES error:&error] && [_replay begin:&error]);
    id<MTLTexture> separate=[self surface:&exposure];
    CHECK(separate && separate!=original && G3_SURFACE_GET(0x34000)==aliasView);
    G3_SURFACE_REMOVE(0x34000);
    G3Draw last=block;
    last.width=last.height=1;
    id<MTLTexture> readback=[self surface:&last];
    CHECK(readback && readback.storageMode==MTLStorageModeShared);
    _guestSize=(G3PlayExtent){1280,720};
    _scene=(G3PlayExtent){960,540};
    G3Draw halfSize=exposure;
    halfSize.width=640; halfSize.height=360;
    id<MTLTexture> scaled=[self surface:&halfSize];
    CHECK(scaled.width==480 && scaled.height==270);
    CHECK([self surface:&block] && [self readableCopy:input]);
    CHECK([_replay submit:YES error:&error] && [_replay begin:&error]);
    _scene=_guestSize;
    id<MTLTexture> native=[self surface:&halfSize];
    CHECK(native!=scaled && native.width==640 && native.height==360);
    CHECK([self surface:&block] && [self readableCopy:input]);
    CHECK([_replay submit:YES error:&error] && [_replay begin:&error]);
    CHECK([_replay reclaimSampledTextures]>=native.allocatedSize);
    id<MTLTexture> afterPressure=[self surface:&halfSize];
    CHECK(afterPressure && afterPressure!=native);
    CHECK([_replay submit:YES error:&error]);
    printf("PASS: 193 surfaces and scaled readback mode=%u recording=%d\n",mode,recording);
    return YES;
}
@end

int main(int argc,const char **argv) {
    @autoreleasepool {
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        if (![device supportsFamily:MTLGPUFamilyMetal4] || ![device supportsFamily:MTLGPUFamilyApple5]) return 77;
        if (argc==4 && !strcmp(argv[1],"ownership")) {
            G3TextureUsageMode mode;
            if (!strcmp(argv[2],"legacy")) mode=G3TextureLegacy;
            else if (!strcmp(argv[2],"exact-color")) mode=G3TextureExactColor;
            else if (!strcmp(argv[2],"adaptive")) mode=G3TextureAdaptive;
            else return 2;
            if (strcmp(argv[3],"0") && strcmp(argv[3],"1")) return 2;
            return [[OwnerFixture new] ownership:device mode:mode recording:!strcmp(argv[3],"1")] ? 0 : 1;
        }
        if (argc!=1) return 2;
        if (![[OwnerFixture new] exercise:device recording:NO]) return 1;
        if (![[OwnerFixture new] exercise:device recording:YES]) return 2;
    }
    return 0;
}
