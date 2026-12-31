// SPDX-License-Identifier: GPL-2.0-or-later
#import <MetalKit/MetalKit.h>
#include "Bootstrap.h"
#include "GameFPS.h"
#include "PlayQuality.h"
#if G3_PLAY_ASPECT
#import "Upscale.h"
#include "VideoColor.h"
#endif

@interface G3Screen : NSObject <MTKViewDelegate>
@property(nonatomic, readonly) id<MTLDevice> device;
#if G3_PLAY_ASPECT
@property(nonatomic) G3PlayQuality playQuality;
@property(atomic) G3UpscaleMode upscaleMode;
@property(nonatomic,readonly) id<MTLTexture> displayedPicture;
@property(atomic) G3DisplaySettings displaySettings;
@property(atomic) CGSize playViewport;
- (BOOL)prepareTemporalForOutput:(CGSize)pixels error:(NSError **)error;
- (BOOL)requestViewport:(CGSize)viewport scene:(G3PlayExtent)size adaptive:(BOOL)adaptive;
@property(nonatomic, readonly) G3PlayExtent requestedSceneSize;
@property(nonatomic, readonly) G3PlayExtent currentSceneSize;
@property(nonatomic, readonly) G3PlayExtent playExtent;
#endif
@property(nonatomic, readonly) G3Display display;
#if G3_AIR_WIDE_1680_ADAPTER
- (G3Display)airWide1680MetadataDisplay;
- (BOOL)airWide1680AllocationProof;
#endif
#if G3_AIR_CAPTURE_FIT43
- (NSData *)airCaptureStockFit43:(id<MTLTexture>)source error:(NSError **)error;
#endif
#if G3_AIR_WIDE_FIRST_RECT
- (G3Display)airWideOffscreenDisplay;
#if G3_AIR_WIDE_BLANK_PROOF
- (BOOL)airWideBlankProof:(NSError **)error;
#endif
#endif
@property(nonatomic, copy) void (^presented)(BOOL);
@property(atomic, copy) void (^frameAvailable)(BOOL textured);
// Shared startup probe results; not populated during ordinary Play.
@property(atomic, copy) NSData *firstFrame;
@property(atomic) unsigned depthChecks;
@property(atomic) unsigned postPasses;
#if defined(GOW3_IOS_PLAY) && !TARGET_OS_OSX
@property(nonatomic,readonly) G3HUDFrame HUDFrame;
- (void)setFPSHUDVisible:(BOOL)visible performance:(BOOL)performance refreshHz:(unsigned)hz;
#endif
- (void)observeStartupWarmup:(void (^)(NSUInteger done, NSUInteger total, NSUInteger failed))progress;
#if TARGET_OS_OSX
- (void)cancelPipelinePreparation;
// Host acceptance only, after guest execution has stopped.
- (void)waitForTestPipelineArchive;
#endif
#if TARGET_OS_IOS
// Main queue, after the first game drawable reaches the display.
@property(nonatomic,copy) dispatch_block_t firstVideoPresented;
- (void)flushPipelineArchive;
@property(nonatomic,copy) void (^shaderPreparation)(NSUInteger done, NSUInteger total);
- (void)observeStartupWarmup:(void (^)(NSUInteger done, NSUInteger total, NSUInteger failed))progress
             archiveProgress:(void (^ _Nullable)(NSUInteger done, NSUInteger total, NSUInteger failed))archiveProgress;
@property(nonatomic) BOOL mobilePlayUsesSharedCore;
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
- (void)requestMobilePresentation:(MTKView *)view retained:(BOOL)retained;
- (void)stopMobileCappedPresentation;
#endif
#endif
@property(nonatomic) unsigned mobilePresentationFPSCap;
@property(nonatomic) BOOL frameGeneration;
@property(nonatomic) BOOL frameBuffering;
#if G3_PLAY_ASPECT
- (BOOL)applySourceFPS:(unsigned)rate frameGeneration:(BOOL)generate;
- (BOOL)requestFrameGeneration:(MTKView *)view;
- (void)stopFrameGeneration;
@property(atomic,readonly) uint64_t generatedPresented;
#endif
@property(atomic) BOOL showVideo;
// Use the same serial writer/copy queue and three-slot UI consumer ring.
@property(nonatomic) BOOL orderedPresentationSink;

// Explicit CPU readback for verifiers and guest-visible CPU consumers.
- (BOOL)readTexture:(id<MTLTexture>)texture region:(MTLRegion)region
              bytes:(void *)destination row:(NSUInteger)row;
- (BOOL)prepare:(NSDictionary *)assets error:(NSError **)error;
- (BOOL)render:(id<MTLTexture>)target drawable:(id<CAMetalDrawable>)drawable
    completion:(void (^)(NSError *))completion error:(NSError **)error;
@end
