// SPDX-License-Identifier: GPL-2.0-or-later
// The game already draws a velocity plane for its motion blur. Remember that
// pass and its camera, then build full-size motion and depth for MetalFX.
- (void)noteGameMotion:(const G3Draw *)draw velocity:(id<MTLTexture>)velocity surface:(id<MTLTexture>)half depth:(id<MTLTexture>)depth {
    memcpy(_motionConstants,draw->depth_params,sizeof(_motionConstants));
    _motionVelocity=velocity;
    _motionDepth=depth;
    _motionHalf=half;
    _motionFrame=_sceneFrame;
}

// The interpolator takes motion and depth smaller than the picture.
static unsigned g3MotionScale(void) {
    static unsigned scale;
    if (!scale) { const char *s=getenv("G3_FRAMEGEN_INPUT"); scale=s && !strcmp(s,"full") ? 1 : 2; }
    return scale;
}

static simd_float4 g3Column(const float *c) { return simd_make_float4(c[0],c[1],c[2],c[3]); }
static simd_float3 g3Unproject(const float *c,float x,float y,float z) {
    simd_float4 w=g3Column(c+4)*x+g3Column(c+8)*y+
                  g3Column(c+12)*(2*z-1)+g3Column(c+16);
    return w.xyz/w.w;
}

- (BOOL)encodeGameMotion:(G3TemporalSource *)scene size:(G3PlayExtent)size error:(NSError **)error {
    id<MTLTexture> velocity=_motionVelocity,z=_motionDepth;
    if (_motionFrame!=_sceneFrame || !velocity || !z || !_motionHalf || _motionHalf.sampleCount!=1 || velocity.sampleCount!=1 || z.sampleCount!=1) return YES;
    const float *c=_motionConstants;
    simd_float3 top=simd_normalize(g3Unproject(c,0,1,.9f)-g3Unproject(c,0,1,.1f));
    simd_float3 low=simd_normalize(g3Unproject(c,0,-1,.9f)-g3Unproject(c,0,-1,.1f));
    float fov=acosf(simd_clamp(simd_dot(top,low),-1.f,1.f))*180/(float)M_PI;
    if (!isfinite(fov) || fov<5 || fov>170 || !(_motionNear>0) || !(_motionFar>_motionNear)) return YES;
    // A big jump of the picture corners is a camera cut.
    unsigned jumps=0;
    for (unsigned i=0;i<4;++i) {
        float x=i&1 ? .5f : -.5f,y=i&2 ? .5f : -.5f;
        simd_float3 w=g3Unproject(c,x,y,.99f);
        simd_float4 p=g3Column(c+20)*w.x+g3Column(c+24)*w.y+g3Column(c+28)*w.z+g3Column(c+32);
        jumps+=!(p.w>0) || simd_distance(p.xy/p.w,simd_make_float2(x,y))>.6f;
    }
    scene->cut=jumps>=2;
    unsigned index=_motionNext++%G3MotionRing;
    if (_motionOut[index].width!=size.width || _motionOut[index].height!=size.height) {
        _motionOut[index]=g3FXTexture(_device,MTLPixelFormatRG16Float,size,0);
        _depthOut[index]=g3FXTexture(_device,MTLPixelFormatR32Float,size,0);
        _motionBuffer[index]=[_device newBufferWithLength:sizeof(_motionConstants) options:MTLResourceStorageModeShared];
    }
    BOOL plane=z.pixelFormat==MTLPixelFormatR32Float;
    id<MTLComputePipelineState> pipeline=plane ? _gameMotionColor : _gameMotionDepth;
    if (!_motionOut[index] || !_depthOut[index] || !_motionBuffer[index].contents || !pipeline || ![_replay begin:error]) return NO;
    memcpy(_motionBuffer[index].contents,c,sizeof(_motionConstants));
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount=5;
    layout.maxBufferBindCount=1;
    id<MTL4ArgumentTable> args=[_device newArgumentTableWithDescriptor:layout error:error];
    if (!args) return NO;
    NSArray<id<MTLTexture>> *textures=@[z,velocity,_motionOut[index],_depthOut[index],_motionHalf];
    for (unsigned i=0;i<5;++i) {
        [args setTexture:textures[i].gpuResourceID atIndex:i];
        [_replay.residency addAllocation:textures[i].parentTexture ?: textures[i]];
    }
    [args setAddress:_motionBuffer[index].gpuAddress atIndex:0];
    [_replay.residency addAllocation:_motionBuffer[index]];
    id<MTL4ComputeCommandEncoder> enc=[_replay.commands computeCommandEncoder];
    if (!enc) return NO;
    orderedCompute(enc);
    [enc setComputePipelineState:pipeline];
    [enc setArgumentTable:args];
    [enc dispatchThreads:MTLSizeMake(size.width,size.height,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    [enc endEncoding];
    [_replay encoded:[textures arrayByAddingObjectsFromArray:@[args,_motionBuffer[index],pipeline]]];
    scene->motion=_motionOut[index];
    scene->motionDepth=_depthOut[index];
    scene->nearPlane=_motionNear; scene->farPlane=_motionFar; scene->fov=fov;
    if (!_motionLogged) {
        _motionLogged=YES;
        g3RenderLog("game motion velocity=%lux%lu depth=%lux%lu format=%lu near=%.3f far=%.1f fov=%.1f",(unsigned long)velocity.width,
            (unsigned long)velocity.height,(unsigned long)z.width,(unsigned long)z.height,(unsigned long)z.pixelFormat,_motionNear,_motionFar,fov);
    }
    return YES;
}
