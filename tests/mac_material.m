// SPDX-License-Identifier: GPL-2.0-or-later
// Exercises the real Material.inc methods and MetalReplay with synthetic guest
// mappings. No game data, shader compilation, display, or game process.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "Bootstrap.h"
#import "MetalReplay.h"
#include "PerfPhases.h"
#import "MaterialCache.h"
#import "TextureReduction.h"
#import "DualColorLayout.h"
#import "CachePressure.h"
#import "third_party/ps4-native-mac/ps4_gnm_membudget.h"
#import "TextureUpgrade.h"
#import "SurfaceMap.h"
#import "Texture.h"
#import "SceneTexture.h"
#import "TileLayout.h"
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#x); return 1; } } while (0)
#define G3_SURFACE_GET(address) g3SurfaceMapGet(&_surfaceMap,(uintptr_t)(address))

#define g3RenderLog(...) do { fprintf(stderr,__VA_ARGS__); fputc('\n',stderr); } while (0)
#define g3ProcessHeadroom() (-1LL)
enum { GuestAddress=0x200000, GuestBytes=6<<20 };
static size_t maxRead;
static uintptr_t rejectAt,remapAt,unrelatedAt;
static uint8_t guestA[GuestBytes],guestB[GuestBytes];
static BOOL guestMapped=YES;
static uint64_t generation=2,physical=0x1000;

// MetalReplay's real physical index uses these controlled translations.
int runtime_memory_metal_window(uintptr_t address,uint64_t size,uint64_t *out,uint64_t *capacity) {
    if (!guestMapped || address<GuestAddress || size>GuestBytes || address-GuestAddress>GuestBytes-size) return -1;
    *out=physical+address-GuestAddress;
    *capacity=8u<<20;
    return 3;
}
uint64_t runtime_memory_metal_generation(void) { return generation; }
void gow3_ios_post_stop(const char *reason) { fprintf(stderr,"Unexpected replay stop: %s\n",reason); }
unsigned gow3_ios_slot(uintptr_t address) { (void)address; return 16; }
static BOOL g3Read(uintptr_t address,void *out,size_t size) {
    if (!guestMapped || address<GuestAddress || size>GuestBytes || address-GuestAddress>GuestBytes-size) return NO;
    if (address==rejectAt) return NO;
    if (address==unrelatedAt) generation+=2;
    if (address==remapAt) { physical=0x20000; generation+=2; }
    maxRead=MAX(maxRead,size);
    memcpy(out,(physical==0x1000 ? guestA : guestB)+address-GuestAddress,size);
    return YES;
}
static int runtime_memory_metal_matches(uintptr_t address,const void *expected,uint64_t size) {
    if (address!=GuestAddress || size>GuestBytes || !guestMapped) return 0;
    if (address==remapAt) generation+=2;
    return !memcmp(physical==0x1000 ? guestA : guestB,expected,size);
}
bool g3ReadMappedBand(uintptr_t address,uint64_t expected,void *out,size_t size) {
    return g3Read(address,out,size) && physical+address-GuestAddress==expected;
}
static id<MTLTexture> g3BGR(id<MTLTexture> texture,MTLPixelFormat format) { (void)format; return texture; }
#include "GeometryPass.inc"

// Only intercept the material allocation. Queues, residency, caches and
// texture upload/readback still run on the real device.
@interface AllocationProbe : NSObject
@property(nonatomic) id<MTLDevice> device;
@property(nonatomic) unsigned attempts, failures;
@end
@implementation AllocationProbe
- (BOOL)supportsBCTextureCompression { return _device.supportsBCTextureCompression; }
- (NSUInteger)currentAllocatedSize { return _device.currentAllocatedSize; }
- (id<MTLTexture>)newTextureWithDescriptor:(MTLTextureDescriptor *)desc {
    if (++_attempts<=_failures) return nil;
    return [_device newTextureWithDescriptor:desc];
}
@end

@interface MaterialScreen : NSObject {
    id<MTLDevice> _device;
    G3Pass *_pass;
    BOOL _ps4DetileGPU, _ps4DetileStats;
    NSMutableData *_materialScratch;
    G3MetalReplay *_replay;
    nvn_hmap _materialKeys, _samplerStates;
    G3SurfaceMap _surfaceMap;
    NSMutableDictionary<NSNumber *,id<MTLTexture>> *_resolved;
    id<MTLTexture> _targets[16], _depthPlane, _pendingDepth;
}
@property(nonatomic,readonly) G3MetalReplay *replay;
- (instancetype)initWithDevice:(id<MTLDevice>)device;
- (id<MTLTexture>)material:(const uint32_t *)descriptor;
- (id<MTLSamplerState>)materialSampler:(const uint32_t *)descriptor;
- (id<MTLTexture>)resolveColor:(id<MTLTexture>)source address:(uintptr_t)address format:(MTLPixelFormat)format;
- (BOOL)resolveDepth:(const G3Draw *)draw error:(NSError **)error;
- (void)setSurface:(id<MTLTexture>)surface at:(uintptr_t)address;
- (void)rotateKeys;
- (uint32_t)samplerCount;
@end
@implementation MaterialScreen
- (instancetype)initWithDevice:(id<MTLDevice>)device {
    if ((self=[super init])) {
        _device=device;
        _pass=[G3Pass new];
        g3SurfaceMapReset(&_surfaceMap);
        _resolved=[NSMutableDictionary dictionary];
        NSError *error=nil;
        _replay=[[G3MetalReplay alloc] initWithDevice:device queue:[device newMTL4CommandQueue] error:&error];
        if (!_replay) fprintf(stderr,"Replay: %s\n",error.localizedDescription.UTF8String);
    }
    return self;
}
- (BOOL)landClear:(NSError **)error { (void)error; abort(); } // no pending clears in this fixture
- (G3MetalReplay *)replay { return _replay; }
- (void)dealloc {
    g3SurfaceMapDestroy(&_surfaceMap);
    nvn_hm_clear(&_materialKeys,g3MaterialRelease);
    free(_materialKeys.keys); free(_materialKeys.vals);
    nvn_hm_clear(&_samplerStates,g3MaterialRelease);
    free(_samplerStates.keys); free(_samplerStates.vals);
}
- (id<MTLTexture>)resolveColor:(id<MTLTexture>)source address:(uintptr_t)address format:(MTLPixelFormat)format {
    (void)source; (void)address; (void)format; return nil;
}
- (id<MTLTexture>)exposureView:(id<MTLTexture>)texture address:(uintptr_t)address
                        width:(unsigned)width height:(unsigned)height {
    (void)texture; (void)address; (void)width; (void)height;
    return nil;
}
// This fixture isolates the ordinary material path, without an adaptive surface owner.
- (id<MTLTexture>)colorView:(id<MTLTexture>)texture address:(uintptr_t)address format:(MTLPixelFormat)format swizzle:(BOOL)swizzle {
    (void)address;
    return swizzle ? g3BGR(texture,format) : texture.pixelFormat==format ? texture :
        [texture newTextureViewWithPixelFormat:format];
}
- (BOOL)resolveDepth:(const G3Draw *)draw error:(NSError **)error { (void)draw; (void)error; return NO; }
- (void)setSurface:(id<MTLTexture>)surface at:(uintptr_t)address {
    g3SurfaceMapPut(&_surfaceMap,address,surface);
}
- (void)rotateKeys {
    for (uint32_t i=0;i<G3MaterialKeyLimit;i++) {
        @autoreleasepool {
            uint32_t key[8]={0xff000000u|i};
            (void)g3MaterialKey(&_materialKeys,key);
        }
    }
}
- (uint32_t)samplerCount { return _samplerStates.n; }
- (NSUInteger)scratchBytes { return _materialScratch.length; }
- (void)installProbe:(AllocationProbe *)probe { _device=(id<MTLDevice>)probe; }
// The fixture exercises the CPU uploader. Fail if a GPU upload slips in.
- (unsigned)g3UploadMaterial:(id<MTLTexture>)image address:(uintptr_t)address
    size:(NSUInteger)size width:(unsigned)w height:(unsigned)h tiles:(unsigned)tiles {
    (void)image; (void)address; (void)size; (void)w; (void)h; (void)tiles;
    abort();
}
#include "MaterialMethods.inc"

@end

static void fillDescriptor(uint32_t *t,unsigned format,unsigned tile) {
    memset(t,0,8*sizeof(*t));
    t[0]=GuestAddress>>8;
    t[1]=format<<20;
    t[2]=7|(7u<<14); // 8x8
    t[3]=(9u<<28)|(tile<<20)|0xfac;
    t[4]=7u<<13; // pitch 8
}
static BOOL pixelIs(id<MTLTexture> texture,uint8_t value,BOOL fourChannels) {
    if (!texture) return NO;
    uint8_t pixel[4]={0};
    [texture getBytes:pixel bytesPerRow:fourChannels ? 4 : 1
          fromRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:0];
    return pixel[0]==value && (!fourChannels || (pixel[1]==value && pixel[2]==value && pixel[3]==value));
}
static BOOL volumePixelIs(id<MTLTexture> texture,uint8_t value) {
    if (!texture) return NO;
    uint8_t pixel[4]={0};
    [texture getBytes:pixel bytesPerRow:4 bytesPerImage:4
          fromRegion:MTLRegionMake3D(0,0,0,1,1,1) mipmapLevel:0 slice:0];
    return pixel[0]==value && pixel[1]==value && pixel[2]==value && pixel[3]==value;
}
static void freeMap(nvn_hmap *map) {
    nvn_hm_clear(map,g3MaterialRelease);
    free(map->keys); free(map->vals);
    *map=(nvn_hmap){0};
}

// Compare the full destination with the original element-wise Morton map.
// Include all tail widths, padded pitches and the smallest mip levels.
static int checkMaterialRows(void) {
    uint8_t src[4*3*64*16],dst[19*17*16+1];
    for (size_t i=0;i<sizeof(src);i++) src[i]=(uint8_t)(i*37+(i>>6)*11);
    for (unsigned b=1;b<=16;b*=2)
    for (unsigned h=1;h<=17;h++)
    for (unsigned w=1;w<=19;w++)
    for (unsigned pad=0;pad<=1;pad++) {
        const unsigned tiles=(w+7)/8+pad;
        memset(dst,0xa5,sizeof(dst));
        CHECK(g3UnswizzleMaterial(dst,src,w,h,tiles,b));
        for (unsigned y=0;y<h;y++) for (unsigned x=0;x<w;x++) {
            unsigned idx=64*((y/8)*tiles+x/8)+g3_spread(x)+2*g3_spread(y);
            CHECK(!memcmp(dst+(y*w+x)*b,src+idx*b,b));
        }
        CHECK(dst[w*h*b]==0xa5);
    }
    CHECK(!g3UnswizzleMaterial(dst,src,1,1,1,3));
    puts("PASS: exact material rows with padded tiles and partial mips");
    return 0;
}

static int checkTiledRefresh(id<MTLDevice> device) {
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    NSError *error=nil;
    CHECK([screen.replay begin:&error]);
    enum { W=1640,H=720,P=1664 };
    uint32_t t[8]; fillDescriptor(t,10,14);
    t[2]=(W-1)|((H-1)<<14);
    t[4]=(P-1)<<13;
    unsigned row,size;
    CHECK(g3_tile_layout(14,W,H,P,32,&row,&size) && size<=GuestBytes);
    NSMutableData *linear=[NSMutableData dataWithLength:size];
    NSMutableData *readback=[NSMutableData dataWithLength:row*H];
    uint8_t *src=linear.mutableBytes;
    for (unsigned i=0;i<size;++i) src[i]=(uint8_t)(i*37+(i>>9)+i/127);
    CHECK(g3_tile_copy(14,W,H,P,32,src,guestA,size,1));
    id<MTLTexture> first=[screen material:t];
    CHECK(first && [screen material:t]==first);
    // Invalidate one unaligned rectangle, then verify the entire texture
    // including untouched pixels and the old image retained by the caller.
    unsigned offsets[13*11];
    CHECK(g3_tile_offsets(14,W,H,P,32,715,45,13,11,offsets));
    for (unsigned i=0;i<13*11;i++) guestA[offsets[i]]^=0xff;
    [screen.replay wrote:GuestAddress+offsets[0] bytes:1];
    id<MTLTexture> second=[screen material:t];
    CHECK(second && second!=first && [screen material:t]==second);
    for (id<MTLTexture> image in @[first,second]) {
        if (image==second)
            for (unsigned i=0;i<13*11;i++) src[(45+i/13)*row+4*(715+i%13)]^=0xff;
        [image getBytes:readback.mutableBytes bytesPerRow:row
             fromRegion:MTLRegionMake2D(0,0,W,H) mipmapLevel:0];
        for (unsigned y=0;y<H;y++)
            CHECK(!memcmp(src+y*row,(const uint8_t *)readback.bytes+y*row,W*4));
    }
    // An unchanged writeback reuses the immutable image even while a
    // reader is in flight. A single changed byte anywhere forces a miss.
    [screen.replay wrote:GuestAddress bytes:4];
    CHECK([screen material:t]==second);
    guestA[size-1]^=1; // Padded tail, outside the invalidating write.
    [screen.replay wrote:GuestAddress bytes:4];
    id<MTLTexture> changed=[screen material:t];
    CHECK(changed && changed!=second);
    [screen.replay wrote:GuestAddress bytes:4];
    CHECK([screen material:t]==changed);
    // Changing the mapping during the comparison must not renew the entry.
    [screen.replay wrote:GuestAddress bytes:4];
    remapAt=GuestAddress;
    id<MTLTexture> remapped=[screen material:t];
    remapAt=0;
    CHECK(remapped && remapped!=changed);
    physical=0x1000; generation+=2;
    CHECK([screen.replay submit:YES error:&error]);
    return 0;
}

static int checkMaterialArray(id<MTLDevice> device) {
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    uint32_t t[8]; fillDescriptor(t,10,13);
    t[2]=12|(8u<<14);
    t[3]=(13u<<28)|(13u<<20)|(2u<<16)|0xfac;
    t[4]=(15u<<13)|1;
    for (size_t i=0;i<sizeof(guestA);i++) guestA[i]=(uint8_t)(i*23+(i>>6)*13);
    id<MTLTexture> image=[screen material:t];
    CHECK(image.arrayLength==2 && image.mipmapLevelCount==3);
    unsigned offset=0;
    for (unsigned level=0;level<3;level++) {
        unsigned w=13>>level,h=9>>level,tiles=(w+7)/8;
        for (unsigned layer=0;layer<2;layer++) {
            uint8_t pixels[13*9*4];
            [image getBytes:pixels bytesPerRow:w*4 bytesPerImage:w*h*4
                 fromRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:level slice:layer];
            for (unsigned y=0;y<h;y++) for (unsigned x=0;x<w;x++) {
                unsigned idx=64*((y/8)*tiles+x/8)+g3_spread(x)+2*g3_spread(y);
                CHECK(!memcmp(pixels+4*(y*w+x),guestA+offset+4*idx,4));
            }
            offset+=tiles*((h+7)/8)*256;
        }
    }
    puts("PASS: Metal readback across reused mip and array storage");
    return 0;
}

static int checkCubeMips(id<MTLDevice> device) {
    for (unsigned cubes=1;cubes<=2;cubes++) for (unsigned padded=0;padded<2;padded++) {
        MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
        uint32_t t[8]; fillDescriptor(t,37,13);
        t[2]=127|(127u<<14);
        t[3]=(11u<<28)|(padded<<25)|(13u<<20)|(6u<<16)|0xfac;
        unsigned faces=6*cubes;
        t[4]=(127u<<13)|(cubes-1);
        t[5]=(faces-1)<<13;
        const unsigned slices=padded ? 8*cubes : faces;
        const unsigned sizes[]={16384,4096,1024,1024,1024,1024,1024};
        unsigned offset=0;
        for (unsigned level=0;level<7;level++) {
            for (unsigned face=0;face<slices;face++) {
                memset(guestA+offset,face<faces ? 1+faces*level+face : 0xee,sizes[level]);
                offset+=sizes[level];
            }
        }
        // Metal should only see real faces. Deny access to the first padding slot.
        if (padded) rejectAt=GuestAddress+faces*sizes[0];
        id<MTLTexture> image=[screen material:t];
        rejectAt=0;
        CHECK(image.arrayLength==faces && image.mipmapLevelCount==7);
        CHECK(g3OverlayMaterialBytes(t)==offset);
        for (unsigned level=0;level<7;level++) {
            unsigned edge=MIN(4u,128u>>level);
            for (unsigned face=0;face<faces;face++) {
                uint8_t block[16];
                [image getBytes:block bytesPerRow:16 bytesPerImage:16
                     fromRegion:MTLRegionMake2D(0,0,edge,edge) mipmapLevel:level slice:face];
                for (unsigned i=0;i<16;i++) CHECK(block[i]==1+faces*level+face);
            }
        }
        CHECK([screen material:t]==image);
        unsigned lastFace=offset-(slices-faces+1)*sizes[6];
        guestA[lastFace]=0x7f;
        [screen.replay wrote:GuestAddress+lastFace bytes:16];
        id<MTLTexture> refreshed=[screen material:t];
        CHECK(refreshed && refreshed!=image);
        uint8_t tail[16];
        [refreshed getBytes:tail bytesPerRow:16 bytesPerImage:16
                 fromRegion:MTLRegionMake2D(0,0,2,2) mipmapLevel:6 slice:faces-1];
        CHECK(tail[0]==0x7f);
    }
    puts("PASS: BC3 cube mip strides and last-face invalidation with and without POW2PAD");
    return 0;
}

// Keep expected offsets independent of the production layout calculator.
static int checkThinLayout(id<MTLDevice> device) {
    // Thin R8/RG8 slices are aligned to 256 bytes by extending the pitch.
    // Three visible array slices occupy four slots per mip with POW2PAD.
    for (unsigned bytes=1;bytes<=2;bytes++) {
        MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
        uint32_t t[8]; fillDescriptor(t,bytes==1 ? 1 : 3,13);
        t[2]=7|(15u<<14);
        t[3]=(13u<<28)|(1u<<25)|(13u<<20)|(1u<<16)|0xfac;
        t[4]=(7u<<13)|2;
        t[5]=2u<<13;
        memset(guestA,0xee,2048);
        for (unsigned i=0;i<7;i++) {
            if (i==3) continue;
            memset(guestA+i*256,10+i,64*bytes);
            if (i<3) memset(guestA+i*256+128,20+i,64*bytes);
        }
        id<MTLTexture> image=[screen material:t];
        CHECK(image.arrayLength==3 && image.mipmapLevelCount==2);
        for (unsigned face=0;face<3;face++) {
            uint8_t pixel[2];
            [image getBytes:pixel bytesPerRow:bytes bytesPerImage:bytes
                 fromRegion:MTLRegionMake2D(0,8,1,1) mipmapLevel:0 slice:face];
            CHECK(pixel[bytes-1]==20+face);
            [image getBytes:pixel bytesPerRow:bytes bytesPerImage:bytes
                 fromRegion:MTLRegionMake2D(0,0,1,1) mipmapLevel:1 slice:face];
            CHECK(pixel[bytes-1]==14+face);
        }
        [screen.replay wrote:GuestAddress+6*256 bytes:1];
        remapAt=GuestAddress+6*256;
        CHECK(![screen material:t]);
        remapAt=0; physical=0x1000; generation+=2;
    }
    // A 544 x 576 BC3 surface occupies 1024 x 1024 texels. Both
    // row stride and the start of the reduced chain depend on POW2PAD.
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    uint32_t t[8]; fillDescriptor(t,37,13);
    t[2]=543|(575u<<14);
    t[3]|=(1u<<25)|(2u<<16);
    t[4]=543u<<13;
    memset(guestA,0xee,1344*1024);
    memset(guestA+32*1024,0x11,1024);
    memset(guestA+1024*1024,0x22,1024);
    memset(guestA+1280*1024,0x33,1024);
    rejectAt=GuestAddress;
    id<MTLTexture> low=[screen material:t multisample:NO reduce:YES];
    rejectAt=0;
    CHECK(low.width==272 && low.height==288 && low.mipmapLevelCount==2);
    uint8_t block[16];
    for (unsigned i=0;i<2;i++) {
        [low getBytes:block bytesPerRow:16 fromRegion:MTLRegionMake2D(0,0,4,4) mipmapLevel:i];
        CHECK(block[0]==(i ? 0x33 : 0x22));
    }
    CHECK(g3OverlayMaterialBytes(t)==1344*1024);
    id<MTLTexture> full=[screen material:t];
    CHECK(full.width==544 && full.height==576);
    [full getBytes:block bytesPerRow:16 fromRegion:MTLRegionMake2D(0,32,4,4) mipmapLevel:0];
    CHECK(block[0]==0x11);
    puts("PASS: thin R8/RG8 array alignment and non-power-of-two BC3 reduction");
    return 0;
}

static int checkPaddedSurfaces(id<MTLDevice> device) {
    // Macro-tiled source with a larger physical pitch and height.
    for (unsigned mode=10;mode<=14;mode+=4) {
        MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
        uint32_t t[8]; fillDescriptor(t,10,mode);
        t[2]=299|(144u<<14);
        t[3]|=1u<<25;
        t[4]=383u<<13;
        unsigned row,size;
        CHECK(g3_tile_layout(mode,300,256,512,32,&row,&size) && size<=GuestBytes);
        NSMutableData *source=[NSMutableData dataWithLength:size];
        uint8_t *src=source.mutableBytes;
        for (unsigned i=0;i<size;i++) src[i]=(uint8_t)(i*37+i/127);
        CHECK(g3_tile_copy(mode,300,256,512,32,src,guestA,size,1));
        id<MTLTexture> tex=[screen material:t];
        CHECK(tex.width==300 && tex.height==145);
        NSMutableData *out=[NSMutableData dataWithLength:row*145];
        [tex getBytes:out.mutableBytes bytesPerRow:row fromRegion:MTLRegionMake2D(0,0,300,145) mipmapLevel:0];
        for (unsigned y=0;y<145;y++) CHECK(!memcmp(src+y*row,(const uint8_t *)out.bytes+y*row,1200));
    }
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    uint32_t t[8]; fillDescriptor(t,10,8);
    t[2]=32|(4u<<14);
    t[3]|=1u<<25;
    t[4]=47u<<13;
    memset(guestA,0xee,4096);
    guestA[64*4]=0x18;
    guestA[64*8*4]=0x45;
    id<MTLTexture> plane=[screen material:t];
    CHECK(plane.width==33 && plane.height==5);
    uint8_t pixel[4];
    [plane getBytes:pixel bytesPerRow:4 fromRegion:MTLRegionMake2D(0,1,1,1) mipmapLevel:0];
    CHECK(pixel[0]==0x18);
    t[3]=(10u<<28)|(1u<<25)|(8u<<20)|0xfac;
    t[4]|=1;
    id<MTLTexture> volume=[screen material:t];
    CHECK(volume.width==33 && volume.height==5 && volume.depth==2);
    [volume getBytes:pixel bytesPerRow:4 bytesPerImage:4
          fromRegion:MTLRegionMake3D(0,0,1,1,1,1) mipmapLevel:0 slice:0];
    CHECK(pixel[0]==0x45);
    puts("PASS: padded macro-tiled surfaces, linear rows and volume slices");
    return 0;
}

static int checkBC3Pressure(id<MTLDevice> device) {
    // Two different guest bindings with the exact 2048x2048, eleven-level
    // descriptor from the allocation failure. Refuse all new textures.
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    NSError *error=nil;
    CHECK([screen.replay begin:&error]);
    uint32_t t[8]; fillDescriptor(t,37,13);
    t[2]=2047|(2047u<<14);
    t[3]|=10u<<16;
    t[4]=2047u<<13;
    memset(guestA,0x34,sizeof(guestA));
    id<MTLTexture> original=[screen material:t];
    CHECK(original && original.mipmapLevelCount==11);
    NSData *oldKey=[NSData dataWithBytes:t length:sizeof(t)];
    AllocationProbe *probe=[AllocationProbe new];
    probe.device=device;
    probe.failures=100;
    [screen installProbe:probe];
    t[0]+=1;
    CHECK(![screen material:t]); // open submission still owns the old image
    CHECK([screen.replay sampled:oldKey]==original);
    [screen.replay encoded:@[original]];
    CHECK([screen.replay submit:YES error:&error] && [screen.replay begin:&error]);
    MTLTextureDescriptor *mismatch=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:original.pixelFormat
        width:2048 height:2048 mipmapped:YES];
    mismatch.mipmapLevelCount=11;
    mismatch.storageMode=MTLStorageModeShared;
    mismatch.usage=MTLTextureUsageShaderRead;
    mismatch.swizzle=MTLTextureSwizzleChannelsMake(MTLTextureSwizzleBlue,MTLTextureSwizzleGreen,
                                                  MTLTextureSwizzleRed,MTLTextureSwizzleAlpha);
    CHECK(![screen.replay takeCompletedTexture:mismatch]);
    memset(guestA,0x89,sizeof(guestA));
    unsigned attempts=probe.attempts;
    id<MTLTexture> reused=[screen material:t];
    CHECK(reused==original && probe.attempts==attempts+1);
    CHECK(![screen.replay sampled:oldKey] && [screen material:t]==reused);
    for (unsigned level=0;level<11;level++) {
        unsigned side=2048>>level;
        uint8_t block[16];
        [reused getBytes:block bytesPerRow:16 fromRegion:MTLRegionMake2D(0,0,MIN(side,4u),MIN(side,4u)) mipmapLevel:level];
        for (unsigned i=0;i<16;i++) CHECK(block[i]==0x89);
    }
    CHECK([screen.replay submit:YES error:&error]);
    puts("PASS: retired BC3 storage reloaded across all eleven mips without new allocation");
    return 0;
}

static int checkLargeBC(id<MTLDevice> device,unsigned format) {
    unsigned bytes=format==35 ? 8 : 16;
    MTLPixelFormat expected=format==35 ? MTLPixelFormatBC1_RGBA : MTLPixelFormatBC3_RGBA;
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    NSError *error=nil;
    CHECK([screen.replay begin:&error]);
    uint32_t old[8]; fillDescriptor(old,10,13);
    CHECK([screen material:old]);
    CHECK(![screen.replay reclaimSampledTextures]); // still on the open fence
    [screen.replay encoded:@[]];
    CHECK([screen.replay submit:YES error:&error]);
    CHECK([screen.replay begin:&error]);
    AllocationProbe *probe=[AllocationProbe new];
    probe.device=device;
    probe.failures=1;
    [screen installProbe:probe];
    for (size_t i=0;i<sizeof(guestA);++i) guestA[i]=(uint8_t)(i*7+(i>>10)*31+(i>>16)*13);
    uint32_t t[8]; fillDescriptor(t,format,13);
    t[2]=2047|(2047u<<14);
    t[3]|=11u<<16;
    t[4]=2047u<<13;
    maxRead=0;
    id<MTLTexture> tex=[screen material:t];
    CHECK(tex && tex.pixelFormat==expected && tex.mipmapLevelCount==12);
    CHECK(probe.attempts==2 && maxRead==(256u<<10) && screen.scratchBytes==(512u<<10));
    CHECK(![screen.replay sampled:[NSData dataWithBytes:old length:sizeof(old)]]);
    CHECK([screen material:t]==tex);
    size_t offset=0;
    NSMutableData *out=[NSMutableData dataWithLength:4u<<20];
    for (unsigned level=0;level<12;level++) {
        unsigned side=2048>>level,blocks=(side+3)/4,tiles=(blocks+7)/8;
        uint8_t *data=out.mutableBytes;
        [tex getBytes:data bytesPerRow:blocks*bytes fromRegion:MTLRegionMake2D(0,0,side,side) mipmapLevel:level];
        for (unsigned y=0;y<blocks;y++) for (unsigned x=0;x<blocks;x++) {
            unsigned idx=64*((y/8)*tiles+x/8)+g3_spread(x)+2*g3_spread(y);
            CHECK(!memcmp(data+bytes*(y*blocks+x),guestA+offset+bytes*idx,bytes));
        }
        offset+=tiles*tiles*64*bytes;
    }
    [screen.replay wrote:GuestAddress+offset-1 bytes:1];
    rejectAt=GuestAddress+(256u<<10);
    CHECK(![screen material:t]); // no partial upload may become a cache hit
    rejectAt=0;
    CHECK(![screen.replay sampled:[NSData dataWithBytes:t length:sizeof(t)]]);
    remapAt=GuestAddress+(256u<<10);
    CHECK(![screen material:t]);
    remapAt=0; physical=0x1000; generation+=2;
    CHECK([screen material:t]);
    // Padded pitch and a partial final row of compressed blocks.
    t[2]=2000|(1026u<<14);
    t[3]&=~(15u<<16);
    probe.failures=probe.attempts+2;
    CHECK(![screen material:t] && probe.attempts==probe.failures);
    CHECK(!screen.scratchBytes);
    tex=[screen material:t];
    CHECK(tex);
    [tex getBytes:out.mutableBytes bytesPerRow:501*bytes fromRegion:MTLRegionMake2D(0,0,2001,1027) mipmapLevel:0];
    for (unsigned y=0;y<257;y++) for (unsigned x=0;x<501;x++) {
        unsigned idx=64*((y/8)*64+x/8)+g3_spread(x)+2*g3_spread(y);
        CHECK(!memcmp((uint8_t *)out.bytes+bytes*(y*501+x),guestA+bytes*idx,bytes));
    }
    CHECK([screen.replay submit:YES error:&error]);
    printf("PASS: 2048 BC%u mip chain, bounded scratch, completed-only allocation retry and failed band\n",format-34);
    return 0;
}

@interface G3MetalReplay (TestTrim)
- (uint64_t)trimSampled:(ps4_texcache_policy)policy purge:(int)purge limit:(uint64_t)limit;
@end

static int checkPressureTrim(id<MTLDevice> device) {
    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    G3MetalReplay *r=screen.replay;
    NSError *error=nil;
    CHECK([r begin:&error]);
    uint32_t t[8]; fillDescriptor(t,10,13);
    uint64_t bytes=0;
    for (unsigned i=0;i<G3PressureTrimLimit+2;i++) {
        t[0]=(GuestAddress>>8)+i;
        id<MTLTexture> image=[screen material:t];
        CHECK(image && image.allocatedSize);
        bytes=image.allocatedSize;
        [r encoded:@[image]];
    }
    ps4_texcache_policy policy={0};
    CHECK(![r trimSampled:policy purge:NO limit:G3PressureTrimLimit]);
    CHECK([r submit:YES error:&error] && [r begin:&error]);
    NSData *active=[NSData dataWithBytes:t length:sizeof t];
    CHECK([r sampled:active]);
    CHECK([r trimSampled:policy purge:NO limit:G3PressureTrimLimit]==bytes*G3PressureTrimLimit);
    CHECK([r reclaimSampledTextures]==bytes && [r sampled:active]);
    CHECK([r submit:YES error:&error]);
    puts("PASS: bounded idle trim preserves outstanding GPU reads");
    return 0;
}

static int checkFilteredBC(id<MTLDevice> device) {
    const uint32_t regs[]={GuestAddress>>8,0};
    uint32_t code[]={0xbeeb03ff,2,0xf0000000u|(32u<<18),0,0xf0000000u|(37u<<18),0,
                     0,0,24u<<8,0,123,0};
    memcpy(code+6,"OrbShdr\7",8);
    memcpy(guestA,code,sizeof code);
    CHECK(g3FilteredFragment(regs,123,g3Read));
    CHECK(!g3FilteredFragment(regs,124,g3Read));
    uint32_t reject[]={0xf0000000u,0xf0000000u|(14u<<18),0xf0000000u|(36u<<18),
                       0xf0000000u|(32u<<18)|(1u<<12)};
    for (unsigned i=0;i<sizeof reject/sizeof reject[0];++i) {
        memcpy(guestA+16,&reject[i],4);
        CHECK(!g3FilteredFragment(regs,123,g3Read));
    }
    G3Stage stage={.samplers=2,.samplerAt={0,4}};
    CHECK(g3NormalizedSamplers(&stage));
    stage.descriptors[4]=1u<<15;
    CHECK(!g3NormalizedSamplers(&stage));

    MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
    NSError *error=nil;
    CHECK([screen.replay begin:&error]);
    uint32_t t[8]; fillDescriptor(t,37,13);
    t[2]=511|(511u<<14);
    t[4]=543u<<13; // 544 padded texels
    CHECK(!g3ReducibleBC(t));
    t[3]|=2u<<16;
    CHECK(g3ReducibleBC(t));
    --t[2]; CHECK(!g3ReducibleBC(t)); ++t[2];
    const unsigned skip=17*16*1024,next=9*8*1024;
    CHECK(g3OverlayMaterialBytes(t)==skip+next+5*4*1024);
    for (unsigned i=0;i<3;++i) {
        uint32_t plane[8];
        fillDescriptor(plane,(unsigned[]){10,35,1}[i],13);
        unsigned edge=(unsigned[]){8,32,256}[i];
        plane[2]=(edge-1)|((edge-1)<<14);
        plane[4]=(edge-1)<<13;
        if (i==1) plane[3]|=4u<<16;
        const size_t expected[]={256,5*512,65536};
        CHECK(g3OverlayQuadBytes(plane,i)==expected[i]);
        CHECK(!g3OverlayQuadBytes(plane,(i+1)%3));
        CHECK(!g3OverlayQuadBytes(plane,3));
        plane[4]+=1u<<13;
        CHECK(!g3OverlayQuadBytes(plane,i));
        plane[4]-=1u<<13;
        plane[3]^=1u<<16;
        CHECK(!g3OverlayQuadBytes(plane,i));
        plane[3]^=1u<<16;
        plane[3]|=1u<<12;
        CHECK(!g3OverlayQuadBytes(plane,i));
    }
    uint32_t cube[8];
    memcpy(cube,t,sizeof(cube));
    cube[3]=(cube[3]&0x0fffffff)|(11u<<28);
    CHECK(g3OverlayMaterialBytes(cube)==6*g3OverlayMaterialBytes(t));
    cube[2]--;
    CHECK(!g3OverlayMaterialBytes(cube));
    cube[2]++;
    cube[3]|=1u<<12;
    CHECK(!g3OverlayMaterialBytes(cube));
    cube[3]=t[3]|(15u<<16);
    CHECK(!g3OverlayMaterialBytes(cube));
    cube[3]=t[3];
    cube[4]=510u<<13;
    CHECK(!g3OverlayMaterialBytes(cube));
    memset(guestA,0x11,skip);
    memset(guestA+skip,0x22,next);
    memset(guestA+skip+next,0x33,5*4*1024);
    rejectAt=GuestAddress; // prove the largest mip is never read
    id<MTLTexture> low=[screen material:t multisample:NO reduce:YES];
    CHECK(low && low.width==256 && low.height==256 && low.mipmapLevelCount==2);
    CHECK([screen material:t multisample:NO reduce:YES]==low);
    for (unsigned level=0;level<2;level++) {
        uint8_t block[16];
        [low getBytes:block bytesPerRow:16 fromRegion:MTLRegionMake2D(0,0,4,4) mipmapLevel:level];
        for (unsigned j=0;j<16;j++) CHECK(block[j]==(level ? 0x33 : 0x22));
    }
    CHECK(![screen material:t]); // exact read cannot reuse a reduced image
    CHECK(![screen.replay reclaimSampledTextures]); // still in flight
    [screen.replay encoded:@[low]];
    CHECK([screen.replay submit:YES error:&error] && [screen.replay begin:&error]);
    // A rejected cache hit must not manufacture a new GPU reader.
    CHECK(![screen material:t]);
    CHECK([screen.replay reclaimSampledTextures]==low.allocatedSize);
    CHECK([screen material:t multisample:NO reduce:YES].width==256);
    rejectAt=0;
    id<MTLTexture> full=[screen material:t];
    CHECK(full && full.width==512 && full.mipmapLevelCount==3 && full!=low);
    CHECK([screen material:t multisample:NO reduce:YES]==full);
    [screen.replay wrote:GuestAddress+skip bytes:4];
    CHECK([screen material:t multisample:NO reduce:YES].width==256);
    [screen.replay wrote:GuestAddress bytes:4];
    rejectAt=GuestAddress+skip;
    CHECK(![screen material:t multisample:NO reduce:YES]);
    rejectAt=0;
    CHECK([screen.replay submit:YES error:&error]);
    CHECK([screen.replay begin:&error]);
    remapAt=GuestAddress+skip+next;
    CHECK(![screen material:t multisample:NO reduce:YES]);
    CHECK(![screen.replay sampled:[NSData dataWithBytes:t length:sizeof t]]);
    unrelatedAt=remapAt;
    remapAt=0; physical=0x1000; generation+=2;
    CHECK([screen material:t multisample:NO reduce:YES].width==256);
    unrelatedAt=0;
    CHECK([screen.replay submit:YES error:&error]);
    puts("PASS: filtered BC mips, padded pitch, promotion and whole-range invalidation");
    return 0;
}

int main(void) {
    CHECK(checkMaterialRows()==0);
    @autoreleasepool {
        if (@available(macOS 26.0,*)) {
            id<MTLDevice> device=MTLCreateSystemDefaultDevice();
            if (!device || ![device supportsFamily:MTLGPUFamilyMetal4]) {
                fprintf(stderr,"Metal 4 device unavailable\n"); return 77;
            }
            CHECK(checkTiledRefresh(device)==0);
            CHECK(checkMaterialArray(device)==0);
            CHECK(checkCubeMips(device)==0);
            CHECK(checkThinLayout(device)==0);
            CHECK(checkPaddedSurfaces(device)==0);
            CHECK(checkBC3Pressure(device)==0);
            CHECK(checkFilteredBC(device)==0);
            CHECK(checkPressureTrim(device)==0);
            CHECK(checkLargeBC(device,35)==0);
            CHECK(checkLargeBC(device,37)==0);
            MaterialScreen *screen=[[MaterialScreen alloc] initWithDevice:device];
            CHECK(screen.replay);
            memset(guestA,0x11,sizeof(guestA)); memset(guestB,0x55,sizeof(guestB));
            uint32_t live[8]; fillDescriptor(live,10,13);
            MTLTextureDescriptor *liveDesc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                width:8 height:8 mipmapped:NO];
            liveDesc.usage=MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
            id<MTLTexture> liveA=[device newTextureWithDescriptor:liveDesc];
            id<MTLTexture> liveB=[device newTextureWithDescriptor:liveDesc];
            CHECK(liveA && liveB && liveA!=liveB);
            MTLTextureDescriptor *samples=[liveDesc copy];
            samples.textureType=MTLTextureType2DMultisample;
            samples.sampleCount=2;
            samples.storageMode=MTLStorageModePrivate;
            samples.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
            id<MTLTexture> ms=[device newTextureWithDescriptor:samples];
            CHECK(ms);
            [screen setSurface:ms at:GuestAddress];
            uint32_t desc[8]; fillDescriptor(desc,10,4);
            desc[3]=(14u<<28)|(4u<<20)|(1u<<16)|0xfac;
            CHECK([screen material:desc multisample:YES reduce:NO]==ms);
            CHECK([screen material:desc multisample:NO reduce:NO]==nil); // resolveColor is stubbed
            [screen setSurface:liveA at:GuestAddress];
            CHECK([screen material:live]==liveA);
            [screen setSurface:liveB at:GuestAddress];
            CHECK([screen material:live]==liveB);
            [screen setSurface:nil at:GuestAddress];
            guestMapped=NO;
            CHECK(![screen material:live]);
            guestMapped=YES;

            MTLTextureDescriptor *volumeDesc=[MTLTextureDescriptor new];
            volumeDesc.textureType=MTLTextureType3D;
            volumeDesc.pixelFormat=MTLPixelFormatRGBA8Unorm;
            volumeDesc.width=8; volumeDesc.height=8; volumeDesc.depth=2;
            volumeDesc.usage=MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
            id<MTLTexture> liveVolume=[device newTextureWithDescriptor:volumeDesc];
            uint32_t live3D[8]; fillDescriptor(live3D,12,8);
            live3D[1]|=7u<<26;
            live3D[3]=(10u<<28)|0x977;
            live3D[4]|=1;
            CHECK(liveVolume);
            [screen setSurface:liveVolume at:GuestAddress];
            id<MTLTexture> mapped=[screen material:live3D];
            CHECK(mapped.parentTexture==liveVolume && [screen material:live3D]==mapped);
            [screen setSurface:nil at:GuestAddress];
            CHECK(![screen material:live3D]);
            puts("PASS: live surface lookup and replacement");

            uint32_t t[8]; fillDescriptor(t,10,13);
            id<MTLTexture> first=[screen material:t];
            CHECK(pixelIs(first,0x11,YES));
            NSData *groupKey=[NSData dataWithBytes:t length:sizeof(t)];
            CHECK([screen groupMaterial:groupKey descriptor:t]==first);
            [screen setSurface:liveB at:GuestAddress];
            CHECK(![screen groupMaterial:groupKey descriptor:t]);
            [screen setSurface:nil at:GuestAddress];
            CHECK([screen material:t]==first);
            [screen rotateKeys]; // evict the interned NSData, not Replay's region
            CHECK([screen material:t]==first);
            memset(guestA,0x22,sizeof(guestA));
            [screen.replay wrote:GuestAddress bytes:256];
            CHECK(![screen groupMaterial:groupKey descriptor:t]);
            id<MTLTexture> changed=[screen material:t];
            CHECK(changed && changed!=first && pixelIs(changed,0x22,YES));
            guestMapped=NO; generation+=2;
            CHECK(![screen material:t]);
            physical=0x20000; guestMapped=YES; generation+=2;
            id<MTLTexture> remapped=[screen material:t];
            CHECK(remapped && remapped!=changed && pixelIs(remapped,0x55,YES));
            CHECK([screen material:t]==remapped);
            CHECK([screen groupMaterial:groupKey descriptor:t]==remapped);
            puts("PASS: texture hits and invalidation");

            // These decoder planes must snapshot live guest bytes every time,
            // even when no tracked GPU write or mapping change occurred.
            uint32_t plane[8]; fillDescriptor(plane,1,8);
            memset(guestB,0x31,sizeof(guestB));
            id<MTLTexture> p1=[screen material:plane];
            CHECK(pixelIs(p1,0x31,NO));
            memset(guestB,0x69,sizeof(guestB));
            id<MTLTexture> p2=[screen material:plane];
            CHECK(p2 && p2!=p1 && pixelIs(p2,0x69,NO));
            // Linear RGBA8 can have padding between rows and can change
            // without a mapping event. Check both the bytes and the view.
            uint32_t rgba[8]; fillDescriptor(rgba,10,8);
            rgba[4]=15u<<13;
            rgba[3]=(rgba[3]&~4095u)|0xf2e;
            memset(guestB+16*4,0x2a,8*4);
            id<MTLTexture> rowImage=[screen material:rgba];
            CHECK(rowImage.pixelFormat==MTLPixelFormatRGBA8Unorm &&
                  rowImage.swizzle.red==MTLTextureSwizzleBlue && rowImage.swizzle.blue==MTLTextureSwizzleRed);
            uint8_t rowPixel[4]={0};
            [rowImage getBytes:rowPixel bytesPerRow:4 fromRegion:MTLRegionMake2D(7,1,1,1) mipmapLevel:0];
            CHECK(rowPixel[0]==0x2a && rowPixel[3]==0x2a);
            memset(guestB,0x96,sizeof(guestB));
            CHECK(pixelIs([screen material:rgba],0x96,YES));
            rgba[1]|=9u<<26;
            CHECK([screen material:rgba].pixelFormat==MTLPixelFormatRGBA8Unorm_sRGB);
            rgba[3]|=1u<<16;
            CHECK(![screen material:rgba]);
            rgba[3]&=~(1u<<16);
            guestMapped=NO;
            CHECK(![screen material:rgba]);
            guestMapped=YES;
            uint32_t volume[8]; fillDescriptor(volume,10,8);
            volume[3]=(10u<<28)|(8u<<20)|0xfac;
            volume[4]|=1; // depth 2
            memset(guestB,0x17,sizeof(guestB));
            id<MTLTexture> v1=[screen material:volume];
            CHECK(volumePixelIs(v1,0x17));
            memset(guestB,0x5a,sizeof(guestB));
            id<MTLTexture> v2=[screen material:volume];
            CHECK(v2 && v2!=v1 && volumePixelIs(v2,0x5a));
            puts("PASS: dynamic guest snapshots");

            uint32_t sampler[4]={0};
            id<MTLSamplerState> s1=[screen materialSampler:sampler];
            CHECK(s1 && [screen materialSampler:sampler]==s1 && screen.samplerCount==1);
            sampler[3]=1; // the complete 16-byte descriptor is the key
            CHECK([screen materialSampler:sampler] && screen.samplerCount==2);
            sampler[3]=0;
            CHECK([screen materialSampler:sampler]==s1 && screen.samplerCount==2);
            puts("PASS: sampler identity and descriptor changes");

            nvn_hmap keys={0},states={0};
            __weak NSData *weakData=nil;
            @autoreleasepool {
                uint32_t key[8]={1,2,3,4,5,6,7,8};
                NSData *data=g3MaterialKey(&keys,key);
                CHECK(data && data==g3MaterialKey(&keys,key));
                weakData=data;
                key[7]++;
                CHECK(![data isEqual:g3MaterialKey(&keys,key)]);
            }
            CHECK(weakData);
            nvn_hm_clear(&keys,g3MaterialRelease);
            CHECK(!weakData);
            for (uint32_t i=0;i<G3MaterialKeyLimit+1;i++) {
                @autoreleasepool {
                    uint32_t key[8]={i};
                    CHECK(g3MaterialKey(&keys,key));
                    CHECK(keys.n<=G3MaterialKeyLimit);
                }
            }
            __weak NSObject *weakSampler=nil;
            NSMutableArray *inFlight=[NSMutableArray array];
            @autoreleasepool {
                NSObject *object=[NSObject new];
                uint32_t key[4]={0};
                weakSampler=object;
                g3MaterialKeepSampler(&states,key,(id<MTLSamplerState>)(id)object);
                [inFlight addObject:object];
            }
            CHECK(weakSampler);
            for (uint32_t i=1;i<=G3MaterialSamplerLimit;i++) {
                @autoreleasepool {
                    uint32_t key[4]={i};
                    NSObject *object=[NSObject new];
                    g3MaterialKeepSampler(&states,key,(id<MTLSamplerState>)(id)object);
                    CHECK(states.n<=G3MaterialSamplerLimit);
                }
            }
            CHECK(weakSampler); // a command batch still owns the evicted sampler
            [inFlight removeAllObjects];
            CHECK(!weakSampler);
            freeMap(&keys); freeMap(&states);
            puts("PASS: bounded ownership");
            return 0;
        }
        fprintf(stderr,"macOS 26 or newer required\n");
        return 77;
    }
}
