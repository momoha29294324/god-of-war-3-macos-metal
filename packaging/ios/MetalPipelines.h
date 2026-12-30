// SPDX-License-Identifier: GPL-2.0-or-later
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import "MetalArchive.h"

NS_ASSUME_NONNULL_BEGIN

// Errors raised before passing an unresolved/wrong-stage function to Metal.
extern NSErrorDomain const G3ComputeFunctionErrorDomain;
enum { G3ComputeMissingFunction=1, G3ComputeWrongFunctionStage=2 };

// Successful Metal library builds from validated live draw records. A
// source available at launch can be built on either path, even on a PSO hit.
typedef struct { unsigned warm, demand, knownSource; } G3LiveLibraryCounts;
// prep counts successful startup archive builds. predicted counts
// accepted runtime hints (including those satisfied by archive lookups).
// demandLive is the subset of demand with at least one bank 2 stage.
typedef struct { unsigned prep, warm, demand, unkeyed, predicted, demandLive; } G3PsoCompileCounts;

// Populate only from a verified paired image index before starting prewarm.
// Recipes carry the payload digest, never a file offset or a process token.
@interface G3PsoLibraries : NSObject
- (instancetype)initWithFile:(NSFileHandle *)file;
- (void)addHash:(const uint8_t *)digest offset:(uint64_t)offset size:(uint32_t)size stage:(unsigned)stage;
@end

// An exact Metal 4 pipeline cache. Native render and compute PSOs can use the
// same device-local binary archive engine on normal iOS/macOS Play.
// Missing, unavailable or rejected PSOs use the ordinary compiler.
@interface G3MetalPipelines : NSObject

// Set before the first draw. Runs on the requesting thread, outside cache
// locks, only for synchronous builds and joins. Never called by prewarm.
@property(nonatomic,copy,nullable) dispatch_block_t beforeDemandWait;

// Supply the actual metallib bytes so changing shader code invalidates the
// device-specific manifest. A nil supplementary library has nil bytes.
// G3_PSO_ARCHIVE=0/1 controls local Metal binary archives;
// G3_PSO_MANIFEST=0/1 independently selects startup TSV prewarm.
// Normal Play records recent descriptors regardless of startup prewarm.
- (instancetype)initWithDevice:(id<MTLDevice>)device
                     compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest
                   supplement:(nullable id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData
               supplementData:(nullable NSData *)supplementData;

// Pass the actual verified paired image digest to admit already-validated
// runtime variants into the same archive/TSV lifecycle.
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(nullable id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(nullable NSData *)supplementData
               liveImageDigest:(nullable NSData *)image;
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(nullable id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(nullable NSData *)supplementData
                        caches:(nullable NSURL *)caches documents:(nullable NSURL *)documents
               liveImageDigest:(nullable NSData *)image;
- (instancetype)initWithDevice:(id<MTLDevice>)device compiler:(id<MTL4Compiler>)compiler
                         guest:(id<MTLLibrary>)guest supplement:(nullable id<MTLLibrary>)supplement
                     guestData:(NSData *)guestData supplementData:(nullable NSData *)supplementData
                        caches:(nullable NSURL *)caches documents:(nullable NSURL *)documents
               liveImageDigest:(nullable NSData *)image
                      seedData:(nullable NSData *)seed shaderID:(nullable NSString *)shaderID
                      prebaked:(nullable G3PsoLibraries *)prebaked;
- (BOOL)registerPrebakedLibrary:(id<MTLLibrary>)library bytes:(const void *)bytes length:(size_t)length;
@property(nonatomic,readonly) BOOL acceptsLiveVariants;
- (NSArray<NSData *> *)acceptedLiveVariantRecords;
- (nullable id<MTLLibrary>)liveVariantLibraryForRecord:(NSData *)record
                                            entryName:(NSString * _Nullable * _Nullable)entryName;
// Call only after a validated pipeline and its resource bindings encoded a draw.
- (void)rememberAcceptedLiveVariant:(NSData *)record;
- (BOOL)liveArchiveProducedPipeline:(id<MTLRenderPipelineState>)pipeline;
- (nullable NSString *)exactLivePipelineKey:(id<MTLRenderPipelineState>)pipeline;

// For tests or a custom TSV cache location; nil disables disk persistence.
- (instancetype)initWithDevice:(id<MTLDevice>)device
                     compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest
                   supplement:(nullable id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData
               supplementData:(nullable NSData *)supplementData
                  manifestURL:(nullable NSURL *)manifestURL;

- (instancetype)initWithDevice:(id<MTLDevice>)device
                     compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest
                   supplement:(nullable id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData
               supplementData:(nullable NSData *)supplementData
                  manifestURL:(nullable NSURL *)manifestURL
             archiveDirectory:(nullable NSURL *)archiveDirectory;

// Supplying a private trust directory enables the Files-visible cache:
// opaque archive bytes must match an app-written receipt before Metal opens
// an isolated snapshot. The archive and manifest go under shader-cache/.
- (instancetype)initWithDevice:(id<MTLDevice>)device
                     compiler:(id<MTL4Compiler>)compiler
                        guest:(id<MTLLibrary>)guest
                   supplement:(nullable id<MTLLibrary>)supplement
                    guestData:(NSData *)guestData
               supplementData:(nullable NSData *)supplementData
                  manifestURL:(nullable NSURL *)manifestURL
             archiveDirectory:(nullable NSURL *)archiveDirectory
             trustedDirectory:(nullable NSURL *)trustedDirectory;

- (instancetype)init NS_UNAVAILABLE;

// key is a stable caller hint; the actual descriptor, library identity and
// device are also checked. Unrecognized descriptors are compiled directly.
- (nullable id<MTLRenderPipelineState>)pipelineForKey:(NSString *)key
                                           descriptor:(MTL4RenderPipelineDescriptor *)descriptor
                                                error:(NSError * _Nullable * _Nullable)error;

- (nullable id<MTLComputePipelineState>)computeForKey:(NSString *)key
                                           descriptor:(MTL4ComputePipelineDescriptor *)descriptor
                                                error:(NSError * _Nullable * _Nullable)error;
// The caller has an exact runtime descriptor but no portable archive key.
- (nullable id<MTLRenderPipelineState>)compileDirectRenderDescriptor:(MTL4RenderPipelineDescriptor *)descriptor
                                                             error:(NSError * _Nullable * _Nullable)error;
- (void)flushArchive;
- (G3ArchiveCounts)archiveCounts;
- (G3PsoCompileCounts)compileCounts;
- (G3LiveLibraryCounts)liveLibraryCounts;

// Optional look-ahead when the caller already knows an upcoming descriptor.
// The descriptor is copied; unsupported descriptors and work beyond the
// bounded queue are left to demand.
- (void)prewarmKey:(NSString *)key descriptor:(MTL4RenderPipelineDescriptor *)descriptor;

// Abandon queued speculation without waiting for an active native compile.
- (void)cancelSpeculation;

// Wait for archive publication before Play, reporting progress off the
// iOS main queue. Archive failures remain eligible for first-use compilation.
// Counts advance per compiler result; even at done==total this method waits
// for serialization and the durable index before returning.
- (void)observeStartupWarmup:(void (^)(NSUInteger done, NSUInteger total, NSUInteger failed))progress;
- (void)observeStartupWarmup:(void (^)(NSUInteger done, NSUInteger total, NSUInteger failed))progress
             archiveProgress:(void (^ _Nullable)(NSUInteger done, NSUInteger total, NSUInteger failed))archiveProgress;

// Wait for queued prewarm and manifest writes. Intended for tests/shutdown,
// never call this on a pipeline callback or the cache's own queues.
- (void)waitUntilIdle;
@end

NS_ASSUME_NONNULL_END
