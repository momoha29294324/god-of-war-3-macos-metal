// SPDX-License-Identifier: GPL-2.0-or-later
#import "TextureCapture.h"
#import "TextureTraceUI.h"
#include <zlib.h>
#include "TileLayout.h"

extern int runtime_memory_metal_snapshot(uintptr_t address,void *out,uint64_t size);

static NSMutableDictionary *describe(const uint32_t *t,BOOL fragment,NSUInteger slot) {
    return [@{@"stage":fragment ? @"fragment":@"vertex",@"slot":@(slot),
        @"type":@(t[3]>>28),@"format":@((t[1]>>20)&63),@"numeric":@((t[1]>>26)&15),
        @"width":@((t[2]&16383)+1),@"height":@(((t[2]>>14)&16383)+1),
        @"pitch":@(((t[4]>>13)&16383)+1),@"tile":@((t[3]>>20)&31),
        @"firstMip":@((t[3]>>12)&15),@"lastMip":@((t[3]>>16)&15),
        @"hasAddress":@(t[0]!=0 || (t[1]&63)!=0)} mutableCopy];
}

static void publish(NSDictionary *result,G3TraceState status) {
    G3TraceCounts counts=g3TraceCounts();
    NSMutableDictionary *report=[result mutableCopy];
    report[@"schema"]=@1;
    report[@"timeUTC"]=[[NSISO8601DateFormatter new] stringFromDate:NSDate.date];
    report[@"observed"]=@{@"readRanges":@(counts.reads),@"tilings":@(counts.tiles),@"writes":@(counts.writes),
                          @"wadReads":@(counts.wadReads),@"wadTilings":@(counts.wadTiles)};
    NSError *error=nil;
    NSData *json=[NSJSONSerialization dataWithJSONObject:report
        options:NSJSONWritingPrettyPrinted|NSJSONWritingSortedKeys error:&error];
    NSURL *url=g3TraceReportURL();
    if (!json || !url || ![json writeToURL:url options:NSDataWritingAtomic error:&error]) {
        NSLog(@"Texture report failed: %@",error);
        status=G3TraceFailed;
    }
    g3TraceFinish(status);
}

void g3TraceBindingFailure(const uint32_t *t,BOOL fragment,NSUInteger slot,NSInteger expected,NSInteger actual,
                           id<MTLTexture> surface,BOOL rejectedOwner) {
    // Don't read incomplete GPU work or wait on a rejected draw.
    g3TraceRequest();
    if (!g3TraceClaim() && g3TraceState()!=G3TraceCapturing) return;
    NSMutableDictionary *failure=describe(t,fragment,slot);
    failure[@"expectedMetalType"]=@(expected);
    failure[@"actualMetalType"]=actual<0 ? NSNull.null : @(actual);
    failure[@"rejectedColorSource"]=@(rejectedOwner);
    if (surface) failure[@"surface"]=@{@"width":@(surface.width),@"height":@(surface.height),
        @"metalFormat":@(surface.pixelFormat),@"samples":@(surface.sampleCount)};
    publish(@{@"kind":@"bindingFailure",@"failure":failure},G3TraceSaved);
}

static NSString *crc(NSData *data) {
    return [NSString stringWithFormat:@"%08x",(unsigned)crc32(0,data.bytes,(uInt)data.length)];
}

static unsigned blockSize(unsigned fmt,MTLPixelFormat pixel) {
    switch (fmt) {
        case 35: return pixel==MTLPixelFormatBC1_RGBA || pixel==MTLPixelFormatBC1_RGBA_sRGB ? 8 : 0;
        case 36: return pixel==MTLPixelFormatBC2_RGBA || pixel==MTLPixelFormatBC2_RGBA_sRGB ? 16 : 0;
        case 37: return pixel==MTLPixelFormatBC3_RGBA || pixel==MTLPixelFormatBC3_RGBA_sRGB ? 16 : 0;
        case 38: return pixel==MTLPixelFormatBC4_RUnorm ? 8 : 0;
        case 39: return pixel==MTLPixelFormatBC5_RGUnorm ? 16 : 0;
        case 41: return pixel==MTLPixelFormatBC7_RGBAUnorm || pixel==MTLPixelFormatBC7_RGBAUnorm_sRGB ? 16 : 0;
        default: return 0;
    }
}

@interface G3TextureSample : NSObject
@property(nonatomic,strong) id<MTLTexture> image;
@property(nonatomic,strong) NSMutableDictionary *info;
@property(nonatomic,strong) NSData *raw;
@property(nonatomic) G3TextureOrigin origin;
@property(nonatomic) unsigned bytes;
@end

@implementation G3TextureSample
- (void)compare {
    const unsigned cols=(_image.width+3)/4,rows=(_image.height+3)/4;
    unsigned tiles=[_info[@"tileColumns"] unsignedIntValue];
    size_t rowBytes=cols*_bytes,length=rowBytes*rows;
    NSMutableData *guest=[NSMutableData dataWithLength:length],*metal=[NSMutableData dataWithLength:length];
    // Scalar reference independent of the optimized upload path.
    for (unsigned y=0;y<rows;y++) for (unsigned x=0;x<cols;x++) {
        unsigned at=((y/8)*tiles+x/8)*64;
        for (unsigned i=0;i<3;i++) at|=((x>>i&1)|((y>>i&1)<<1))<<(2*i);
        memcpy((uint8_t *)guest.mutableBytes+y*rowBytes+x*_bytes,(const uint8_t *)_raw.bytes+at*_bytes,_bytes);
    }
    [_image getBytes:metal.mutableBytes bytesPerRow:rowBytes
          fromRegion:MTLRegionMake2D(0,0,_image.width,_image.height) mipmapLevel:0];
    _info[@"guestCRC32"]=crc(guest);
    _info[@"metalCRC32"]=crc(metal);
    _info[@"guestVsMetal"]=@([guest isEqualToData:metal]);
    if (![_info[@"guestVsMetal"] boolValue]) {
        const uint8_t *a=guest.bytes,*b=metal.bytes;
        size_t off=0;
        while (off<length && a[off]==b[off]) ++off;
        _info[@"firstDifferentBlockXY"]=@[@(off%rowBytes/_bytes),@(off/rowBytes)];
    }
    G3TextureOrigin o=_origin;
    _info[@"lastObservedWrite"]=@[@"unknown",@"dma",@"backing",@"readback"][o.writer];
    _info[@"writeHistoryTruncated"]=@(o.overwrittenHistory);
    if (!o.entry || o.columns!=cols || o.rows!=rows || o.bytes!=_bytes) {
        _info[@"source"]=o.partial ? @"partial" : (o.serial ? @"unmatched" : @"unknown");
        return;
    }
    size_t span=((size_t)(rows-1)*o.pitch+cols)*_bytes;
    if (span>o.available || span>8*1024*1024) { _info[@"source"]=@"outOfRange"; return; }
    char name[256];
    NSMutableData *wad=[NSMutableData dataWithLength:span];
    if (!g3TraceWad(o.entry,o.offset,wad.mutableBytes,span,name,sizeof(name))) {
        _info[@"source"]=@"readError";
        return;
    }
    uint8_t *p=wad.mutableBytes;
    if (o.pitch!=cols)
        for (unsigned y=1;y<rows;y++) memmove(p+y*rowBytes,p+(size_t)y*o.pitch*_bytes,rowBytes);
    wad.length=length;
    _info[@"source"]=@"wadRange";
    _info[@"wad"]=[NSString stringWithUTF8String:name] ?: @"<invalid UTF-8>";
    _info[@"offset"]=@(o.offset);
    _info[@"wadCRC32"]=crc(wad);
    _info[@"wadVsGuest"]=@([wad isEqualToData:guest]);
    _info[@"wadVsMetal"]=@([wad isEqualToData:metal]);
}
@end

@implementation G3TextureCapture {
    NSMutableArray<G3TextureSample *> *_samples;
    NSMutableSet *_seen;
    NSUInteger _size,_unsupported,_limited,_unreadable;
}
- (instancetype)init {
    if ((self=[super init])) {
        _samples=[NSMutableArray array];
        _seen=[NSMutableSet set];
    }
    return self;
}
- (void)observe:(id<MTLTexture>)image descriptor:(const uint32_t *)t fragment:(BOOL)fragment slot:(NSUInteger)slot {
    unsigned bytes=blockSize((t[1]>>20)&63,image.pixelFormat);
    unsigned width=(t[2]&16383)+1,height=((t[2]>>14)&16383)+1,pitch=((t[4]>>13)&16383)+1;
    if (!bytes || t[3]>>28!=9 || ((t[3]>>20)&31)!=13 || ((t[3]>>12)&15) || pitch<width ||
        image.textureType!=MTLTextureType2D || image.storageMode!=MTLStorageModeShared ||
        image.usage!=MTLTextureUsageShaderRead || image.sampleCount!=1 ||
        image.width!=width || image.height!=height) { ++_unsupported; return; }
    uintptr_t addr=((uintptr_t)t[0]|((uintptr_t)(t[1]&63)<<32))<<8;
    NSArray *key=@[@((uintptr_t)(__bridge void *)image),@(addr),@(pitch)];
    if ([_seen containsObject:key]) return;
    G3ThinLayout layout;
    size_t size=g3_thin_layout(pitch,height,bytes,1,1,(t[3]>>25)&1,&layout);
    if (!size) { ++_unsupported; return; }
    if (_seen.count>=256 || size>8*1024*1024 || size+_size>24*1024*1024) { ++_limited; return; }
    [_seen addObject:key];
    NSMutableData *raw=[NSMutableData dataWithLength:size];
    if (!runtime_memory_metal_snapshot(addr,raw.mutableBytes,size)) { ++_unreadable; return; }
    G3TextureSample *s=[G3TextureSample new];
    s.image=image;
    s.info=describe(t,fragment,slot);
    s.info[@"tileColumns"]=@(layout.level[0].tileColumns);
    s.origin=g3TraceLookup(addr,size);
    s.bytes=bytes;
    s.raw=raw;
    [_samples addObject:s];
    _size+=size;
}
- (void)exportAfterDrain {
    NSMutableArray *textures=[NSMutableArray array];
    unsigned mismatches=0,sources=0,sourceDifferences=0;
    for (G3TextureSample *s in _samples) @autoreleasepool {
        [s compare];
        if (![s.info[@"guestVsMetal"] boolValue]) ++mismatches;
        if (s.info[@"wadVsGuest"]) {
            ++sources;
            if (![s.info[@"wadVsGuest"] boolValue]) ++sourceDifferences;
        }
        [textures addObject:s.info];
    }
    publish(@{@"kind":@"frame",@"textures":textures,@"compared":@(textures.count),
        @"guestMetalDifferences":@(mismatches),@"wadRanges":@(sources),@"wadGuestDifferences":@(sourceDifferences),
        @"unsupportedBindings":@(_unsupported),@"budgetSkippedBindings":@(_limited),
        @"unreadable":@(_unreadable)},textures.count ? G3TraceSaved : G3TraceEmpty);
}
@end
