// SPDX-License-Identifier: GPL-2.0-or-later
// MetalFX creates ANE compiler workers synchronously. Do this on the boot
// thread before the guest starts, even when the initial mode is spatial.
- (BOOL)prepareTemporalForOutput:(CGSize)pixels error:(NSError **)error {
    if (!_displayRing || !g3SupportsUpscale(_device,G3UpscaleTemporal)) return YES;
    G3PlayExtent input=initialScene(atomic_load(&_requestedScene));
    G3UpscaleMode mode=self.upscaleMode==G3UpscaleHybrid ? G3UpscaleHybrid : G3UpscaleTemporal;
    G3PlayExtent size=g3UpscalePlan(mode,input.width,input.height,pixels.width,pixels.height).temporal;
    if (!size.width) return YES;
    g3RenderLog("metalfx-temporal prepare %ux%u -> %ux%u",input.width,input.height,size.width,size.height);
    _temporalScaler=g3TemporalScaler(_device,_compiler,input,size,error);
    g3RenderLog("metalfx-temporal prepared=%d",_temporalScaler!=nil);
    return _temporalScaler!=nil;
}

// The PM4 producer owns the scene, including the full-resolution depth
// buffer. Capture Z here before any following frame can clear or alias it.
- (void)beginTemporalScene {
    G3PlayExtent target=g3UnpackScene(atomic_load(&_outputPixels));
    _temporalActive=_displayRing && g3UpscalePlan(self.upscaleMode,_scene.width,_scene.height,
                                                 target.width,target.height).temporal.width;
    _temporalZ=nil;
    _temporalReversed=NO;
    unsigned sample=(++_sceneFrame-1)%16+1;
    _jitterX=g3Halton(sample,2);
    _jitterY=g3Halton(sample,3);
}

- (BOOL)recordTemporalSource:(id<MTLTexture>)color logical:(id<MTLTexture>)logical
                      writes:(G3ScanoutWrites *)writes error:(NSError **)error {
    G3TemporalSource *old=writes.temporal;
    if (!_temporalActive) {
        // Without a temporal scaler the display can still use every pixel of a
        // scene larger than the registered surface (see encodeDirect).
        if (self.frameGeneration && _gameMotionDepth) {
            BOOL fresh=_motionFrame==_sceneFrame;
            if (old && old->frame==_sceneFrame && (old->motion || !fresh)) return YES;
            G3TemporalSource *direct=[G3TemporalSource new];
            direct->color=color!=logical ? color : nil;
            direct->frame=_sceneFrame;
            if (fresh && ![self encodeGameMotion:direct size:(G3PlayExtent){(unsigned)color.width/g3MotionScale(),(unsigned)color.height/g3MotionScale()} error:error]) return NO;
            writes.temporal=direct;
        } else if (g3DirectScene(color,logical)) {
            if (old && old->color==color && !old->depth) return YES;
            G3TemporalSource *direct=[G3TemporalSource new];
            direct->color=color;
            writes.temporal=direct;
        } else if (old) writes.temporal=nil;
        return YES;
    }
    if (old && old->frame==_sceneFrame && (old->depth || !_temporalZ)) return YES;
    G3TemporalSource *scene=[G3TemporalSource new];
    scene->color=color!=logical ? color : nil;
    scene->frame=_sceneFrame;
    scene->projection=g3PackScene(_picture);
    if (_temporalZ) {
        id<MTLTexture> z=_temporalZ;
        if (z.width!=color.width || z.height!=color.height) return NO;
        id<MTLTexture> plane=old ? old->depth : nil;
        if (!plane || plane.width!=z.width || plane.height!=z.height)
            plane=g3FXTexture(_device,MTLPixelFormatR32Float,_scene,0);
        if (!plane || ![_replay begin:error]) return NO;
        MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
        layout.maxTextureBindCount=2;
        id<MTL4ArgumentTable> args=[_device newArgumentTableWithDescriptor:layout error:error];
        if (!args) return NO;
        [args setTexture:z.gpuResourceID atIndex:0];
        [args setTexture:plane.gpuResourceID atIndex:1];
        [_replay.residency addAllocation:z];
        [_replay.residency addAllocation:plane];
        id<MTL4ComputeCommandEncoder> enc=[_replay.commands computeCommandEncoder];
        if (!enc) return NO;
        orderedCompute(enc);
        [enc setComputePipelineState:_resolveDepthOnly];
        [enc setArgumentTable:args];
        [enc dispatchThreads:MTLSizeMake(z.width,z.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
        [enc endEncoding];
        [_replay encoded:@[z,plane,args,_resolveDepthOnly]];
        scene->depth=plane;
        scene->reversed=_temporalReversed;
        scene->jitterX=_jitterX;
        scene->jitterY=_jitterY;
    }
    writes.temporal=scene;
    return YES;
}

// Off and spatial modes: copy the scaled scene through the VideoOut color
// pass at its own size. The logical copy stays for screenshots and readback.
- (BOOL)encodeDirect:(G3TemporalSource *)scene picture:(G3Picture *)picture commands:(id<MTL4CommandBuffer>)cb
            settings:(G3VideoColor)settings view:(id<MTLTexture> *)view error:(NSError **)error {
    G3Picture *direct=&_direct[picture-_displayRing->g_pring];
    id<MTLTexture> color=scene->color;
    G3PlayExtent size={(unsigned)color.width,(unsigned)color.height};
    if (!direct->tex || direct->tex.width!=size.width || direct->tex.height!=size.height) {
        *direct=(G3Picture){0};
        direct->tex=g3FXTexture(_device,MTLPixelFormatBGRA8Unorm,size,0);
        direct->tex.label=@"GNM VideoOut scene copy";
        if (!direct->tex) return NO;
        if (picture==_displayRing->g_pring) g3RenderLog("Metal 4 direct scene %ux%u",size.width,size.height);
    }
    id<MTLTexture> source=direct->view;
    if (!source || source.parentTexture!=color) source=g3BGR(color,MTLPixelFormatBGRA8Unorm);
    if (!g3PictureBindings(direct,source,settings,error)) return NO;
    [cb useResidencySet:direct->resident];
    id<MTL4ComputeCommandEncoder> copy=[cb computeCommandEncoder];
    if (!copy) return NO;
    orderedCompute(copy);
    [copy setComputePipelineState:_gamma];
    [copy setArgumentTable:direct->args];
    [copy dispatchThreads:MTLSizeMake(size.width,size.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    [copy endEncoding];
    picture->enhanced=direct->tex;
    picture->spatialAfterTemporal=self.upscaleMode==G3UpscaleSpatial;
    *view=source;
    return YES;
}

// Advance history on the original VideoOut copy only. Display callbacks,
// framegen captures and repeated presentation of a drawable never advance it.
- (BOOL)encodeTemporal:(G3TemporalSource *)scene logical:(id<MTLTexture>)logical picture:(G3Picture *)picture
              commands:(id<MTL4CommandBuffer>)cb settings:(G3VideoColor)settings view:(id<MTLTexture> *)view error:(NSError **)error {
    id<MTLTexture> color=scene ? (scene->color ?: logical) : nil;
    G3PlayExtent output=g3UnpackScene(atomic_load(&_outputPixels));
    G3UpscalePlan plan=g3UpscalePlan(self.upscaleMode,color.width,color.height,output.width,output.height);
    G3PlayExtent size=plan.temporal;
    // A published slot cannot gain another reader after reserveWrite. A
    // delayed pair may still hold the old texture when the ring wraps. Give
    // this write fresh storage instead of waiting or overwriting its input.
    if (picture->enhancedReader) {
        picture->enhancedReader=nil;
        picture->enhanced=nil;
        _direct[picture-_displayRing->g_pring]=(G3Picture){0};
    }
    picture->scene=scene && scene->motion ? scene : nil;
    if (!size.width) {
        [_temporal detachTextures];
        _temporal=nil;
        picture->enhanced=nil;
        picture->spatialAfterTemporal=NO;
        if (scene && _gamma && g3DirectScene(scene->color,logical))
            return [self encodeDirect:scene picture:picture commands:cb settings:settings view:view error:error];
        return YES;
    }
    G3PlayExtent input={(unsigned)color.width,(unsigned)color.height};
    if (!g3TemporalMatches(_temporalScaler,input,size)) {
        g3RenderLog("metalfx-temporal resize %ux%u -> %ux%u",input.width,input.height,size.width,size.height);
        _temporal=nil;
        _temporalScaler=g3TemporalScaler(_device,_compiler,input,size,error);
        if (!_temporalScaler) return NO;
    }
    if (!_temporal) {
        _temporal=g3NewTemporal(_device,_compiler,_temporalLibrary,_temporalScaler,error);
        if (!_temporal) return NO;
        g3RenderLog("Metal 4 MetalFX temporal %ux%u -> %ux%u spatial=%d target=%ux%u depth=%d",
            input.width,input.height,size.width,size.height,plan.spatial,output.width,output.height,scene->depth!=nil);
    }
    if (!picture->enhanced || picture->enhanced.width!=size.width || picture->enhanced.height!=size.height)
        picture->enhanced=g3FXTexture(_device,_temporalScaler.outputTextureFormat,size,_temporalScaler.outputTextureUsage);
    picture->spatialAfterTemporal=plan.spatial;
    *view=g3BGR(color,MTLPixelFormatBGRA8Unorm);
    return g3TemporalEncode(_temporal,cb,scene,*view,picture->enhanced,settings,CACurrentMediaTime(),error);
}
