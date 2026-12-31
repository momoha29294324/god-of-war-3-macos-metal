// SPDX-License-Identifier: GPL-2.0-or-later
// Screen's serial PM4 producer owns all surfaces. UIKit/AppKit only publish
// the projection and scene together. VideoOut and CPU readback stay fixed.
- (BOOL)canFitScene:(G3PlayExtent)size {
    if (!g3ValidScene(size)) return NO;
    // Reserve room for both generations of full/half color, depth and MSAA
    // during a switch. Never silently clamp a request to a different size.
    uint64_t budget=_device.recommendedMaxWorkingSetSize;
    if (budget && (uint64_t)size.width*size.height*128>budget) return NO;
    return YES;
}

- (BOOL)requestViewport:(CGSize)viewport scene:(G3PlayExtent)size adaptive:(BOOL)adaptive {
    G3PlayExtent picture=g3PlayExtent(720,viewport.width,viewport.height);
    if (!picture.width || ![self canFitScene:size]) return NO;
    G3SceneRequest request={picture,size.width,size.height,adaptive};
    // Never interpolate across two different projections.
    if (self.frameGeneration && !g3SameSize(self.playExtent,picture)) [self stopFrameGeneration];
    self.playViewport=viewport;
    atomic_store(&_requestedScene,request);
    return YES;
}

- (G3PlayExtent)requestedSceneSize {
    return sceneLimit(atomic_load(&_requestedScene));
}

- (id<MTLTexture>)displayedPicture {
    @synchronized(_displayRing) { return _displayRing.current; }
}

- (G3PlayExtent)currentSceneSize {
    return g3UnpackScene(atomic_load(&_publishedScene));
}

// A resize can cross a Load action. Filter single-sample color and
// preserve individual MSAA samples, depth and stencil at the nearest pixel.
// This utility also resolves scaled VideoOut writes.
- (id<MTLRenderPipelineState>)resizePipeline:(id<MTLTexture>)src error:(NSError **)error {
    if (!_resizeLibrary) {
        MTL4LibraryDescriptor *library=[MTL4LibraryDescriptor new];
        library.options=[MTLCompileOptions new];
        library.options.languageVersion=MTLLanguageVersion4_0;
        library.source=@"#include <metal_stdlib>\n"
        "using namespace metal;\n"
        "struct V { float4 pos [[position]]; float2 uv; };\n"
        "vertex V sceneVertex(uint i [[vertex_id]]) {\n"
        "  float2 uv=float2((i<<1)&2,i&2); return {float4(uv*float2(2,-2)+float2(-1,1),0,1),uv}; }\n"
        "struct Z { float z [[depth(any)]]; uint s [[stencil]]; };\n"
        "template<typename T> uint2 pixel(float2 uv,T t) {\n"
        "  uint2 n=uint2(t.get_width(),t.get_height()); return min(uint2(uv*float2(n)),n-1); }\n"
        "fragment float4 color1(V v [[stage_in]], texture2d<float> t [[texture(0)]]) {\n"
        "  constexpr sampler linearFilter(filter::linear,address::clamp_to_edge); return t.sample(linearFilter,v.uv); }\n"
        "fragment float4 colorMS(V v [[stage_in]], texture2d_ms<float,access::read> t [[texture(0)]], uint i [[sample_id]]) {\n"
        "  return t.read(pixel(v.uv,t),i); }\n"
        "fragment Z depth1(V v [[stage_in]], depth2d<float,access::read> t [[texture(0)]],\n"
        "                  texture2d<uint,access::read> s [[texture(1)]]) {\n"
        "  uint2 p=pixel(v.uv,t); return {t.read(p),s.read(p).x}; }\n"
        "fragment Z depthMS(V v [[stage_in]], depth2d_ms<float,access::read> t [[texture(0)]],\n"
        "                   texture2d_ms<uint,access::read> s [[texture(1)]], uint i [[sample_id]]) {\n"
        "  uint2 p=pixel(v.uv,t); return {t.read(p,i),s.read(p,i).x}; }\n";
        _resizeLibrary=[_compiler newLibraryWithDescriptor:library error:error];
        if (!_resizeLibrary) return nil;
        _resizePipelines=[NSMutableDictionary dictionary];
    }
    NSNumber *key=@(src.pixelFormat*16+src.sampleCount);
    if (_resizePipelines[key]) return _resizePipelines[key];
    BOOL depth=src.pixelFormat==MTLPixelFormatDepth32Float_Stencil8;
    NSString *name=depth ? (src.sampleCount==1 ? @"depth1" : @"depthMS")
                         : (src.sampleCount==1 ? @"color1" : @"colorMS");
    MTL4RenderPipelineDescriptor *d=[MTL4RenderPipelineDescriptor new];
    d.vertexFunctionDescriptor=function(_resizeLibrary,@"sceneVertex");
    d.fragmentFunctionDescriptor=function(_resizeLibrary,name);
    d.rasterSampleCount=src.sampleCount;
    d.inputPrimitiveTopology=MTLPrimitiveTopologyClassTriangle;
    if (!depth) d.colorAttachments[0].pixelFormat=src.pixelFormat;
    id<MTLRenderPipelineState> state=[_compiler newRenderPipelineStateWithDescriptor:d compilerTaskOptions:nil error:error];
    if (state) _resizePipelines[key]=state;
    return state;
}

- (BOOL)resizeTexture:(id<MTLTexture>)src into:(id<MTLTexture>)dst error:(NSError **)error {
    id<MTLRenderPipelineState> pipe=[self resizePipeline:src error:error];
    if (!pipe || ![_replay begin:error]) return NO;
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount=2;
    id<MTL4ArgumentTable> args=[_device newArgumentTableWithDescriptor:layout error:error];
    if (!args) return NO;
    [args setTexture:src.gpuResourceID atIndex:0];
    NSMutableArray *pins=[NSMutableArray arrayWithObjects:src,dst,args,pipe,nil];
    BOOL depth=src.pixelFormat==MTLPixelFormatDepth32Float_Stencil8;
    if (depth) {
        id<MTLTexture> stencil=[src newTextureViewWithPixelFormat:MTLPixelFormatX32_Stencil8];
        if (!stencil) return NO;
        [pins addObject:stencil];
        [args setTexture:stencil.gpuResourceID atIndex:1];
        if (!_resizeDepth) {
            MTLDepthStencilDescriptor *d=[MTLDepthStencilDescriptor new];
            d.depthWriteEnabled=YES;
            d.depthCompareFunction=MTLCompareFunctionAlways;
            MTLStencilDescriptor *s=[MTLStencilDescriptor new];
            s.depthStencilPassOperation=MTLStencilOperationReplace;
            d.frontFaceStencil=d.backFaceStencil=s;
            _resizeDepth=[_device newDepthStencilStateWithDescriptor:d];
        }
        if (!_resizeDepth) return NO;
        [pins addObject:_resizeDepth];
        pass.depthAttachment.texture=pass.stencilAttachment.texture=dst;
        pass.depthAttachment.loadAction=pass.stencilAttachment.loadAction=MTLLoadActionDontCare;
        pass.depthAttachment.storeAction=pass.stencilAttachment.storeAction=MTLStoreActionStore;
    } else {
        pass.colorAttachments[0].texture=dst;
        pass.colorAttachments[0].loadAction=MTLLoadActionDontCare;
        pass.colorAttachments[0].storeAction=MTLStoreActionStore;
    }
    [_replay.residency addAllocation:src];
    [_replay.residency addAllocation:dst];
    id<MTL4RenderCommandEncoder> enc=[_replay.commands renderCommandEncoderWithDescriptor:pass];
    if (!enc) return NO;
    g3OrderDraw(enc,NO);
    g3ProfileStart(enc,'R',pass);
    G3_GRAPH(g3GraphImage("sample",0,src));
    g3ProfileProgram(enc,"resize",0,src.width,src.height,1);
    [enc setRenderPipelineState:pipe];
    if (depth) [enc setDepthStencilState:_resizeDepth];
    [enc setArgumentTable:args atStages:MTLRenderStageFragment];
    [enc setViewport:(MTLViewport){0,0,dst.width,dst.height,0,1}];
    [enc drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    g3ProfileEnd(enc,1,'R');
    [enc endEncoding];
    [_replay encoded:pins];
    return YES;
}

// Some passes attach VideoOut alongside scene depth and a second color.
// Present and read back the fixed guest layout, keeping the scaled original
// for subsequent loads and shader reads.
- (BOOL)updateScanout:(unsigned)slot error:(NSError **)error {
    id<MTLTexture> target=_targets[slot];
    id<MTLTexture> logical=_scanoutTargets[slot];
    G3ScanoutWrites *writes=[G3ScanoutWrites forTexture:logical];
    if (writes && ![self recordTemporalSource:target logical:logical writes:writes error:error]) return NO;
    if (target!=logical) {
        [writes beginWrite];
        if (![_replay deferScanoutFrom:target into:logical error:error]) return NO;
        if (writes) [_replay onCompletion:^BOOL{ return [writes finishWrite]; }];
    }
    atomic_store_explicit(&_slotScene[slot],g3PackScene(_scene),memory_order_release);
    return YES;
}

- (id<MTLTexture>)migrateSceneTexture:(id<MTLTexture>)old to:(G3PlayExtent)size error:(NSError **)error {
    MTLTextureDescriptor *desc=g3TextureUpgradeDescriptor(old);
    desc.width=size.width;
    desc.height=size.height;
    desc.usage=old.usage;
    id<MTLTexture> replacement=[_device newTextureWithDescriptor:desc];
    if (!replacement || ![self resizeTexture:old into:replacement error:error]) return nil;
    g3TagScene(replacement,g3LogicalSize(old));
    G3TextureContent *owner=g3TextureContent(old);
    if (owner) objc_setAssociatedObject(replacement,&g3TextureContentTag,owner,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    return replacement;
}

- (BOOL)applySceneRequest:(NSError **)error {
    const G3SceneRequest pendingRequest=atomic_load(&_requestedScene);
    const G3PlayExtent limit=sceneLimit(pendingRequest);
    if (!limit.width || !_guestSize.width) return YES;
    if (!g3SameSize(_picture,pendingRequest.picture)) {
        _picture=pendingRequest.picture;
        g3PublishProjection(_picture);
        g3RenderLog("Play projection %ux%u VideoOut %ux%u",_picture.width,_picture.height,
                    _guestSize.width,_guestSize.height);
    }
    G3PlayExtent next;
    if (pendingRequest.adaptive) {
        if (!_adaptiveScene.preset) [_replay setSceneTiming:YES];
        uint64_t invalid;
        const uint64_t gpu=[_replay sceneGPUTimeWithInvalidCount:&invalid];
        unsigned level=g3AdaptiveStep(&_adaptiveScene,g3AdaptiveCeiling(limit),clock_gettime_nsec_np(CLOCK_UPTIME_RAW),
                                      atomic_load(&_renderedFrames),gpu,invalid,TARGET_OS_OSX,gow3_ios_hud_target());
        next=g3AdaptiveExtent(level,limit);
    } else {
        if (_adaptiveScene.preset) {
            [_replay setSceneTiming:NO];
            _adaptiveScene=(G3AdaptiveScene){0};
        }
        next=limit;
    }
    if (!next.width || g3SameSize(next,_scene)) return YES;
    if (_pass || _pendingDepth || _ps4ComputeEncoder) return NO;
    NSMutableDictionary<NSNumber *,id<MTLTexture>> *pending=[NSMutableDictionary dictionary];
    NSMapTable *roots=[NSMapTable strongToStrongObjectsMapTable];
    for (uint32_t i=0;i<_surfaceMap.cap;++i) {
        id<MTLTexture> old=(__bridge id)_surfaceMap.vals[i];
        if (!old || (old.textureType!=MTLTextureType2D && old.textureType!=MTLTextureType2DMultisample)) continue;
        G3PlayExtent logical=g3LogicalSize(old);
        G3PlayExtent size=g3SceneTarget(_guestSize,next,logical);
        if (old.width==size.width && old.height==size.height) continue;
        if (old.parentTexture || old.mipmapLevelCount!=1) return NO;
        id<MTLTexture> replacement=[roots objectForKey:old];
        if (!replacement) {
            replacement=[self migrateSceneTexture:old to:size error:error];
            if (!replacement) return NO;
            [roots setObject:replacement forKey:old];
        }
        pending[@(i)]=replacement;
    }
    id<MTLTexture> video[16]={};
    for (unsigned i=0;i<16;i++) {
        id<MTLTexture> old=_targets[i];
        if (!old) continue;
        if (g3SameSize(next,_guestSize)) {
            video[i]=_scanoutTargets[i];
            continue;
        }
        video[i]=[self migrateSceneTexture:old to:next error:error];
        if (!video[i]) return NO;
    }
    if (![self drain:error]) return NO;
    for (unsigned i=0;i<16;i++) {
        // At native size the game writes the logical texture directly.
        // Revoke the completed resolve before installing any new writer.
        G3ScanoutWrites *writes=[G3ScanoutWrites forTexture:_scanoutTargets[i]];
        if (writes && ![writes invalidate]) return NO;
        _targets[i]=video[i];
    }
    for (NSNumber *slot in pending) {
        uintptr_t address;
        uint32_t i=slot.unsignedIntValue;
        memcpy(&address,_surfaceMap.keys+(size_t)i*sizeof(address),sizeof(address));
        g3SurfaceMapReplaceSlot(&_surfaceMap,i,pending[slot]);
        [self invalidateColorResolveAt:address];
    }
    _depthResolve.source=nil;
    _depthPlane=nil;
    _maskPlane=nil;
    _scene=next;
    atomic_store(&_publishedScene,g3PackScene(next));
    g3RenderLog("Metal 4 scene %ux%u logical %ux%u migrated=%lu",next.width,next.height,
        _guestSize.width,_guestSize.height,(unsigned long)pending.count);
    return YES;
}
