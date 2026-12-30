// SPDX-License-Identifier: GPL-2.0-or-later
#import "MetalPipelines.h"
#if G3_PLAY_ASPECT
#import "SingleSampleMSL.h"
#include "PlayQuality.h"
#endif
#include "PsoArchivePolicy.h"
#include "RenderOptions.h"
#include "GuestAux.h"
#include "PsoResident.h"
#include "PsoLimits.h"
#import "PsoExactKey.h"
#import "MobileLog.h"
#include "NxTiming.h"
#if TARGET_OS_IOS
#define TRACE_START(v) uint64_t v=g3HitchStart()
#define TRACE_END(v,k,w,ok) g3HitchStage(v,k,w,ok)
#elif defined(G3_HOST_EOP_PROBE) && G3_NX_AGGREGATES
// A cold archive hit can block longer than a compile. In an opt-in Mac
// capture retain the stage and duration without emitting guest identifiers.
static void g3AuditPipelineStage(uint64_t start,const char *stage,BOOL warm,BOOL ok) {
    if (!start) return;
    uint64_t elapsed=g3NxNow()-start;
    if (elapsed>=2000000)
        fprintf(stderr,"pso-audit-stage kind=%s warm=%d ok=%d ns=%llu\n",stage,warm,ok,elapsed);
}
#define TRACE_START(v) uint64_t v=_seedCapture ? g3NxNow() : 0
#define TRACE_END(v,k,w,ok) g3AuditPipelineStage(v,k,w,ok)
#else
#define TRACE_START(v) ((void)0)
#define TRACE_END(...) ((void)0)
#endif
#include "PerfPhases.h"
#import <CommonCrypto/CommonDigest.h>
#import <CoreFoundation/CoreFoundation.h>
#import <fcntl.h>
#import <stdatomic.h>
#import <sys/sysctl.h>
#import <sys/stat.h>
#import <sys/file.h>
#ifndef G3_TRANSLATOR_ID
#import <mach-o/dyld.h>
#import <mach-o/loader.h>
#endif
#import <unistd.h>
#import <time.h>
#include "LiveRecord.h"
#import "LiveVariantFiles.h"

// Only the immediate PM4 lookahead can submit runtime predictions.
enum { G3PredictionBudget = 8,
       G3PsoPendingMax = 2, G3VertexSlots = 31, G3ColorSlots = 8 };

static NSString *g3Digest(NSArray<NSData *> *parts) {
    CC_SHA256_CTX ctx;
    CC_SHA256_Init(&ctx);
    for (NSData *part in parts) {
        uint64_t size = part.length;
        CC_SHA256_Update(&ctx, &size, sizeof(size));
        const uint8_t *bytes = part.bytes;
        while (size) {
            CC_LONG count = (CC_LONG)MIN(size, (uint64_t)UINT32_MAX);
            CC_SHA256_Update(&ctx, bytes, count);
            bytes += count;
            size -= count;
        }
    }
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256_Final(digest, &ctx);
    NSMutableString *hex = [NSMutableString stringWithCapacity:sizeof(digest) * 2];
    for (unsigned i = 0; i < sizeof(digest); i++) [hex appendFormat:@"%02x", digest[i]];
    return hex;
}

static NSString *g3LibraryHash(const uint8_t *digest) {
    static const char hex[]="0123456789abcdef";
    char key[65]={0};
    for (unsigned i=0;i<32;i++) {
        key[i*2]=hex[digest[i]>>4];
        key[i*2+1]=hex[digest[i]&15];
    }
    return [NSString stringWithUTF8String:key];
}

@implementation G3PsoLibraries {
    NSFileHandle *_file;
    NSMutableDictionary<NSString *,NSArray *> *_ranges;
    NSMapTable<id<MTLLibrary>,NSString *> *_names;
    NSMapTable<NSString *,id<MTLLibrary>> *_loaded;
}
- (instancetype)initWithFile:(NSFileHandle *)file {
    if (!(self=[super init])) return nil;
    _file=file;
    _ranges=[NSMutableDictionary dictionary];
    _names=[NSMapTable mapTableWithKeyOptions:NSPointerFunctionsObjectPointerPersonality|NSPointerFunctionsWeakMemory
                                valueOptions:NSPointerFunctionsStrongMemory];
    _loaded=[NSMapTable strongToWeakObjectsMapTable];
    return self;
}
- (void)addHash:(const uint8_t *)digest offset:(uint64_t)offset size:(uint32_t)size stage:(unsigned)stage {
    NSString *key=g3LibraryHash(digest);
    _ranges[key]=@[@(offset),@(size),@(stage)];
}
- (BOOL)contains:(NSString *)key stage:(unsigned)stage {
    NSArray *range=_ranges[key];
    return range && [range[2] unsignedIntValue]==stage;
}
- (NSString *)nameForLibrary:(id<MTLLibrary>)library {
    @synchronized(self) { return [_names objectForKey:library]; }
}
- (BOOL)bind:(id<MTLLibrary>)lib key:(NSString *)key {
    if (!lib || !_ranges[key]) return NO;
    @synchronized(self) {
        [_names setObject:key forKey:lib];
        [_loaded setObject:lib forKey:key];
    }
    return YES;
}
- (id<MTLLibrary>)library:(NSString *)key device:(id<MTLDevice>)device {
    @synchronized(self) {
        id<MTLLibrary> loaded=[_loaded objectForKey:key];
        if (loaded) return loaded;
    }
    NSArray *range=_ranges[key];
    if (!range) return nil;
    uint32_t size=[range[1] unsignedIntValue];
    void *data=malloc(size);
    if (!data) return nil;
    uint8_t hash[32];
    if (pread(_file.fileDescriptor,data,size,[range[0] longLongValue])!=size ||
        ![g3LibraryHash(CC_SHA256(data,size,hash)) isEqual:key]) {
        free(data);
        return nil;
    }
    dispatch_data_t payload=dispatch_data_create(data,size,nil,DISPATCH_DATA_DESTRUCTOR_FREE);
    id<MTLLibrary> lib=[device newLibraryWithData:payload error:nil];
    if (![lib.functionNames containsObject:@"g3_live"] || ![self bind:lib key:key]) return nil;
    return lib;
}
@end

static NSData *g3Text(NSString *text) { return [text dataUsingEncoding:NSUTF8StringEncoding] ?: [NSData data]; }

// Play fingerprints the actual translator object and its linked libraries.
// Standalone tools without those build inputs must stay executable-scoped.
static NSData *g3LiveTranslatorBuild(void) {
#ifdef G3_TRANSLATOR_ID
    return g3Text(@G3_TRANSLATOR_ID);
#else
    const struct mach_header_64 *h=(const struct mach_header_64 *)_dyld_get_image_header(0);
    if (!h || h->magic!=MH_MAGIC_64 || h->sizeofcmds>(1u<<20) || h->ncmds>4096) return nil;
    const uint8_t *p=(const uint8_t *)(h+1),*end=p+h->sizeofcmds;
    for (uint32_t i=0;i<h->ncmds;i++) {
        struct load_command c;
        if ((size_t)(end-p)<sizeof(c)) return nil;
        memcpy(&c,p,sizeof(c));
        if (c.cmdsize<sizeof(c) || c.cmdsize>(size_t)(end-p)) return nil;
        if (c.cmd==LC_UUID && c.cmdsize==sizeof(struct uuid_command)) {
            struct uuid_command u; memcpy(&u,p,sizeof(u));
            return [NSData dataWithBytes:u.uuid length:sizeof(u.uuid)];
        }
        p+=c.cmdsize;
    }
    return nil;
#endif
}

static BOOL g3String(id value, NSUInteger maxLength, BOOL identifier) {
    if (![value isKindOfClass:NSString.class]) return NO;
    NSString *s = value;
    NSData *bytes = [s dataUsingEncoding:NSUTF8StringEncoding];
    if (!bytes.length || bytes.length > maxLength) return NO;
    NSCharacterSet *bad = identifier ? [[NSCharacterSet characterSetWithCharactersInString:
        @"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_"] invertedSet] : NSCharacterSet.controlCharacterSet;
    return [s rangeOfCharacterFromSet:bad].location == NSNotFound;
}

// JSON numbers must be actual nonnegative integers, not floats, booleans,
// negative numbers, strings or huge values silently truncated by NSUInteger.
static BOOL g3Number(id value, uint64_t maximum) {
    if (![value isKindOfClass:NSNumber.class] || CFGetTypeID((__bridge CFTypeRef)value) == CFBooleanGetTypeID() ||
        CFNumberIsFloatType((__bridge CFNumberRef)value)) return NO;
    NSNumber *n = value;
    return [n compare:@0] != NSOrderedAscending && [n compare:@(maximum)] != NSOrderedDescending;
}

static BOOL g3Array(id value, NSUInteger count) {
    return [value isKindOfClass:NSArray.class] && [value count] == count;
}

// Only formats used by this renderer are accepted from a manifest. New formats
// still work: the original descriptor is compiled directly on demand.
static BOOL g3ColorFormat(NSUInteger f) {
    switch (f) {
        case MTLPixelFormatInvalid:
        case MTLPixelFormatR8Unorm:
        case MTLPixelFormatR8Uint:
        case MTLPixelFormatR16Float:
        case MTLPixelFormatRG8Unorm:
        case MTLPixelFormatR32Float:
        case MTLPixelFormatRG16Float:
        case MTLPixelFormatRGBA8Unorm:
        case MTLPixelFormatRGBA8Unorm_sRGB:
        case MTLPixelFormatBGRA8Unorm:
        case MTLPixelFormatBGRA8Unorm_sRGB:
        case MTLPixelFormatRGB10A2Unorm:
        case MTLPixelFormatRG32Float:
        case MTLPixelFormatRGBA16Float:
        case MTLPixelFormatRGBA32Float:
            return YES;
        default: return NO;
    }
}

static BOOL g3VertexFormat(NSUInteger f) { return f <= 42 || (f >= 45 && f <= 55); }

static BOOL g3NoLinks(MTL4StaticLinkingDescriptor *links) {
    return !links.functionDescriptors.count && !links.privateFunctionDescriptors.count && !links.groups.count;
}

@implementation G3PsoExactKey {
    NSUInteger _fullHash;
}
- (instancetype)initWithData:(NSData *)data {
    if (!(self=[super init]) || !data.length || data.length>UINT32_MAX) return nil;
    _data=[data copy];
    // Foundation's NSData hash can give every descriptor sharing a long
    // prefix one bucket. Keep exact equality and mix all bounded key bytes.
    _fullHash=(NSUInteger)nvn_hm_hash(_data.bytes,(uint32_t)_data.length);
    return self;
}
- (NSUInteger)hash { return _fullHash; }
- (BOOL)isEqual:(id)obj {
    if (obj==self) return YES;
    if (![obj isMemberOfClass:G3PsoExactKey.class]) return NO;
    G3PsoExactKey *other=obj;
    return _fullHash==other->_fullHash && [_data isEqualToData:other->_data];
}
- (id)copyWithZone:(NSZone *)zone { (void)zone; return self; }
@end

@interface G3PipelineEntry : NSObject
@property(nonatomic, strong) NSCondition *condition;
@property(nonatomic, strong, nullable) id pipeline;
@property(nonatomic, strong, nullable) NSError *error;
@property(nonatomic) BOOL done;
// Protected by the owning cache lock. A demanded build can claim a
// queued descriptor before the utility worker gets it (nxnative 7385d9c7
// pso_pend_take); a worker with the old token must then do nothing.
@property(nonatomic) BOOL running, recent, failedSpeculation, demanded;
@property(nonatomic) BOOL startupTracked; // ownership follows the entry, not the speculative queue slot
@end
@implementation G3PipelineEntry
@end

#if TARGET_OS_OSX
// Device-native Metal binaries are never portable between Apple platforms.
static NSString *g3MacBinaryABI(id<MTLDevice> device) {
    if (!device.registryID || !device.name.length || !device.architecture.name.length) return nil;
    char build[128]={0};
    size_t length=sizeof(build);
    // Apple GPU Metal drivers ship with macOS. Bind to the exact Darwin OS
    // build, SDK/toolchain and descriptor ABI in addition to the shared
    // device/architecture/metallib identity and Metal's own compatibility check.
    if (sysctlbyname("kern.osversion",build,&length,NULL,0) || length<2 ||
        length>sizeof(build) || build[length-1]) return nil;
    return [NSString stringWithFormat:@"macOS-arm64-metal4-v1/SDK:%u/clang:%u/driverOS:%s",
        (unsigned)__MAC_OS_X_VERSION_MAX_ALLOWED,(unsigned)__apple_build_version__,build];
}
#endif

static char g3PsoWarmQueueKey;


@implementation G3MetalPipelines {
    id<MTLDevice> _device;
    id<MTL4Compiler> _compiler;
    id<MTLLibrary> _guest, _supplement;
    NSSet<NSString *> *_guestNames, *_supplementNames;
    NSString *_identity;
    NSString *_liveScope;
    NSURL *_liveFolder;
    G3PsoLibraries *_prebaked;
    NSArray<NSData *> *_liveInputs;
    NSDictionary<NSString *,NSData *> *_liveWarmSources;
    NSMapTable<NSString *,id<MTLLibrary>> *_liveBanks;
    NSMutableArray<id<MTLLibrary>> *_recentLibraries;
    NSMutableDictionary<NSString *,dispatch_group_t> *_liveBuilds;
    NSMapTable<id<MTLLibrary>,NSString *> *_liveNames;
    NSMutableOrderedSet<NSString *> *_acceptedLiveWrites;
    NSHashTable<id<MTLRenderPipelineState>> *_liveArchiveHits;
    NSMapTable<id<MTLRenderPipelineState>,NSString *> *_livePipelineKeys;
    NSURL *_manifestURL;
    NSData *_seedData;
    NSString *_seedShaderID;
    NSString *_captureName;
    NSMutableOrderedSet<NSData *> *_seedCapture;
    G3MetalArchive *_archive;
    // Successful compiler results only. Archive probes, reimports and
    // joins do not count. A failed capture retried directly counts once.
    atomic_uint _prepBuilt, _warmBuilt, _fixedDemandBuilt, _livePsoDemandBuilt, _unkeyedBuilt, _predicted;
    atomic_uint _liveWarmBuilt, _liveDemandBuilt, _liveKnownBuilt;
    NSCondition *_lock;
    NSMutableDictionary<G3PsoExactKey *, G3PipelineEntry *> *_entries;
    NSMutableOrderedSet<G3PsoExactKey *> *_completed;
    NSMutableDictionary<NSString *, NSData *> *_records;
    NSMutableArray<NSString *> *_recordOrder;
    NSData *_lastWritten;
    NSMutableDictionary<NSString *,NSData *> *_history;
    NSMutableOrderedSet<NSString *> *_historyOrder;
    dispatch_queue_t _warmQueue, _warmWorker, _ioQueue;
    dispatch_group_t _loaded, _warmJobs;
    dispatch_semaphore_t _warmSlots;
    NSCondition *_startup;
    BOOL _startupPlanned, _startupCancelled, _startupFinished;
    NSUInteger _startupDone, _startupTotal, _startupFailed;
    BOOL _writeScheduled, _batchWrites, _visible, _prewarmManifest, _cancelWarm;
    NSUInteger _runningDemand;
}

- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData supplementData:(NSData *)supplementData {
    NSURL *caches=[NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject;
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
                       guestData:guestData supplementData:supplementData caches:caches documents:nil liveImageDigest:nil];
}
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(NSData *)supplementData
               liveImageDigest:(NSData *)image {
    NSURL *caches=[NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject;
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
                       guestData:guestData supplementData:supplementData caches:caches documents:nil liveImageDigest:image];
}

// Path injection for isolated host fixtures, not an environment/config knob.
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                        caches:(NSURL *)caches documents:(NSURL *)documents {
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
                       guestData:guestData supplementData:supplementData caches:caches documents:documents liveImageDigest:nil];
}
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                        caches:(NSURL *)caches documents:(NSURL *)documents liveImageDigest:(NSData *)image {
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
        guestData:guestData supplementData:supplementData caches:caches documents:documents
        liveImageDigest:image seedData:nil shaderID:nil prebaked:nil];
}

- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                        caches:(NSURL *)caches documents:(NSURL *)documents liveImageDigest:(NSData *)image
                      seedData:(NSData *)seed shaderID:(NSString *)shaderID prebaked:(G3PsoLibraries *)prebaked {
    caches=caches ?: [NSFileManager.defaultManager URLsForDirectory:NSCachesDirectory inDomains:NSUserDomainMask].firstObject;
    NSURL *privateFolder=[caches URLByAppendingPathComponent:@"GOW3Metal4" isDirectory:YES];
    NSURL *cacheParent=nil, *trust=nil, *url=nil, *archive=nil;
    NSString *macBinaryABI=nil;
    BOOL binary=g3PsoArchiveRequested(), prewarm=g3PsoManifestRequested();
    // Like nxnative, normal runtime records descriptors even when startup
    // prewarm is off. Unflagged tests/probes do not touch user persistence.
    BOOL storage=(binary || prewarm || g3PsoNormalPlay()) && [device supportsFamily:MTLGPUFamilyMetal4];
#if TARGET_OS_IOS
    if (storage) {
        cacheParent=documents ?: [NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory
                                                                       inDomains:NSUserDomainMask].firstObject;
        trust=[privateFolder URLByAppendingPathComponent:@"pso-integrity" isDirectory:YES];
    }
#else
    (void)documents;
#if TARGET_OS_OSX
    if (storage) macBinaryABI=g3MacBinaryABI(device);
    if (macBinaryABI && privateFolder) {
        cacheParent=[privateFolder URLByAppendingPathComponent:@"mac-metal4-pso-v1" isDirectory:YES];
        trust=[cacheParent URLByAppendingPathComponent:@"integrity" isDirectory:YES];
    }
#endif
#endif
    // Both product entry points use the same bounded manifest and receipt-
    // verified archive layout. Only the root and compatibility policy differ.
    if (storage && trust && cacheParent) {
        NSURL *folder=[cacheParent URLByAppendingPathComponent:@"shader-cache" isDirectory:YES];
        url=[folder URLByAppendingPathComponent:@"pso_user.tsv"];
        if (binary) archive=[folder URLByAppendingPathComponent:@"pso_archive" isDirectory:YES];
    }
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
                       guestData:guestData supplementData:supplementData manifestURL:url
                archiveDirectory:archive trustedDirectory:trust macBinaryABI:macBinaryABI
                  prewarmManifest:prewarm liveImageDigest:image
                  liveFolder:[privateFolder URLByAppendingPathComponent:@"live-variants-v1" isDirectory:YES]
                      seedData:seed shaderID:shaderID prebaked:prebaked];
}

- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                  manifestURL:(NSURL *)manifestURL {
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
                      guestData:guestData supplementData:supplementData manifestURL:manifestURL archiveDirectory:nil];
}

- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                  manifestURL:(NSURL *)manifestURL archiveDirectory:(NSURL *)archiveDirectory {
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement
                      guestData:guestData supplementData:supplementData manifestURL:manifestURL
               archiveDirectory:archiveDirectory trustedDirectory:nil];
}

- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                  manifestURL:(NSURL *)manifestURL archiveDirectory:(NSURL *)archiveDirectory
             trustedDirectory:(NSURL *)trustedDirectory {
    return [self initWithDevice:device compiler:compiler guest:guest supplement:supplement guestData:guestData
                  supplementData:supplementData manifestURL:manifestURL archiveDirectory:archiveDirectory
                trustedDirectory:trustedDirectory macBinaryABI:nil prewarmManifest:YES liveImageDigest:nil liveFolder:nil seedData:nil shaderID:nil prebaked:nil];
}

- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest supplement:(id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData supplementData:(NSData *)supplementData
                  manifestURL:(NSURL *)manifestURL archiveDirectory:(NSURL *)archiveDirectory
             trustedDirectory:(NSURL *)trustedDirectory macBinaryABI:(NSString *)macBinaryABI
                 prewarmManifest:(BOOL)prewarmManifest liveImageDigest:(NSData *)liveImageDigest
                        liveFolder:(NSURL *)liveFolder
                      seedData:(NSData *)seed shaderID:(NSString *)shaderID prebaked:(G3PsoLibraries *)prebaked {
    if (!(self = [super init])) return nil;
    _prebaked=prebaked;
    _visible=trustedDirectory!=nil;
    _prewarmManifest=prewarmManifest;
    if (g3LiveHex(shaderID)) {
        _seedShaderID=[shaderID copy];
        if (seed.length<=G3MaxManifest) _seedData=[seed copy];
    }
    _device = device;
    _compiler = compiler;
    _guest = guest;
    _supplement = supplement;
    _guestNames = [NSSet setWithArray:guest.functionNames ?: @[]];
    _supplementNames = [NSSet setWithArray:supplement.functionNames ?: @[]];
    // A missing/empty identity must never make two shader libraries look alike.
    BOOL identityValid = device && compiler && guest && guestData.length &&
        ((!supplement && !supplementData) || (supplement && supplementData.length));
    NSString *machine = [NSString stringWithFormat:@"%@/%@/%llu/%@",
        device.name ?: @"", device.architecture.name ?: @"", device.registryID,
        NSProcessInfo.processInfo.operatingSystemVersionString];
    if (identityValid) {
        NSMutableArray *parts=[NSMutableArray arrayWithArray:@[g3Text(@"G3-Metal4-description-v1"),g3Text(machine),
                                                               g3Text([NSString stringWithFormat:@"aux-%u",G3_AUX_VERSION]),
                                                               guestData,supplementData ?: [NSData data]]];
        // Salt the entire Mac opt-in scope, including its descriptor index.
        // No extra scope retains iOS and ordinary Mac identities exactly.
        if (macBinaryABI) [parts addObject:g3Text(macBinaryABI)];
        _identity=g3Digest(parts);
    }
    _manifestURL = _identity && manifestURL.isFileURL && [manifestURL.pathExtension isEqual:@"tsv"] ? manifestURL : nil;
    if (_seedShaderID && _manifestURL) {
        // Keep a manual capture intact when diagnostics are enabled later.
        // An explicit 0 opts out of both. Benchmarks still opt in explicitly.
        if (getenv("G3_PSO_CAPTURE_SEED")) {
            if (g3PsoRequested("G3_PSO_CAPTURE_SEED")) _captureName=@"pso_seed_capture.tsv";
        } else if (g3PsoNormalPlay() && g3RenderFlag("G3_METAL_STATS")) {
            _captureName=@"pso_diagnostic_capture.tsv";
        }
        if (_captureName) _seedCapture=[NSMutableOrderedSet orderedSet];
    }
    if (_identity && archiveDirectory.isFileURL) {
        NSString *archiveIdentity=g3Digest(@[g3Text(@"GOW3-CUSA01740-Metal4-exact-archive-v1"),g3Text(_identity)]);
        _archive=[[G3MetalArchive alloc] initWithDevice:device root:archiveDirectory identity:archiveIdentity
                                     trustedDirectory:trustedDirectory privateMacScope:macBinaryABI!=nil];
    }
    if (_archive && [liveImageDigest isKindOfClass:NSData.class] && liveImageDigest.length==32 && liveFolder.isFileURL) {
        char driver[128]={0}; size_t bytes=sizeof(driver);
        NSData *build=g3LiveTranslatorBuild();
        if (build && !sysctlbyname("kern.osversion",driver,&bytes,NULL,0) &&
            bytes>=2 && bytes<=sizeof(driver) && !driver[bytes-1]) {
#if TARGET_OS_IOS
            const unsigned sdk=__IPHONE_OS_VERSION_MAX_ALLOWED;
#else
            const unsigned sdk=__MAC_OS_X_VERSION_MAX_ALLOWED;
#endif
            NSString *abi=[NSString stringWithFormat:@"Metal4-precise-safe-v1/%u/%u/%s",
                sdk,(unsigned)__apple_build_version__,driver];
            _liveScope=g3Digest(@[g3Text(@"G3-GNM-validated-live-v2"),g3Text(_identity),g3Text(abi),liveImageDigest,build]);
            _liveFolder=liveFolder;
            _liveBanks=[NSMapTable strongToWeakObjectsMapTable];
            _recentLibraries=[NSMutableArray array];
            _liveBuilds=[NSMutableDictionary dictionary];
            _liveNames=[NSMapTable mapTableWithKeyOptions:NSPointerFunctionsObjectPointerPersonality|NSPointerFunctionsWeakMemory
                                            valueOptions:NSPointerFunctionsStrongMemory];
            _acceptedLiveWrites=[NSMutableOrderedSet orderedSet];
            _liveArchiveHits=[NSHashTable hashTableWithOptions:NSPointerFunctionsWeakMemory|NSPointerFunctionsObjectPointerPersonality];
            _livePipelineKeys=[NSMapTable mapTableWithKeyOptions:NSPointerFunctionsWeakMemory|NSPointerFunctionsObjectPointerPersonality
                                                  valueOptions:NSPointerFunctionsStrongMemory];
            _liveInputs=[self readLiveVariants];
        }
    }
    _lock = [NSCondition new];
    _entries = [NSMutableDictionary dictionary];
    _completed=[NSMutableOrderedSet orderedSet];
    _records = [NSMutableDictionary dictionary];
    _recordOrder = [NSMutableArray array];
    _warmQueue = dispatch_queue_create("org.gow3.metal4.pipelines.warm",
        dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_USER_INITIATED, 0));
    _warmWorker=dispatch_queue_create("org.gow3.metal4.pipelines.speculation",
        dispatch_queue_attr_make_with_qos_class(DISPATCH_QUEUE_SERIAL, QOS_CLASS_UTILITY, 0));
    dispatch_queue_set_specific(_warmQueue,&g3PsoWarmQueueKey,&g3PsoWarmQueueKey,NULL);
    dispatch_queue_set_specific(_warmWorker,&g3PsoWarmQueueKey,&g3PsoWarmQueueKey,NULL);
    _warmSlots=dispatch_semaphore_create(G3PsoPendingMax);
    _warmJobs=dispatch_group_create();
    _ioQueue = dispatch_queue_create("org.gow3.metal4.pipelines.manifest", DISPATCH_QUEUE_SERIAL);
    _loaded = dispatch_group_create();
    dispatch_group_enter(_loaded);
    _startup=[NSCondition new];
    dispatch_async(_warmQueue, ^{ @autoreleasepool { [self loadAndPrewarm]; } });
    return self;
}

- (BOOL)acceptsLiveVariants { return _liveScope!=nil; }
- (NSString *)liveRecordName:(NSData *)record {
    return [@"g3_live_" stringByAppendingString:g3Digest(@[g3Text(_liveScope),record])];
}

// The symbol is itself part of the Metal compiler input. Identical
// MSL must stay byte-identical across app relinks and fresh GCN serializations.
// Only the library is shared. Each binding record still needs its own scoped
// file, program check, specialization compatibility check and resource bind.
- (NSString *)liveEntry:(G3LiveRecordView)shape {
    NSData *source=[NSData dataWithBytes:shape.source length:shape.sourceBytes];
#if TARGET_OS_OSX
    NSString *stage=shape.vertex ? @"G3-Mac-vs-v1" : @"G3-Mac-ps-v1";
#else
    NSString *stage=shape.vertex ? @"G3-iOS-vs-v1" : @"G3-iOS-ps-v1";
#endif
#if G3_PLAY_ASPECT
    if (g3ActiveQuality.singleSample && !shape.vertex &&
        [source rangeOfData:g3Text(@"texture2d_ms<") options:0 range:NSMakeRange(0,source.length)].location!=NSNotFound)
        stage=[stage stringByAppendingString:@"-1x-v1"];
#endif
    return [@"g3_live_" stringByAppendingString:g3Digest(@[g3Text(stage),source])];
}
- (NSArray<NSData *> *)readLiveVariants {
    NSMutableArray *result=[NSMutableArray array];
    NSMutableDictionary *sources=[NSMutableDictionary dictionary];
    int fd=g3VariantFolder(_liveFolder,NO);
    size_t total=0;
    for (NSString *file in g3VariantNames(fd)) {
        if (![file hasPrefix:_liveScope] || result.count>=G3LiveDiskRecords) continue;
        NSData *record=g3VariantRead(fd,file);
        G3LiveRecordView shape;
        if (record.length>G3LiveRecordMemoryLimit-total ||
            !g3ParseLiveRecord(record.bytes,record.length,&shape)) continue;
        NSString *name=[self liveRecordName:record];
        if (![[name substringFromIndex:8] isEqual:[file substringWithRange:NSMakeRange(65,64)]]) continue;
        sources[[self liveEntry:shape]]=record;
        [result addObject:record]; total+=record.length;
    }
    if (fd>=0) close(fd);
    _liveWarmSources=[sources copy];
    return result;
}
- (NSArray<NSData *> *)acceptedLiveVariantRecords { return _liveInputs ?: @[]; }

- (id<MTLLibrary>)liveVariantLibraryForRecord:(NSData *)record entryName:(NSString **)entryName {
    G3LiveRecordView shape;
    if (!_liveScope || record.length>G3LiveDiskFile || !g3ParseLiveRecord(record.bytes,record.length,&shape)) return nil;
    NSString *name=[self liveEntry:shape];
    dispatch_group_t future=nil;
    BOOL build=NO;
    id<MTLLibrary> lib=nil;
    @synchronized(_liveBanks) {
        lib=[_liveBanks objectForKey:name];
        if (!lib) {
            future=_liveBuilds[name];
            if (!future) {
                future=dispatch_group_create();
                dispatch_group_enter(future);
                _liveBuilds[name]=future;
                build=YES;
            }
        }
    }
    if (!lib && future) {
        if (!build) {
            // The same exact immutable live library has one publisher.
            // Unrelated draws never wait for this compiler under a bank lock.
            dispatch_group_wait(future,DISPATCH_TIME_FOREVER);
            @synchronized(_liveBanks) { lib=[_liveBanks objectForKey:name]; }
        } else {
            BOOL demand=!dispatch_get_specific(&g3PsoWarmQueueKey);
            if (demand) [self beginUnkeyedDemand];
            NSString *source=[[NSString alloc] initWithBytes:shape.source length:shape.sourceBytes encoding:NSUTF8StringEncoding];
#if G3_PLAY_ASPECT
            if (g3ActiveQuality.singleSample && !shape.vertex) source=g3SingleSampleMSL(source);
#endif
            NSRegularExpression *entry=[NSRegularExpression regularExpressionWithPattern:@"\\bg3_live\\b" options:0 error:nil];
            if (source && [entry numberOfMatchesInString:source options:0 range:NSMakeRange(0,source.length)]==1) {
                MTL4LibraryDescriptor *d=[MTL4LibraryDescriptor new];
                d.source=[entry stringByReplacingMatchesInString:source options:0 range:NSMakeRange(0,source.length) withTemplate:name];
                MTLCompileOptions *o=[MTLCompileOptions new];
                o.languageVersion=MTLLanguageVersion4_0;
                o.mathMode=MTLMathModeSafe;
                o.mathFloatingPointFunctions=MTLMathFloatingPointFunctionsPrecise;
                d.options=o;
                lib=[_compiler newLibraryWithDescriptor:d error:nil];
                id<MTLFunction> fn=[lib newFunctionWithName:name];
                if (!fn || fn.functionType!=(shape.vertex ? MTLFunctionTypeVertex : MTLFunctionTypeFragment)) lib=nil;
            }
            @synchronized(_liveBanks) {
                if (lib) {
                    // Only the publishing worker created a library. A join,
                    // token alias or in-memory hit must not count again.
                    atomic_fetch_add_explicit(demand ? &_liveDemandBuilt : &_liveWarmBuilt,1,memory_order_relaxed);
                    if (_liveWarmSources[name]) atomic_fetch_add_explicit(&_liveKnownBuilt,1,memory_order_relaxed);
                    [_liveBanks setObject:lib forKey:name];
                    if (_recentLibraries.count>=G3LiveDiskRecords) [_recentLibraries removeObjectAtIndex:0];
                    [_recentLibraries addObject:lib];
                    [_liveNames setObject:name forKey:lib];
                }
                [_liveBuilds removeObjectForKey:name];
                dispatch_group_leave(future);
            }
            if (demand) [self endUnkeyedDemand];
            if (lib && getenv("G3_LIVE_PSO_TRACE")) {
#if TARGET_OS_IOS
                g3_mobile_log("live-library from-source entry=%s",name.UTF8String);
#else
                fprintf(stderr,"live-library from-source entry=%s\n",name.UTF8String);
#endif
            }
        }
    }
    if (lib && entryName) *entryName=name;
    return lib;
}
- (void)rememberAcceptedLiveVariant:(NSData *)record {
    G3LiveRecordView shape;
    if (!_liveScope || !g3ParseLiveRecord(record.bytes,record.length,&shape)) return;
    NSString *name=[self liveRecordName:record];
    NSString *entry=[self liveEntry:shape];
    @synchronized(_liveBanks) {
        if (![_liveBanks objectForKey:entry] || [_acceptedLiveWrites containsObject:name]) return;
        if (_acceptedLiveWrites.count>=G3LiveDiskRecords) [_acceptedLiveWrites removeObjectAtIndex:0];
        [_acceptedLiveWrites addObject:name];
    }
    NSString *file=[NSString stringWithFormat:@"%@-%@.g3v",_liveScope,[name substringFromIndex:8]];
    dispatch_async(_ioQueue,^{ @autoreleasepool {
        g3VariantWrite(self->_liveFolder,file,record);
    }});
}
- (BOOL)liveArchiveProducedPipeline:(id<MTLRenderPipelineState>)pipeline {
    @synchronized(_liveArchiveHits) { return [_liveArchiveHits containsObject:pipeline]; }
}
- (NSString *)exactLivePipelineKey:(id<MTLRenderPipelineState>)pipeline {
    @synchronized(_liveArchiveHits) { return [_livePipelineKeys objectForKey:pipeline]; }
}

// Function descriptors with constants or linked functions deliberately take
// the direct path: Metal does not expose enough public data to serialize them.
- (BOOL)registerPrebakedLibrary:(id<MTLLibrary>)library bytes:(const void *)bytes length:(size_t)length {
    if (!_prebaked || !bytes || !length || length>UINT32_MAX) return NO;
    uint8_t hash[32];
    return [_prebaked bind:library key:g3LibraryHash(CC_SHA256(bytes,(CC_LONG)length,hash))];
}

- (NSArray *)functionInfo:(MTL4FunctionDescriptor *)descriptor {
    if (![descriptor isKindOfClass:MTL4LibraryFunctionDescriptor.class]) return nil;
    MTL4LibraryFunctionDescriptor *f = (id)descriptor;
    if (!f.library || !g3String(f.name, 128, YES)) return nil;
    if ([f.name isEqual:@"g3_live"]) {
        NSString *key=[_prebaked nameForLibrary:f.library];
        if (key) return @[@3,key];
    }
    if (f.library == _guest && [_guestNames containsObject:f.name]) return @[@0, f.name];
    if (f.library == _supplement && [_supplementNames containsObject:f.name]) return @[@1, f.name];
    @synchronized(_liveBanks) {
        NSString *name=[_liveNames objectForKey:f.library];
        return name && [name isEqual:f.name] ? @[@2,name] : nil;
    }
}

// A compact, deterministic description of all exposed render pipeline state in
// this renderer. Keep version in identity in sync with changes to this format.
- (NSArray *)encode:(MTL4RenderPipelineDescriptor *)d {
    if (!_identity || ![d isMemberOfClass:MTL4RenderPipelineDescriptor.class] || d.label ||
        !g3NoLinks(d.vertexStaticLinkingDescriptor) || !g3NoLinks(d.fragmentStaticLinkingDescriptor) ||
        d.supportVertexBinaryLinking || d.supportFragmentBinaryLinking) return nil;
    NSArray *v = [self functionInfo:d.vertexFunctionDescriptor];
    NSArray *f = [self functionInfo:d.fragmentFunctionDescriptor];
    if (!v || !f) return nil;
    MTL4PipelineOptions *o = d.options;
    NSArray *misc = @[@(d.rasterSampleCount), @(d.alphaToCoverageState), @(d.alphaToOneState),
        @((NSUInteger)d.rasterizationEnabled), @(d.maxVertexAmplificationCount), @(d.inputPrimitiveTopology),
        @(d.colorAttachmentMappingState), @(d.supportIndirectCommandBuffers), @((NSUInteger)(o != nil)),
        @(o.shaderReflection), @(o.shaderValidation), @((NSUInteger)(d.vertexDescriptor != nil))];
    NSMutableArray *colors = [NSMutableArray arrayWithCapacity:G3ColorSlots];
    for (NSUInteger i = 0; i < G3ColorSlots; i++) {
        MTL4RenderPipelineColorAttachmentDescriptor *a = d.colorAttachments[i];
        [colors addObject:@[@(a.pixelFormat), @(a.blendingState), @(a.sourceRGBBlendFactor),
            @(a.destinationRGBBlendFactor), @(a.rgbBlendOperation), @(a.sourceAlphaBlendFactor),
            @(a.destinationAlphaBlendFactor), @(a.alphaBlendOperation), @(a.writeMask)]];
    }
    NSMutableArray *attributes = [NSMutableArray array], *layouts = [NSMutableArray array];
    if (d.vertexDescriptor) {
        for (NSUInteger i = 0; i < G3VertexSlots; i++) {
            MTLVertexAttributeDescriptor *a = d.vertexDescriptor.attributes[i];
            MTLVertexBufferLayoutDescriptor *l = d.vertexDescriptor.layouts[i];
            [attributes addObject:@[@(a.format), @(a.offset), @(a.bufferIndex)]];
            [layouts addObject:@[@(l.stride), @(l.stepFunction), @(l.stepRate)]];
        }
    }
    NSArray *result = @[v, f, misc, colors, attributes, layouts];
    // The same strict checks apply to caller-provided and persisted values.
    return [self validDescription:result] ? result : nil;
}

- (BOOL)validFunction:(id)value stage:(unsigned)stage {
    if (!g3Array(value, 2) || !g3Number(value[0], 3) || !g3String(value[1], 128, YES)) return NO;
    NSUInteger bank=[value[0] unsignedIntegerValue];
    if (bank==3) return [_prebaked contains:value[1] stage:stage];
    if (bank==0) return [_guestNames containsObject:value[1]];
    if (bank==1) return [_supplementNames containsObject:value[1]];
    @synchronized(_liveBanks) { return _liveWarmSources[value[1]] || [_liveBanks objectForKey:value[1]]; }
}

- (BOOL)validDescription:(id)value {
    if (!g3Array(value, 6) || ![self validFunction:value[0] stage:1] || ![self validFunction:value[1] stage:0]) return NO;
    NSArray *m = value[2], *colors = value[3], *attributes = value[4], *layouts = value[5];
    if (!g3Array(m, 12) || !g3Array(colors, G3ColorSlots)) return NO;
    const uint64_t limits[] = {16, 1, 1, 1, 16, 3, 1, 1, 1, 3, 2, 1};
    for (NSUInteger i = 0; i < 12; i++) if (!g3Number(m[i], limits[i])) return NO;
    NSUInteger samples = [m[0] unsignedIntegerValue];
    if (!(samples == 1 || samples == 2 || samples == 4 || samples == 8 || samples == 16)) return NO;
    if (![m[8] boolValue] && ([m[9] unsignedIntegerValue] || [m[10] unsignedIntegerValue])) return NO;
    for (id color in colors) {
        if (!g3Array(color, 9)) return NO;
        const uint64_t max[] = {1024, 2, 19, 19, 5, 19, 19, 5, 15};
        for (NSUInteger i = 0; i < 9; i++) if (!g3Number(color[i], max[i])) return NO;
        if (!g3ColorFormat([color[0] unsignedIntegerValue])) return NO;
    }
    NSUInteger n = [m[11] boolValue] ? G3VertexSlots : 0;
    if (!g3Array(attributes, n) || !g3Array(layouts, n)) return NO;
    for (NSUInteger i = 0; i < n; i++) {
        id a = attributes[i], l = layouts[i];
        if (!g3Array(a, 3) || !g3Array(l, 3) || !g3Number(a[0], 55) ||
            !g3VertexFormat([a[0] unsignedIntegerValue]) || !g3Number(a[1], 2048) ||
            !g3Number(a[2], G3VertexSlots - 1) || !g3Number(l[0], 2048) ||
            !g3Number(l[1], 4) || !g3Number(l[2], 65535)) return NO;
    }
    return YES;
}

- (MTL4LibraryFunctionDescriptor *)makeFunction:(NSArray *)info {
    MTL4LibraryFunctionDescriptor *f = [MTL4LibraryFunctionDescriptor new];
    NSUInteger bank=[info[0] unsignedIntegerValue];
    if (bank==3) {
        f.library=[_prebaked library:info[1] device:_device];
        f.name=@"g3_live";
        return f;
    }
    if (bank<2) f.library=bank==0 ? _guest : _supplement;
    else {
        @synchronized(_liveBanks) { f.library=[_liveBanks objectForKey:info[1]]; }
        if (!f.library) f.library=[self liveVariantLibraryForRecord:_liveWarmSources[info[1]] entryName:NULL];
    }
    f.name = info[1];
    return f;
}

- (MTL4RenderPipelineDescriptor *)decode:(NSArray *)value {
    if (![self validDescription:value]) return nil;
    NSArray *m = value[2], *colors = value[3], *attributes = value[4], *layouts = value[5];
    MTL4RenderPipelineDescriptor *d = [MTL4RenderPipelineDescriptor new];
    d.vertexFunctionDescriptor = [self makeFunction:value[0]];
    d.fragmentFunctionDescriptor = [self makeFunction:value[1]];
    // The user manifest may have been edited, including swapping two
    // valid exports. Never send a wrong-stage function to the compiler.
    MTL4LibraryFunctionDescriptor *v=(id)d.vertexFunctionDescriptor,*f=(id)d.fragmentFunctionDescriptor;
    if ([v.library newFunctionWithName:v.name].functionType!=MTLFunctionTypeVertex ||
        [f.library newFunctionWithName:f.name].functionType!=MTLFunctionTypeFragment) return nil;
    d.rasterSampleCount = [m[0] unsignedIntegerValue];
    d.alphaToCoverageState = [m[1] unsignedIntegerValue];
    d.alphaToOneState = [m[2] unsignedIntegerValue];
    d.rasterizationEnabled = [m[3] boolValue];
    d.maxVertexAmplificationCount = [m[4] unsignedIntegerValue];
    d.inputPrimitiveTopology = [m[5] unsignedIntegerValue];
    d.colorAttachmentMappingState = [m[6] unsignedIntegerValue];
    d.supportIndirectCommandBuffers = [m[7] unsignedIntegerValue];
    if ([m[8] boolValue]) {
        MTL4PipelineOptions *o = [MTL4PipelineOptions new];
        o.shaderReflection = [m[9] unsignedIntegerValue];
        o.shaderValidation = [m[10] unsignedIntegerValue];
        d.options = o;
    }
    for (NSUInteger i = 0; i < G3ColorSlots; i++) {
        NSArray *c = colors[i]; MTL4RenderPipelineColorAttachmentDescriptor *a = d.colorAttachments[i];
        a.pixelFormat = [c[0] unsignedIntegerValue]; a.blendingState = [c[1] unsignedIntegerValue];
        a.sourceRGBBlendFactor = [c[2] unsignedIntegerValue]; a.destinationRGBBlendFactor = [c[3] unsignedIntegerValue];
        a.rgbBlendOperation = [c[4] unsignedIntegerValue]; a.sourceAlphaBlendFactor = [c[5] unsignedIntegerValue];
        a.destinationAlphaBlendFactor = [c[6] unsignedIntegerValue]; a.alphaBlendOperation = [c[7] unsignedIntegerValue];
        a.writeMask = [c[8] unsignedIntegerValue];
    }
    if ([m[11] boolValue]) {
        MTLVertexDescriptor *v = [MTLVertexDescriptor new];
        for (NSUInteger i = 0; i < G3VertexSlots; i++) {
            NSArray *a = attributes[i], *l = layouts[i];
            v.attributes[i].format = [a[0] unsignedIntegerValue]; v.attributes[i].offset = [a[1] unsignedIntegerValue];
            v.attributes[i].bufferIndex = [a[2] unsignedIntegerValue]; v.layouts[i].stride = [l[0] unsignedIntegerValue];
            v.layouts[i].stepFunction = [l[1] unsignedIntegerValue]; v.layouts[i].stepRate = [l[2] unsignedIntegerValue];
        }
        d.vertexDescriptor = v;
    }
    return [[self encode:d] isEqual:value] ? d : nil;
}

// Static kernels have default options. Embedded kernels always require
// binding and buffer reflection. Reject every other option combination.
- (NSArray *)encodeCompute:(MTL4ComputePipelineDescriptor *)d {
    if (!_identity || ![d isMemberOfClass:MTL4ComputePipelineDescriptor.class] || d.label ||
        d.supportBinaryLinking || !g3NoLinks(d.staticLinkingDescriptor)) return nil;
    MTL4ComputePipelineDescriptor *plain=[MTL4ComputePipelineDescriptor new];
    MTLSize a=d.requiredThreadsPerThreadgroup,b=plain.requiredThreadsPerThreadgroup;
    if (d.threadGroupSizeIsMultipleOfThreadExecutionWidth!=plain.threadGroupSizeIsMultipleOfThreadExecutionWidth ||
        d.maxTotalThreadsPerThreadgroup!=plain.maxTotalThreadsPerThreadgroup ||
        a.width!=b.width || a.height!=b.height || a.depth!=b.depth ||
        d.supportIndirectCommandBuffers!=plain.supportIndirectCommandBuffers) return nil;
    // Test for the ObjC accessors directly. Clang's generic @available
    // runtime helper imports dlsym on iOS; the static play package rejects it.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunguarded-availability-new"
    if (([d respondsToSelector:@selector(forwardProgressUsage)] &&
         d.forwardProgressUsage!=plain.forwardProgressUsage) ||
        ([d respondsToSelector:@selector(contentionRelief)] &&
         d.contentionRelief!=plain.contentionRelief) ||
        ([d respondsToSelector:@selector(optimizeForPersistentKernel)] &&
         d.optimizeForPersistentKernel!=plain.optimizeForPersistentKernel)) return nil;
#pragma clang diagnostic pop
    NSArray *f=[self functionInfo:d.computeFunctionDescriptor];
    if (!f) return nil;
    if ([f[0] unsignedIntegerValue]==3) {
        if (![_prebaked contains:f[1] stage:2] ||
            d.options.shaderReflection!=(MTL4ShaderReflectionBindingInfo|MTL4ShaderReflectionBufferTypeInfo) ||
            d.options.shaderValidation!=[MTL4PipelineOptions new].shaderValidation) return nil;
    } else if (d.options || [f[0] unsignedIntegerValue]>=2) return nil;
    return @[@"C",f];
}

- (BOOL)validComputeDescription:(NSArray *)value {
    return g3Array(value,2) && [value[0] isEqual:@"C"] && [self validFunction:value[1] stage:2] &&
           [value[1][0] unsignedIntegerValue]!=2;
}

- (MTL4ComputePipelineDescriptor *)decodeCompute:(NSArray *)value {
    if (![self validComputeDescription:value]) return nil;
    MTL4ComputePipelineDescriptor *d=[MTL4ComputePipelineDescriptor new];
    if ([value[1][0] unsignedIntegerValue]==3) {
        MTL4PipelineOptions *options=[MTL4PipelineOptions new];
        options.shaderReflection=MTL4ShaderReflectionBindingInfo|MTL4ShaderReflectionBufferTypeInfo;
        d.options=options;
    }
    d.computeFunctionDescriptor=[self makeFunction:value[1]];
    return [[self encodeCompute:d] isEqual:value] ? d : nil;
}

// validDescription: bounds each vector to 12 nonnegative integers <= 65535.
// Emit the same compact JSON as Foundation without asking it to traverse up
// to 270 boxed numbers for every lookup, including resident pipeline hits.
static char *g3PsoNumbers(char *out, NSArray<NSNumber *> *vector, NSUInteger width) {
    if (vector.count!=width) return NULL;
    *out++='[';
    for (NSNumber *field in vector) {
        NSUInteger value=field.unsignedIntegerValue;
        if (value>UINT16_MAX) return NULL;
        if (value<10) {
            *out++=(char)('0'+value);
        } else {
            char digits[5], *end=digits+sizeof(digits), *p=end;
            do {
                *--p=(char)('0'+value%10);
                value/=10;
            } while (value);
            while (p!=end) *out++=*p++;
        }
        *out++=',';
    }
    out[-1]=']';
    return out;
}

static NSData *g3RenderKeyData(NSArray *description) {
    // Preserve Foundation's escaping of function IDs in the archive key.
    NSData *functions=[NSJSONSerialization dataWithJSONObject:@[description[0],description[1]] options:0 error:nil];
    if (!functions.length) return nil;
    // Allow five digits and a delimiter per number, two bytes per vector
    // (including its comma), three per enclosing table and the final ']'.
    enum { misc=12, color=9, vertex=3, tables=3,
           fields=misc+G3ColorSlots*color+2*G3VertexSlots*vertex,
           vectors=1+G3ColorSlots+2*G3VertexSlots };
    const NSUInteger widths[]={color,vertex,vertex};
    const NSUInteger limits[]={G3ColorSlots,G3VertexSlots,G3VertexSlots};
    char bytes[6*fields+2*vectors+3*tables+1];
    bytes[0]=',';
    char *p=g3PsoNumbers(bytes+1,description[2],misc);
    if (!p) return nil;
    for (NSUInteger i=0;i<tables;i++) {
        NSArray *table=description[i+3];
        if (table.count>limits[i]) return nil;
        *p++=',';
        *p++='[';
        for (NSArray *row in table) {
            p=g3PsoNumbers(p,row,widths[i]);
            if (!p) return nil;
            *p++=',';
        }
        if (p[-1]==',') --p;
        *p++=']';
    }
    *p++=']';
    NSMutableData *key=[NSMutableData dataWithCapacity:functions.length+(p-bytes)];
    [key appendBytes:functions.bytes length:functions.length-1];
    [key appendBytes:bytes length:p-bytes];
    return key;
}

- (NSData *)descriptorKey:(NSString *)key description:(NSArray *)description {
    if (!g3String(key, 256, NO) || !description) return nil;
    // Caller labels (including post draw counts) never change Metal state.
    if (description.count==6) return g3RenderKeyData(description);
    return [NSJSONSerialization dataWithJSONObject:description options:0 error:nil];
}

- (NSString *)cacheKey:(NSString *)key description:(NSArray *)description {
    NSData *data=[self descriptorKey:key description:description];
    return data ? g3Digest(@[data]) : nil;
}

// The exact descriptor is already JSON. Keep a compact TSV line in history
// and capture instead of holding all 62 vertex arrays per draw indefinitely.
static NSData *g3RecordLine(NSArray *row,NSData *descriptor) {
    NSData *label=[NSJSONSerialization dataWithJSONObject:@[row[0]] options:0 error:nil];
    if (label.length<2 || !descriptor.length) return nil;
    BOOL compute=row.count==3;
    NSMutableData *line=[NSMutableData dataWithBytes:compute ? "C\t" : "R\t" length:2];
    [line appendBytes:label.bytes length:label.length-1];
    [line appendBytes:"," length:1];
    [line appendData:descriptor];
    if (compute) [line appendBytes:",\"C\"" length:4];
    [line appendBytes:"]\n" length:2];
    return line;
}

- (void)remember:(NSArray *)record key:(NSString *)cacheKey descriptor:(NSData *)descriptor {
    // Caller holds _lock. Only a successful demand reaches this method.
    if (!_manifestURL) return;
    NSData *line=g3RecordLine(record,descriptor);
    if (!line) return;
    if (_records[cacheKey]) [_recordOrder removeObject:cacheKey];
    _records[cacheKey]=line;
    [_recordOrder addObject:cacheKey];
    if (_recordOrder.count>G3MaxRecords) {
        [_records removeObjectForKey:_recordOrder.firstObject];
        [_recordOrder removeObjectAtIndex:0];
    }
    BOOL compute=record.count==3;
    NSArray *d=record[1];
    if (_seedCapture && _seedCapture.count<G3MaxRecords &&
        [d[1][0] unsignedIntegerValue]!=2 && (compute || [d[0][0] unsignedIntegerValue]!=2))
        [_seedCapture addObject:line];
    if (_writeScheduled) return;
    _writeScheduled=YES;
    // Coalesce bursts once the device has accumulated a large history.
    // Explicit background/exit flushes bypass the delay.
    dispatch_time_t when=_batchWrites ? dispatch_time(DISPATCH_TIME_NOW,NSEC_PER_SEC) : DISPATCH_TIME_NOW;
    dispatch_after(when,_ioQueue, ^{ [self writeManifest]; });
}

- (int)openManifestFolder:(BOOL)create {
    if (!_manifestURL) return -1;
    NSURL *folder=_manifestURL.URLByDeletingLastPathComponent;
    if (_visible) {
        if (create) {
            // The platform cache parent is known. The shader-cache leaf is
            // opened with no-follow by the same guard used for the archive.
            if (![NSFileManager.defaultManager createDirectoryAtURL:folder.URLByDeletingLastPathComponent
                 withIntermediateDirectories:YES attributes:nil error:nil]) return -1;
        }
        return g3OpenShaderCacheFolder(folder,NO,create);
    }
    // Explicit fixture/custom location; still reject final symlinks.
    if (create && ![NSFileManager.defaultManager createDirectoryAtURL:folder
                    withIntermediateDirectories:YES attributes:nil error:nil]) return -1;
    return open(folder.fileSystemRepresentation,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
}

- (NSData *)historyDataAt:(int)folder {
    if (folder<0) return nil;
    int fd=openat(folder,_manifestURL.lastPathComponent.fileSystemRepresentation,
                  O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return nil;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 ||
        st.st_size<=0 || st.st_size>G3MaxManifest) { close(fd); return nil; }
    NSMutableData *data=[NSMutableData dataWithLength:(NSUInteger)st.st_size];
    size_t done=0;
    while (done<data.length) {
        ssize_t n=read(fd,(uint8_t *)data.mutableBytes+done,data.length-done);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) { close(fd); return nil; }
        done+=(size_t)n;
    }
    close(fd);
    return data;
}

// Keep offsets only. Never split a 64 MiB string into thousands of live objects.
static NSArray<NSValue *> *g3RowRanges(NSData *data,NSString *header) {
    NSData *h=g3Text(header);
    if (!data || data.length<h.length || memcmp(data.bytes,h.bytes,h.length)) return @[];
    const uint8_t *base=data.bytes, *end=base+data.length;
    NSMutableArray *ranges=[NSMutableArray array];
    for (const uint8_t *p=base+h.length;p<end;) {
        const uint8_t *nl=memchr(p,'\n',end-p);
        if (!nl) nl=end;
        if (nl-p>2 && (p[0]=='R' || p[0]=='C') && p[1]=='\t') {
            if (ranges.count==G3MaxRecords) return @[];
            [ranges addObject:[NSValue valueWithRange:NSMakeRange(p-base,nl-p)]];
        }
        p=nl<end ? nl+1 : end;
    }
    return ranges;
}

static NSArray *g3ReadRow(NSData *data,NSRange range) {
    BOOL compute=((const uint8_t *)data.bytes)[range.location]=='C';
    NSData *json=[data subdataWithRange:NSMakeRange(range.location+2,range.length-2)];
    id row=[NSJSONSerialization JSONObjectWithData:json options:0 error:nil];
    return g3Array(row,compute ? 3 : 2) && g3Array(row[1],compute ? 2 : 6) &&
           (!compute || [row[2] isEqual:@"C"]) ? row : nil;
}

- (NSString *)historyHeader {
    return [NSString stringWithFormat:@"# GOW3-PSO-1\t%@\n",_identity];
}

- (void)writeManifest {
    dispatch_group_wait(_loaded, DISPATCH_TIME_FOREVER);
    [_lock lock];
    if (!_writeScheduled) { [_lock unlock]; return; }
    NSArray *keys=[_recordOrder copy];
    NSArray *recent=[_records objectsForKeys:keys notFoundMarker:NSData.data];
    NSArray *capture=_seedCapture.array;
    _writeScheduled=NO;
    [_lock unlock];
    int folder=[self openManifestFolder:YES];
    if (folder<0) return;
    // Writers cooperate on the existing lease. Re-read foreign changes even
    // when prewarm is off, but do not reparse our whole history per new PSO.
    int lease=openat(folder,".pso-manifest-lease",O_RDWR|O_CREAT|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK,0600);
    struct stat st;
    if (lease<0 || fstat(lease,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 || flock(lease,LOCK_EX|LOCK_NB)) {
        if (lease>=0) close(lease);
        close(folder);
        return;
    }
    NSData *prior=[self historyDataAt:folder];
    NSString *header=[self historyHeader];
    if (![_lastWritten isEqual:prior]) {
        _history=[NSMutableDictionary dictionary];
        _historyOrder=[NSMutableOrderedSet orderedSet];
        for (NSValue *range in g3RowRanges(prior,header)) @autoreleasepool {
            NSArray *row=g3ReadRow(prior,range.rangeValue);
            if (!row || !g3String(row[0],256,NO)) continue;
            // History rows here have only passed the outer TSV shape check.
            NSData *desc=[NSJSONSerialization dataWithJSONObject:row[1] options:0 error:nil];
            if (!desc) continue;
            NSString *key=g3Digest(@[desc]);
            [_historyOrder removeObject:key];
            [_historyOrder addObject:key];
            _history[key]=g3RecordLine(row,desc);
        }
        _lastWritten=nil;
    }
    // Session rows already have last-use order and overwrite prior entries.
    for (NSString *key in keys) {
        if (!_history[key]) continue;
        [_history removeObjectForKey:key];
        [_historyOrder removeObject:key];
    }
    NSMutableData *data=[g3Text(header) mutableCopy];
    NSUInteger total=_historyOrder.count+keys.count;
    for (NSUInteger i=total>G3MaxRecords ? total-G3MaxRecords : 0;i<_historyOrder.count;i++)
        [data appendData:_history[_historyOrder[i]]];
    for (NSData *line in recent) [data appendData:line];
    if (data.length<=G3MaxManifest && g3WriteCacheData(folder,_manifestURL.lastPathComponent,data))
        _lastWritten=data;
    if (data.length>=(1u<<20)) {
        [_lock lock];
        _batchWrites=YES;
        [_lock unlock];
    }
    if (capture.count) {
        NSMutableData *out=[g3Text([NSString stringWithFormat:@"# GOW3-PSO-CAPTURE-1\t%@\n",_seedShaderID]) mutableCopy];
        for (NSData *line in capture) [out appendData:line];
        if (out.length<=G3MaxManifest) g3WriteCacheData(folder,_captureName,out);
    }
    close(lease);
    close(folder);
}

// Bundled seeds can address static exports and the paired immutable
// prebake index. Process-local translations (bank 2) are never portable.
// Resolve the actual Metal export and stage before using the shared decoder.
- (BOOL)validBundledRecipe:(NSArray *)value compute:(BOOL)compute {
    if (!(compute ? g3Array(value,2) && [value[0] isEqual:@"C"] : g3Array(value,6))) return NO;
    NSArray *functions=compute ? @[value[1]] : @[value[0],value[1]];
    for (NSUInteger i=0;i<functions.count;i++) {
        NSArray *fn=functions[i];
        if (!g3Array(fn,2) || !g3Number(fn[0],3) || !g3String(fn[1],128,YES)) return NO;
        if ([fn[0] unsignedIntegerValue]==2) return NO;
        if ([fn[0] unsignedIntegerValue]==3) {
            if (![_prebaked contains:fn[1] stage:compute ? 2 : i==0 ? 1 : 0]) return NO;
            continue;
        }
        id<MTLLibrary> lib=[fn[0] unsignedIntegerValue]==0 ? _guest : _supplement;
        id<MTLFunction> f=[lib newFunctionWithName:fn[1]];
        MTLFunctionType stage=compute ? MTLFunctionTypeKernel : i==0 ? MTLFunctionTypeVertex : MTLFunctionTypeFragment;
        if (!f || f.functionType!=stage) return NO;
    }
    return YES;
}

#if TARGET_OS_IOS
#define g3StartupLog g3_mobile_log
#else
#define g3StartupLog(fmt,...) fprintf(stderr,fmt "\n",##__VA_ARGS__)
#endif

- (void)observeStartupWarmup:(void (^)(NSUInteger, NSUInteger, NSUInteger))progress {
    [self observeStartupWarmup:progress archiveProgress:nil];
}
- (void)observeStartupWarmup:(void (^)(NSUInteger, NSUInteger, NSUInteger))progress
             archiveProgress:(void (^)(NSUInteger, NSUInteger, NSUInteger))archiveProgress {
#if TARGET_OS_IOS
    NSAssert(!NSThread.isMainThread, @"PSO startup observation must stay off main");
#endif
    if (!_prewarmManifest || !_manifestURL || !progress) return;
    if (!_archive || !archiveProgress) archiveProgress=progress;
    NSUInteger reported=NSUIntegerMax,reportedFailed=NSUIntegerMax;
    BOOL reportedPlan=NO;
    NSDate *nextUpdate=nil;
    for (;;) {
        [_startup lock];
        for (;;) {
            BOOL changed=reportedPlan!=_startupPlanned || reported!=_startupDone || reportedFailed!=_startupFailed;
            if (_startupCancelled || _startupFinished || (changed && (!nextUpdate || nextUpdate.timeIntervalSinceNow<=0))) break;
            // Like nxnative's preparation loop, publish at most every 50 ms.
            // Compiler workers still record every result. Always deliver the
            // changed final state immediately after archive publication.
            if (changed) [_startup waitUntilDate:nextUpdate];
            else [_startup wait];
        }
        BOOL planned=_startupPlanned,cancelled=_startupCancelled,finished=_startupFinished;
        NSUInteger done=_startupDone,total=_startupTotal,failed=_startupFailed;
        [_startup unlock];
        if (cancelled) return;
        if (reportedPlan!=planned || reported!=done || reportedFailed!=failed) {
            if (!planned) progress(0,0,0);
            else if (total) archiveProgress(done,total,failed);
        }
        if (finished) return;
        reported=done;
        reportedFailed=failed;
        reportedPlan=planned;
        nextUpdate=[NSDate dateWithTimeIntervalSinceNow:.05];
    }
}

- (void)advanceStartupDone:(NSUInteger)done failed:(NSUInteger)failed {
    [_startup lock];
    if (!_startupCancelled) {
        _startupDone+=done;
        _startupFailed+=failed;
        // Archive compilation may finish before serialization and indexing.
        // Keep the startup observer waiting for that durable publication.
        if (!_archive && _startupDone==_startupTotal) _startupFinished=YES;
        [_startup broadcast];
    }
    [_startup unlock];
}

- (void)finishStartupRecipeReady:(BOOL)ready error:(NSError *)error {
    // A failed descriptor reconstruction or a compiler returning nil without
    // NSError is still a failure. A canceled plan isn't reported complete.
    [self advanceStartupDone:1 failed:!ready];
    if (!ready) g3StartupLog("pso-startup optional compile failed code=%ld",(long)error.code);
}

static BOOL validComputeKernel(MTL4ComputePipelineDescriptor *pipe,NSError **error);

- (BOOL)admitStartup {
    [_lock lock];
    BOOL admit=!_cancelWarm;
    [_lock unlock];
    return admit;
}

- (void)prepareArchive:(NSArray<NSArray *> *)pending {
    BOOL recover=[_archive hasUnindexedFiles];
    NSUInteger recovered=0,verified=0,failed=0;
    BOOL (^admit)(void)=^BOOL { return [self admitStartup]; };
    for (NSUInteger start=0;start<pending.count;start+=G3ArchiveBatchEntries) @autoreleasepool {
        NSUInteger end=MIN(start+G3ArchiveBatchEntries,pending.count);
        NSMutableDictionary *batch=[NSMutableDictionary dictionary];
        for (NSUInteger i=start;i<end;i++) @autoreleasepool {
            if (!admit()) return;
            NSArray *task=pending[i];
            NSString *key=task[0];
            NSArray *row=g3ReadRow(task[1],[task[2] rangeValue]);
            BOOL compute=row.count==3;
            id descriptor=compute ? (id)[self decodeCompute:row[1]] : (id)[self decode:row[1]];
            if (!descriptor || (compute && !validComputeKernel(descriptor,NULL))) {
                ++failed;
                [self advanceStartupDone:1 failed:1];
                continue;
            }
            // If the private routing index was lost, ask only verified
            // unindexed archives before spending any compiler time.
            if (recover && (compute ? [_archive compute:descriptor key:key admit:admit]!=nil :
                                      [_archive render:descriptor key:key admit:admit]!=nil)) {
                ++recovered;
                [self advanceStartupDone:1 failed:0];
                continue;
            }
            batch[key]=descriptor;
        }
        NSUInteger built=0;
        BOOL published=[_archive prepareBatch:batch admit:admit progress:^(BOOL ready) {
            [self advanceStartupDone:1 failed:!ready];
        } built:&built];
        atomic_fetch_add(&_prepBuilt,(unsigned)built);
        if (!admit()) return;
        if (published) {
            verified+=built;
            failed+=batch.count-built;
        } else {
            // No usable serializer, space or durable index. Do not compile
            // the rest of the list into a destination that cannot accept it.
            failed=pending.count-verified-recovered;
            g3StartupLog("pso-archive-prep publication-failed at=%lu",(unsigned long)start);
        }
        if (end==pending.count || !published) break;
    }
    if (recovered && ![_archive saveRecoveredIndex]) g3StartupLog("pso-archive-prep index-recovery-failed");
    g3StartupLog("pso-archive-prep missing=%lu recovered=%lu compiled=%u verified=%lu failed=%lu",
        (unsigned long)pending.count,(unsigned long)recovered,atomic_load(&_prepBuilt),
        (unsigned long)verified,(unsigned long)failed);
    [_startup lock];
    _startupDone=_startupTotal;
    _startupFailed=failed;
    _startupFinished=YES;
    [_startup broadcast];
    [_startup unlock];
}

- (void)loadAndPrewarm {
    if (!_prewarmManifest || !_manifestURL) {
        dispatch_group_leave(_loaded);
        return;
    }
    int folder=[self openManifestFolder:NO];
    NSData *history=[self historyDataAt:folder];
    if (folder>=0) close(folder);
    // Manifest writes can proceed independently of a long cold archive build.
    dispatch_group_leave(_loaded);
    [_archive waitUntilLoaded];
    NSString *header=[NSString stringWithFormat:@"# GOW3-PSO-SEED-1\t%@\n",_seedShaderID];
    NSArray *seedRanges=g3RowRanges(_seedData,header), *userRanges=g3RowRanges(history,[self historyHeader]);
    NSMutableSet *seen=[NSMutableSet set];
    NSMutableArray *pending=[NSMutableArray array];
    NSUInteger indexed=0,invalidSeed=0,invalidUser=0;
    // The writable archive covers both full lists, across all packaged
    // sample counts. Labels and their source never affect a PSO's identity.
    for (NSArray *ranges in @[seedRanges,userRanges]) {
        BOOL bundled=ranges==seedRanges;
        NSData *data=bundled ? _seedData : history;
        for (NSValue *range in ranges) @autoreleasepool {
            if (![self admitStartup]) return;
            NSArray *row=g3ReadRow(data,range.rangeValue);
            BOOL compute=row.count==3;
            if (!row || !g3String(row[0],256,NO) ||
                !(compute ? [self validComputeDescription:row[1]] : [self validDescription:row[1]]) ||
                (bundled && ![self validBundledRecipe:row[1] compute:compute])) {
                if (bundled) ++invalidSeed;
                else ++invalidUser;
                continue;
            }
            NSString *key=[self cacheKey:row[0] description:row[1]];
            if ([seen containsObject:key]) continue;
            [seen addObject:key];
            if ([_archive containsKey:key]) { ++indexed; continue; }
            // Explicit archive opt-out is memory-only and cannot keep more
            // PSOs than the resident cache. Never apply this to disk builds.
            if (!_archive && pending.count>=G3PsoResidentLimit) continue;
            [pending addObject:@[key,data,range]];
        }
    }
    _seedData=nil;
    g3StartupLog("pso-archive-plan seed=%lu user=%lu unique=%lu invalid=%lu indexed=%lu pending=%lu archive=%d"
                 " invalidSeed=%lu invalidUser=%lu liveRecords=%lu",
        (unsigned long)seedRanges.count,(unsigned long)userRanges.count,(unsigned long)seen.count,
        (unsigned long)(invalidSeed+invalidUser),(unsigned long)indexed,(unsigned long)pending.count,_archive!=nil,
        (unsigned long)invalidSeed,(unsigned long)invalidUser,(unsigned long)_liveInputs.count);
    [_startup lock];
    _startupPlanned=YES;
    _startupTotal=indexed+pending.count;
    _startupDone=indexed;
    _startupFinished=!_archive && !pending.count;
    [_startup broadcast];
    [_startup unlock];
    if (_archive) {
        [self prepareArchive:pending];
        return;
    }
    for (NSArray *task in pending) @autoreleasepool {
        if (![self admitStartup]) return;
        NSArray *row=g3ReadRow(task[1],[task[2] rangeValue]);
        [self enqueueWarm:row[0] snapshot:nil description:row[1] compute:row.count==3
                  timeout:DISPATCH_TIME_FOREVER startup:YES];
    }
}

NSErrorDomain const G3ComputeFunctionErrorDomain=@"G3ComputeFunction";
static BOOL validComputeKernel(MTL4ComputePipelineDescriptor *pipe,NSError **error) {
    id descriptor=pipe.computeFunctionDescriptor;
    if (![descriptor isKindOfClass:MTL4LibraryFunctionDescriptor.class]) {
        if (error) *error=[NSError errorWithDomain:G3ComputeFunctionErrorDomain
            code:G3ComputeMissingFunction userInfo:@{NSLocalizedDescriptionKey:@"Missing Metal compute function descriptor"}];
        return NO;
    }
    MTL4LibraryFunctionDescriptor *entry=descriptor;
    id<MTLFunction> fn=entry.name.length ? [entry.library newFunctionWithName:entry.name] : nil;
    if (fn && fn.functionType==MTLFunctionTypeKernel) return YES;
    if (error) *error=[NSError errorWithDomain:G3ComputeFunctionErrorDomain
        code:fn ? G3ComputeWrongFunctionStage : G3ComputeMissingFunction
        userInfo:@{NSLocalizedDescriptionKey:fn ? @"Metal function is not compute" : @"Missing Metal compute function"}];
    return NO;
}
static id compile(id<MTL4Compiler> compiler,id descriptor,BOOL compute,NSError **error) {
    G3_PHASE_SCOPE(compileTiming,GTPsoCompile);
    if (compute) {
#if G3_NX_AGGREGATES
        uint64_t t0=g3NxNow();
#endif
        id result=[compiler newComputePipelineStateWithDescriptor:descriptor compilerTaskOptions:nil error:error];
#if G3_NX_AGGREGATES
        g3NxAdd(NxComputeBuildNs,g3NxNow()-t0);
        if (result) g3NxAdd(NxComputeBuilt,1);
#endif
        if (result) G3_PHASE_COUNT(GPPsoCreated,1);
        return result;
    }
    id result=[compiler newRenderPipelineStateWithDescriptor:descriptor compilerTaskOptions:nil error:error];
    if (result) G3_PHASE_COUNT(GPPsoCreated,1);
    return result;
}

- (id<MTLRenderPipelineState>)pipelineForKey:(NSString *)key descriptor:(MTL4RenderPipelineDescriptor *)descriptor
                                      error:(NSError **)error {
    MTL4RenderPipelineDescriptor *snapshot=[descriptor copy];
    return [self pipeline:key descriptor:snapshot description:[self encode:snapshot] compute:NO worker:nil allowSpecRetry:YES error:error];
}
- (id<MTLComputePipelineState>)computeForKey:(NSString *)key descriptor:(MTL4ComputePipelineDescriptor *)descriptor
                                      error:(NSError **)error {
    MTL4ComputePipelineDescriptor *snapshot=[descriptor copy];
    return [self pipeline:key descriptor:snapshot description:[self encodeCompute:snapshot] compute:YES worker:nil allowSpecRetry:YES error:error];
}

- (void)beginUnkeyedDemand {
    [_lock lock];
    ++_runningDemand;
    [_lock unlock];
    if (_beforeDemandWait) _beforeDemandWait();
}

- (void)endUnkeyedDemand {
    [_lock lock];
    if (!--_runningDemand) [_lock broadcast];
    [_lock unlock];
}

- (id<MTLRenderPipelineState>)compileDirectRenderDescriptor:(MTL4RenderPipelineDescriptor *)descriptor
                                                      error:(NSError **)error {
    // Keep unregistered live/prebaked states off the shared/persistent cache
    // but give this exact synchronous compile the same scheduler priority.
    [self beginUnkeyedDemand];
    TRACE_START(directStart);
    id<MTLRenderPipelineState> result=[_compiler newRenderPipelineStateWithDescriptor:descriptor
                                                                 compilerTaskOptions:nil error:error];
    TRACE_END(directStart,"direct",NO,result!=nil);
    if (result) atomic_fetch_add_explicit(&_unkeyedBuilt,1,memory_order_relaxed);
    [self endUnkeyedDemand];
    return result;
}

- (id)pipeline:(NSString *)key descriptor:(id)snapshot description:(NSArray *)description compute:(BOOL)compute
        worker:(G3PipelineEntry *)worker allowSpecRetry:(BOOL)allowSpecRetry error:(NSError **)error {
    NSString *stableKey=[key copy];
    G3PsoExactKey *exact=[[G3PsoExactKey alloc] initWithData:[self descriptorKey:stableKey description:description]];
    if (!exact) {
        if (worker) return nil;
        G3_PHASE_COUNT(GPPsoMiss,1);
        if (compute && !validComputeKernel(snapshot,error)) return nil;
        [self beginUnkeyedDemand];
        TRACE_START(unkeyedStart);
        id result=compile(_compiler,snapshot,compute,error);
        TRACE_END(unkeyedStart,"unkeyed",NO,result!=nil);
        if (result) atomic_fetch_add_explicit(&_unkeyedBuilt,1,memory_order_relaxed);
        [self endUnkeyedDemand];
        return result;
    }
    [_lock lock];
    G3PipelineEntry *entry=_entries[exact];
    // A distinct synchronous demand must not have to compete with a
    // speculative compile that was still queued when it arrived. Current
    // native builds cannot be preempted; only future starts wait here.
    while (worker && !_cancelWarm && worker==entry && !worker.running && _runningDemand) {
        [_lock wait];
        entry=_entries[exact];
    }
    if (worker && (_cancelWarm || worker!=entry || worker.running)) {
        if (_cancelWarm && worker==entry && !worker.running) [_entries removeObjectForKey:exact];
        [_lock unlock];
        return nil; // canceled, claimed by demand, or stale failed token
    }
    BOOL build=!entry || !entry.running;
    if (!entry) {
        entry=[G3PipelineEntry new];
        entry.condition=[NSCondition new];
        _entries[exact]=entry;
    }
    if (build) {
        entry.running=YES;
        if (!worker) ++_runningDemand;
    } else if (!worker) entry.recent=YES;
    // Completion publishes done under both locks. Snapshot here so the
    // recorder never hands off a block while holding either cache lock.
    BOOL pending=!worker && !entry.done;
    [_lock unlock];
    if (pending && _beforeDemandWait) _beforeDemandWait();
    if (!build) {
        [entry.condition lock];
        if (!entry.done) {
            G3_PHASE_COUNT(GPPsoWait,1);
            G3_PHASE_SCOPE(waitTiming,GTPsoWait);
            TRACE_START(joinStart);
            while (!entry.done) [entry.condition wait];
            TRACE_END(joinStart,"join",worker!=nil,entry.done);
        } else if (entry.pipeline) G3_PHASE_COUNT(GPPsoSharedHit,1);
        id result=entry.pipeline;
        BOOL retry=allowSpecRetry && !result && entry.failedSpeculation;
        if (!result && !retry && error) *error=entry.error;
        [entry.condition unlock];
        if (retry) return [self pipeline:stableKey descriptor:snapshot description:description
                                      compute:compute worker:nil allowSpecRetry:NO error:error];
        if (result && !worker) {
            [_lock lock];
            if (!entry.demanded) {
                entry.demanded=YES;
                NSArray *row=compute ? @[stableKey,description,@"C"] : @[stableKey,description];
                NSString *digest=g3Digest(@[exact.data]);
                [self remember:row key:digest descriptor:exact.data];
            }
            [_lock unlock];
        }
        return result;
    }
    NSString *cacheKey=g3Digest(@[exact.data]);
    G3_PHASE_COUNT(GPPsoMiss,1);
    NSError *failure=nil;
    if (!snapshot && worker)
        snapshot=compute ? [self decodeCompute:description] : [self decode:description];
    // A speculatively realized descriptor must pass the usual round trip.
    // Failure drops the entry so a later exact demand can build on its own.
    BOOL usable=snapshot && (!compute || validComputeKernel(snapshot,&failure));
    const BOOL runtime=!compute && ([description[0][0] unsignedIntegerValue]==2 || [description[1][0] unsignedIntegerValue]==2);
    TRACE_START(archiveStart);
    id result=usable ? (compute ? (id)[_archive compute:snapshot key:cacheKey admit:nil] : (id)[_archive render:snapshot key:cacheKey admit:nil]) : nil;
    if (usable && _archive) TRACE_END(archiveStart,"archive",worker!=nil,result!=nil);
    if (result) G3_PHASE_COUNT(GPPsoArchiveHit,1);
    if (result && runtime) {
        @synchronized(_liveArchiveHits) { [_liveArchiveHits addObject:result]; }
    }
    if (runtime && getenv("G3_LIVE_PSO_TRACE")) {
#if TARGET_OS_IOS
        g3_mobile_log("live-pso decision=%s key=%s vs=%s ps=%s",result ? "archive-hit" : "compile",
                      cacheKey.UTF8String,[description[0][1] UTF8String],[description[1][1] UTF8String]);
#else
        fprintf(stderr,"live-pso decision=%s key=%s vs=%s ps=%s\n",result ? "archive-hit" : "compile",
                cacheKey.UTF8String,[description[0][1] UTF8String],[description[1][1] UTF8String]);
#endif
    }
    if (usable && !result) {
        G3ArchiveEpoch *epoch=runtime ? [_archive beginLiveWorkingCapture] : nil;
        if (!epoch) epoch=[_archive beginCapture];
        TRACE_START(compilerStart);
        result=compile(epoch.compiler ?: _compiler,snapshot,compute,&failure);
        TRACE_END(compilerStart,"compiler",worker!=nil,result!=nil);
        [_archive finishCapture:epoch success:result!=nil key:cacheKey];
        // Archive capture must remain optional even if Metal refuses it.
        if (!result && epoch) {
            TRACE_START(retry);
            result=compile(_compiler,snapshot,compute,&failure);
            TRACE_END(retry,"fallback",worker!=nil,result!=nil);
        }
        if (result) {
            atomic_uint *counter=worker ? &_warmBuilt : runtime ? &_livePsoDemandBuilt : &_fixedDemandBuilt;
            atomic_fetch_add_explicit(counter,1,memory_order_relaxed);
        }
    }
    if (result && runtime) {
        @synchronized(_liveArchiveHits) { [_livePipelineKeys setObject:cacheKey forKey:result]; }
    }
    [_lock lock];
    if (result) {
        [_completed addObject:exact];
        if (_completed.count>G3PsoResidentLimit) {
            // Same overall bound as B23, but a recent use grants a second
            // chance. Never evict the just-built entry or pending waiters.
            for (;;) {
                G3PsoExactKey *old=_completed.firstObject;
                [_completed removeObjectAtIndex:0];
                G3PipelineEntry *candidate=_entries[old];
                if (candidate==entry || candidate.recent) {
                    candidate.recent=NO;
                    [_completed addObject:old];
                    continue;
                }
                [_entries removeObjectForKey:old];
                break;
            }
        }
        NSArray *row=compute ? @[stableKey,description,@"C"] : @[stableKey,description];
        if (!worker) {
            entry.demanded=YES;
            [self remember:row key:cacheKey descriptor:exact.data];
        }
    } else {
        [_entries removeObjectForKey:exact];
    }
    [entry.condition lock];
    entry.pipeline=result;
    entry.error=failure;
    entry.failedSpeculation=worker!=nil && !result;
    entry.done = YES;
    [entry.condition broadcast];
    [entry.condition unlock];
    if (!worker && !--_runningDemand) [_lock broadcast];
    BOOL startup=entry.startupTracked;
    entry.startupTracked=NO;
    [_lock unlock];
    if (startup) [self finishStartupRecipeReady:result!=nil error:failure];
    if (!result && error) *error = failure;
    return result;
}

// Demand takes an exact queued token itself, like nxnative
// 7385d9c7 pso_pend_slot/start/take, or waits only for that exact running job.
- (BOOL)enqueueWarm:(NSString *)key snapshot:(id)snapshot description:(NSArray *)description
           compute:(BOOL)compute timeout:(dispatch_time_t)timeout startup:(BOOL)startup {
    NSString *stableKey=[key copy];
    G3PsoExactKey *exact=[[G3PsoExactKey alloc] initWithData:[self descriptorKey:stableKey description:description]];
    if (!exact) {
        if (startup) [self finishStartupRecipeReady:NO error:nil];
        return NO;
    }
    if (timeout==DISPATCH_TIME_FOREVER) {
        // The loader must be able to release its raw plan if canceled while
        // the worker is in an uninterruptible Metal compiler call.
        while (dispatch_semaphore_wait(_warmSlots,dispatch_time(DISPATCH_TIME_NOW,100*NSEC_PER_MSEC))) {
            [_lock lock]; BOOL canceled=_cancelWarm; [_lock unlock];
            if (canceled) return NO;
        }
    } else if (dispatch_semaphore_wait(_warmSlots,timeout)) return NO;
    [_lock lock];
    G3PipelineEntry *entry=_entries[exact];
    if (_cancelWarm || entry || (!startup && (_runningDemand || atomic_load(&_predicted)>=G3PredictionBudget))) {
        // The exact same descriptor may already be running on a demand
        // thread. Do not count it until that owner really publishes a result.
        BOOL terminal=startup && !_cancelWarm && entry.done;
        BOOL ready=entry.pipeline!=nil;
        NSError *failure=entry.error;
        if (startup && !_cancelWarm && entry && !terminal) entry.startupTracked=YES;
        [_lock unlock];
        dispatch_semaphore_signal(_warmSlots);
        if (terminal) [self finishStartupRecipeReady:ready error:failure];
        return NO;
    }
    entry=[G3PipelineEntry new];
    entry.condition=[NSCondition new];
    if (!startup) atomic_fetch_add(&_predicted,1);
    entry.startupTracked=startup;
    _entries[exact]=entry;
    [_lock unlock];
    dispatch_group_async(_warmJobs,_warmWorker,^{ @autoreleasepool {
        [self pipeline:stableKey descriptor:snapshot description:description compute:compute worker:entry allowSpecRetry:NO error:nil];
        dispatch_semaphore_signal(self->_warmSlots);
    } });
    return YES;
}

- (void)prewarmKey:(NSString *)key descriptor:(MTL4RenderPipelineDescriptor *)descriptor {
    if (atomic_load(&_predicted)>=G3PredictionBudget) return;
    MTL4RenderPipelineDescriptor *snapshot=[descriptor copy];
    [self enqueueWarm:key snapshot:snapshot description:[self encode:snapshot] compute:NO
              timeout:DISPATCH_TIME_NOW startup:NO];
}

- (void)cancelSpeculation {
    // Starting a Metal compile is irreversible. Allow it to finish; no
    // queued future is allowed to begin once the Screen tears down.
    [_lock lock];
    _cancelWarm=YES;
    [_lock broadcast];
    [_lock unlock];
    [_startup lock];
    _startupCancelled=YES;
    [_startup broadcast];
    [_startup unlock];
}

- (void)flushArchive {
    dispatch_async(_ioQueue, ^{ [self writeManifest]; });
    [_archive reportAndFlush];
}
- (G3PsoCompileCounts)compileCounts {
    unsigned live=atomic_load(&_livePsoDemandBuilt);
    return (G3PsoCompileCounts){.prep=atomic_load(&_prepBuilt),.predicted=atomic_load(&_predicted),
        .warm=atomic_load(&_warmBuilt),.demand=atomic_load(&_fixedDemandBuilt)+live,.demandLive=live,
        .unkeyed=atomic_load(&_unkeyedBuilt)};
}
- (G3ArchiveCounts)archiveCounts { return _archive ? _archive.counts : (G3ArchiveCounts){0}; }
- (G3LiveLibraryCounts)liveLibraryCounts {
    return (G3LiveLibraryCounts){.knownSource=atomic_load(&_liveKnownBuilt),
        .warm=atomic_load(&_liveWarmBuilt),.demand=atomic_load(&_liveDemandBuilt)};
}
- (void)waitUntilIdle {
    dispatch_sync(_warmQueue, ^{});
    dispatch_group_wait(_warmJobs,DISPATCH_TIME_FOREVER);
    dispatch_sync(_ioQueue, ^{ [self writeManifest]; });
    [_archive waitUntilIdle];
}
@end
