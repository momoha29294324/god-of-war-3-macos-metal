// SPDX-License-Identifier: GPL-2.0-or-later
#import "SceneTexture.h"

// The first element of storage is immutable NSData. Keep its lifetime and
// its byte pointer together, including when a pipeline cannot be cached.
typedef struct {
    NSArray *storage;
    const struct G3StagePlan *bindings;
} G3CachedStage;

// One resident entry owns the exact pipeline and its immutable reflection
// plans. Guest addresses, textures and constants still belong to the draw.
@interface G3DrawPipeline : NSObject {
@public
    id<MTLRenderPipelineState> state,gradePipeline;
#if defined(G3_HOST_EOP_PROBE)
    id<MTLRenderPipelineState> rayPipeline,splitOverlayPipeline,separateQuadPipeline,separateMeshPipeline;
#endif
    G3CachedStage vertexPlan, fragmentPlan;
    BOOL reduceTextures;
}
@end
@implementation G3DrawPipeline
@end

// Draws targeting the same attachments can share a render pass until
// a PM4 synchronization point. Retain everything referenced by GPU address.
__attribute__((objc_direct_members))
@interface G3Pass : NSObject {
@public
    unsigned splits,visibilityStart,visibilityCount,visibilityUsed,visibilityReported;
    unsigned videoSlot;
    G3Range predicateArgs;
    uintptr_t colorAddress, secondAddress, depthAddress;
    BOOL skipSplit,deferredCut,shadowDepth;
    BOOL motionPrefix; // draws counts indexed work only, for split scheduling
    BOOL particlePrefix,particleDual,depthPrefix;
    BOOL overlayPair,overlaySingle;
#if defined(G3_HOST_EOP_PROBE)
    BOOL prefixJoined;
#endif
    uintptr_t quadMaterials[3],quadStencil;
    uint64_t quadGeneration;
    uintptr_t particleSource;
    BOOL (^openDepth)(G3Pass *,id<MTLTexture>,id<MTLTexture>);
    BOOL vertexImagesOrdered;
    id<MTLTexture> bgrSource[4], bgrView[4];
    MTLPixelFormat bgrFormat[4];
    unsigned nextBGR;
    id<MTLTexture> cubeArray, volumeABGR;
    BOOL cleared, discardDepth, stencilOnly;
    G3PlayExtent logicalColor, logicalDepth;
    G3Range auxiliary[2], clipTransform;
#if G3_AIR_GLYPH_ROI
    unsigned airGlyphTag;
    unsigned airGlyphCandidates[3];
    unsigned airGlyphVisibilityCount,airGlyphVisibilityAnchor,airGlyphVisibilityWidth;
    unsigned airGlyphVisibilityTag[3];
    float airGlyphAtlasUV[3][4];
#endif
#if G3_AIR_NATIVE_HORPLUS_SPOTS
    unsigned airUpSerial,airUpLoad;
    uint64_t airUpFirstVS,airUpFirstPS;
#endif
}
@property(nonatomic,strong) id<MTLBuffer> visibility, predicateCounts;
#if G3_AIR_GLYPH_ROI
@property(nonatomic,strong) id<MTLBuffer> airGlyphSnapshot;
@property(nonatomic,strong) id<MTLBuffer> airGlyphNaturalPass;
@property(nonatomic,strong) id<MTLBuffer> airGlyphVisibility;
@property(nonatomic,strong) id<MTLBuffer> airGlyphColorWitness;
@property(nonatomic,strong) NSMutableArray<id<MTLTexture>> *airGlyphAtlases;
#endif
#if G3_AIR_NATIVE_HORPLUS_SPOTS
@property(nonatomic,strong) id<MTLBuffer> airUpSamples;
#endif
@property(nonatomic,strong) id<MTL4CommandBuffer> commands;
@property(nonatomic,strong) id<MTL4RenderCommandEncoder> encoder;
@property(nonatomic,strong) id<MTLResidencySet> set;
@property(nonatomic,strong) NSMutableArray *objects;
@property(nonatomic,strong) id<MTLTexture> base, secondary, depth, targetView, secondView;
@property(nonatomic) MTLPixelFormat format, format2;
@property(nonatomic) BOOL stencil;
@property(nonatomic) unsigned draws;
@end
@implementation G3Pass
@end

// A scene resize replaces the attachments. Reuse their immutable dimensions
// only while the exact Metal objects are still bound to this encoder.
static inline G3PlayExtent g3PassSize(G3Pass *pass,id<MTLTexture> texture) {
    if (pass && texture) {
        if (pass.base==texture) return pass->logicalColor;
        if (pass.depth==texture) return pass->logicalDepth;
    }
    return g3LogicalSize(texture);
}

// A view describes component mapping, not a snapshot of the pixels. Only
// use this after validating the live surface or resolving the current MSAA
// contents. Bindings can name a new Metal object at the same guest address.
static inline id<MTLTexture> g3PassBGR(G3Pass *pass,id<MTLTexture> texture,MTLPixelFormat format) {
    if (pass && texture) {
        for (unsigned i=0;i<4;++i)
            if (pass->bgrSource[i]==texture && pass->bgrFormat[i]==format) return pass->bgrView[i];
        id<MTLTexture> view=g3BGR(texture,format);
        if (view) {
            unsigned i=pass->nextBGR++%4;
            pass->bgrSource[i]=texture;
            pass->bgrFormat[i]=format;
            pass->bgrView[i]=view;
        }
        return view;
    }
    return g3BGR(texture,format);
}

// Only the view is cached. Each source has already passed the current
// descriptor checks. A Metal view retains its exact parent and sees writes
// to the same allocation, even when later draws change the sampled pixels.
static inline id<MTLTexture> g3PassCubeArray(G3Pass *pass,id<MTLTexture> source) {
    if (pass && pass->cubeArray.parentTexture==source) return pass->cubeArray;
    id<MTLTexture> view=[source newTextureViewWithPixelFormat:source.pixelFormat
        textureType:MTLTextureType2DArray levels:NSMakeRange(0,1) slices:NSMakeRange(0,6)];
    if (pass) pass->cubeArray=view;
    return view;
}

static inline id<MTLTexture> g3PassVolumeABGR(G3Pass *pass,id<MTLTexture> source) {
    if (pass && pass->volumeABGR.parentTexture==source) return pass->volumeABGR;
    id<MTLTexture> view=[source newTextureViewWithPixelFormat:source.pixelFormat
        textureType:MTLTextureType3D levels:NSMakeRange(0,1) slices:NSMakeRange(0,1)
        swizzle:MTLTextureSwizzleChannelsMake(MTLTextureSwizzleAlpha,MTLTextureSwizzleBlue,
                                              MTLTextureSwizzleGreen,MTLTextureSwizzleRed)];
    if (pass) pass->volumeABGR=view;
    return view;
}
