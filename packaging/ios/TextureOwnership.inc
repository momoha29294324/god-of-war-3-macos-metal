// SPDX-License-Identifier: GPL-2.0-or-later
// Shared production Screen methods. The Metal 4 owner fixture compiles these
// exact methods with real Replay and controlled physical guest mappings.
- (void)invalidateColorResolveAt:(uintptr_t)address {
    NSNumber *key=@(address);
    [_resolved removeObjectForKey:key];
    [_resolvedSources removeObjectForKey:key];
    [_resolvedEpochs removeObjectForKey:key];
}

// A completed tiled transfer can reuse either a 1x or an MSAA target.
// A stale direct view shadows the new guest rows just like a stale resolve.
// Keep live owners and pending writes even if the address matches.
- (void)retireTransferredColor:(uintptr_t)address {
    id<MTLTexture> prior=G3_SURFACE_GET(address);
    if (!prior || !g3BGRAColor(prior.pixelFormat)) return;
    G3DepthOwnerState state;
    if ([_replay valid:@(address) depthOwner:&state] || state!=G3DepthOwnerInvalidated) return;
    [self invalidateColorResolveAt:address];
    g3SetTwoSamples(&_twoSampleSurfaces,address,false);
    G3_SURFACE_REMOVE(address);
    [_replay forget:@(address)];
}

- (BOOL)installAdaptiveSurface:(id<MTLTexture>)texture address:(uintptr_t)address bytes:(NSUInteger)extent
                       upgradeable:(BOOL)upgradeable {
    if (!texture) return NO;
    // Fresh storage is prepared privately. Neither the render lookup nor
    // its derived records change until the physical index accepts the owner.
    G3TextureContent *content=upgradeable ? [G3TextureContent new] : nil;
    if (content)
        objc_setAssociatedObject(texture,&g3TextureContentTag,content,OBJC_ASSOCIATION_RETAIN_NONATOMIC);
    if (![_replay registerTextureTarget:address bytes:extent owner:content]) return NO;
    G3_SURFACE_PUT(address,texture);
    [self invalidateColorResolveAt:address];
    return YES;
}

// Store completion is independent of the optional view-upgrade feature.
// A video slot has its own lifetime and does not own a guest surface entry.
- (void)noteColorWrite:(id<MTLTexture>)texture address:(uintptr_t)address {
    if (!texture || !address) return;
    [self invalidateColorResolveAt:address];
    G3TextureContent *content=g3TextureContent(texture);
    if (content) ++content->epoch;
    [_replay storedTextureTarget:address owner:content];
}
- (BOOL)validColorSource:(id<MTLTexture>)source address:(uintptr_t)address status:(G3ColorStatus *)status {
    if (status) *status=(G3ColorStatus){G3DepthOwnerUnregistered,G3ColorOwnerMismatch};
    if (!source) return NO;
    unsigned slot=gow3_ios_slot(address);
    if (slot<16) {
        if (source!=_targets[slot]) return NO;
        if (status) *status=(G3ColorStatus){G3DepthOwnerValid,G3ColorNoWrite};
        return YES;
    }
    id<MTLTexture> entry=G3_SURFACE_GET(address);
    BOOL valid=entry && (entry==source || g3TextureRoot(entry)==g3TextureRoot(source)) &&
        [_replay validTextureTarget:address owner:g3TextureContent(source) status:status];
#if G3_PLAY_ASPECT
    if (!valid) _traceRejectedColor=YES;
#endif
    return valid;
}
- (BOOL)validColorSource:(id<MTLTexture>)source address:(uintptr_t)address {
    return [self validColorSource:source address:address status:NULL];
}
- (BOOL)validColorResolve:(NSNumber *)key source:(id<MTLTexture>)source {
    if (_textureUsageMode!=G3TextureAdaptive || !g3TextureContent(source)) return YES;
    G3TextureContent *content=g3TextureContent(source);
    return [_resolvedSources objectForKey:key]==source && _resolvedEpochs[key].unsignedLongLongValue==content->epoch &&
        [self validColorSource:source address:key.unsignedLongLongValue];
}
- (BOOL)resolvedInputValid:(uintptr_t)address {
    if (_textureUsageMode!=G3TextureAdaptive) return YES;
    unsigned slot=gow3_ios_slot(address);
    id<MTLTexture> source=slot<16 ? _targets[slot] : G3_SURFACE_GET(address);
    return source && [self validColorResolve:@(address) source:source];
}

- (id<MTLTexture>)adaptiveUpgradeView:(id<MTLTexture>)value address:(uintptr_t)address format:(MTLPixelFormat)format
                               swizzle:(BOOL)swizzle {
    id<MTLTexture> old=g3TextureRoot(value);
    G3TextureTargetStamp first,owner;
    if (!g3TextureContent(old) || !g3TextureUpgradeEligible(old) ||
        !g3TextureKnownUsageView(old.pixelFormat,format) ||
        ![_replay textureTargetStamp:&first address:address])
        return nil;
    // Land already recorded writes before freezing the generations. Closing
    // the old pass can advance lastWrite; that is the required producer, not
    // a competing mapping or invalidation. The copy follows it on this queue.
    NSError *endError=nil;
    if (![self finishGeometry:G3Hazard error:&endError] ||
        g3TextureRoot(G3_SURFACE_GET(address))!=old ||
        ![_replay textureTargetStamp:&owner address:address] ||
        first.lo!=owner.lo || first.hi!=owner.hi || first.map!=owner.map || first.content!=owner.content)
        return nil;
    NSMutableArray<id<MTLTexture>> *aliases=[NSMutableArray array];
    NSMutableArray<NSNumber *> *keys=[NSMutableArray array];
    NSMutableArray<NSNumber *> *slots=[NSMutableArray array];
    // Only run on an actual new usage, not on a draw or normal view hit.
    // Snapshot all names sharing the actual root (never alias by VA alone).
    for (uint32_t i=0;i<_surfaceMap.cap;++i) {
        id<MTLTexture> entry=(__bridge id)_surfaceMap.vals[i];
        if (!entry || g3TextureRoot(entry)!=old) continue;
        uintptr_t key;
        memcpy(&key,_surfaceMap.keys+(size_t)i*sizeof(key),sizeof(key));
        G3TextureTargetStamp stamp;
        if (![_replay textureTargetStamp:&stamp address:key] || memcmp(&owner,&stamp,sizeof(stamp)))
            return nil;
        [aliases addObject:entry];
        [keys addObject:@(key)];
        [slots addObject:@(i)];
    }
    if (![keys containsObject:@(address)]) return nil;
    const void *const slotsBase=_surfaceMap.vals;
    // Fail closed on unknown content or concurrent physical mapping changes.
    // Partial overlaps keep existing region invalidation, not a shared-root rename.
    return g3TextureUpgradeView(value,format,aliases,^id<MTLTexture>(MTLTextureDescriptor *d) {
        return [self->_device newTextureWithDescriptor:d];
    },^id<MTLTexture>(id<MTLTexture> t,MTLPixelFormat f) {
        return swizzle ? g3BGR(t,f) : t.pixelFormat==f ? t : [t newTextureViewWithPixelFormat:f];
    },^BOOL {
        if (self->_surfaceMap.vals!=slotsBase) return NO;
        for (NSUInteger i=0;i<keys.count;++i) {
            uintptr_t key=keys[i].unsignedLongLongValue,actualKey;
            uint32_t slot=slots[i].unsignedIntValue;
            memcpy(&actualKey,self->_surfaceMap.keys+(size_t)slot*sizeof(key),sizeof(actualKey));
            G3TextureTargetStamp stamp;
            if (actualKey!=key || (__bridge id)self->_surfaceMap.vals[slot]!=aliases[i] ||
                ![self->_replay textureTargetStamp:&stamp address:key] || memcmp(&owner,&stamp,sizeof(stamp))) return NO;
        }
        return keys.count!=0;
    },^BOOL (id<MTLTexture> before,id<MTLTexture> after,NSArray *pins) {
        NSError *error=nil;
        if (![self->_replay begin:&error]) return NO;
        id<MTL4CommandBuffer> cmds=self->_replay.commands;
        id<MTLResidencySet> residency=self->_replay.residency;
        g3TagScene(after,g3LogicalSize(before));
        objc_setAssociatedObject(after,&g3TextureContentTag,g3TextureContent(before),OBJC_ASSOCIATION_RETAIN_NONATOMIC);
        if (!g3TextureCopyUsageUpgrade(cmds,residency,before,after)) return NO;
        // Even an aborted publication has encoded a copy. This flight keeps
        // both generations and all views alive through actual GPU completion.
        [self->_replay encoded:[pins arrayByAddingObjectsFromArray:@[cmds,residency]]];
        return YES;
    },^(id<MTLTexture> root,NSArray *next) {
        // Single existing owner thread. No external callback, mapping change,
        // resource allocation or detection of new aliases inside publication.
        for (NSUInteger i=0;i<keys.count;++i) {
            g3SurfaceMapReplaceSlot(&self->_surfaceMap,slots[i].unsignedIntValue,next[i]);
            [self invalidateColorResolveAt:keys[i].unsignedLongLongValue];
        }
        ++self->_textureUpgrades;
        self->_textureUpgradeAliases+=keys.count;
        self->_textureUpgradeBytes+=root.width*root.height*4; // production root is one 2D plane
    });
}

- (id<MTLTexture>)colorView:(id<MTLTexture>)texture address:(uintptr_t)address
                    format:(MTLPixelFormat)format swizzle:(BOOL)swizzle {
    if (!texture) return nil;
    if (![self validColorSource:texture address:address]) return nil;
    if (_textureUsageMode==G3TextureAdaptive && g3TextureContent(texture)) {
        id<MTLTexture> root=g3TextureRoot(texture);
        if (tex_need_pfv(root.pixelFormat,format) && !(root.usage&MTLTextureUsagePixelFormatView)) {
            id<MTLTexture> view=[self adaptiveUpgradeView:texture address:address format:format swizzle:swizzle];
            if (!view) ++_textureUpgradeRejected;
            return view;
        }
    }
    return swizzle ? g3PassBGR(_pass,texture,format) : texture.pixelFormat==format ? texture :
        [texture newTextureViewWithPixelFormat:format];
}

- (id<MTLTexture>)exposureView:(id<MTLTexture>)source address:(uintptr_t)address
                         width:(unsigned)width height:(unsigned)height {
    if (source.pixelFormat!=MTLPixelFormatRG16Float || source.textureType!=MTLTextureType2D ||
        !g3Matches(source,width,height) || source.sampleCount!=1 ||
        ![self validColorSource:source address:address]) return nil;
    return [source newTextureViewWithPixelFormat:MTLPixelFormatRG16Float textureType:MTLTextureType2D
                     levels:NSMakeRange(0,1) slices:NSMakeRange(0,1)
                    swizzle:MTLTextureSwizzleChannelsMake(MTLTextureSwizzleGreen,MTLTextureSwizzleRed,
                                                         MTLTextureSwizzleZero,MTLTextureSwizzleOne)];
}

// Reclaim only idle mappings and sampled images past their last GPU reader.
// Never recycle a render target, change its format or reduce its sample count.
- (id<MTLTexture>)newRenderTexture:(MTLTextureDescriptor *)desc {
    id<MTLTexture> texture=[_device newTextureWithDescriptor:desc];
    if (texture) return texture;
    long long available=g3ProcessHeadroom();
    int64_t windows=[_replay reclaimIdleWindows];
    if (windows<0) {
        g3RenderLog("gnm-render-window-index-failed");
        return nil;
    }
    uint64_t reclaimed=[_replay reclaimSampledTextures];
    if (windows || reclaimed) texture=[_device newTextureWithDescriptor:desc];
    g3RenderLog("gnm-render-allocation size=%lux%lu format=%lu samples=%lu storage=%lu windowBytes=%lld evictedBytes=%llu availableBytes=%lld recovered=%d",
                (unsigned long)desc.width,(unsigned long)desc.height,(unsigned long)desc.pixelFormat,
                (unsigned long)desc.sampleCount,(unsigned long)desc.storageMode,(long long)windows,
                (unsigned long long)reclaimed,available,texture!=nil);
    return texture;
}

- (id<MTLTexture>)newUniformColor:(uint32_t)pixel target:(id<MTLTexture>)target {
    // Upload the physical scene extent, which may exceed the guest extent.
    if (!target.width || target.width>16384 || !target.height || !g3BGRAColor(target.pixelFormat)) return nil;
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:target.pixelFormat
                                                    width:target.width height:target.height mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> image=[self newRenderTexture:desc];
    if (!image) return nil;
    NSUInteger row=target.width*4, rows=MIN(target.height,65536/row);
    void *stripe=malloc(rows*row);
    if (!stripe) return nil;
    memset_pattern4(stripe,&pixel,rows*row);
    for (NSUInteger y=0;y<target.height;y+=rows)
        [image replaceRegion:MTLRegionMake2D(0,y,target.width,MIN(rows,target.height-y)) mipmapLevel:0
                   withBytes:stripe bytesPerRow:row];
    free(stripe);
    return image;
}

// The admitted 0x24a / 0xe4e10f2e descriptor selects B,G,R,A from
// guest bytes. Upload directly to BGRA sRGB, as for the uniform path.
- (id<MTLTexture>)newTiledDualColor:(const G3Draw *)draw target:(id<MTLTexture>)target
                              bytes:(size_t)length physical:(uint64_t)physical failure:(G3DualStage *)failure {
    const unsigned w=draw->width,h=draw->height,pitch=draw->tex_pitch;
    const NSUInteger width=target.width,height=target.height;
    *failure=G3DualLayout;
    if (!w || w>4096 || !h || h>4096 || pitch!=((w+127u)&~127u) ||
        length!=(size_t)pitch*((h+63u)&~63u)*8 || length>UINTPTR_MAX-draw->color_source ||
        !width || width>16384 || !height || height>16384 ||
        target.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB) return nil;
    *failure=G3DualUpload;
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:target.pixelFormat
                                                    width:width height:height mipmapped:NO];
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageShaderRead;
    id<MTLTexture> image=[self newRenderTexture:desc];
    if (!image) return nil;
    const unsigned bandBytes=pitch*64*8, bandPixels=w*64;
    const BOOL scale=width!=w || height!=h;
    unsigned *tiled=malloc(bandBytes+4*(bandPixels+(scale ? width : 0)));
    if (!tiled) return nil;
    unsigned *pixels=tiled+bandBytes/4, *columns=pixels+bandPixels;
    // Once decoded, the tiled input can hold a scaled upload. Even the
    // minimum pitch (128) holds one row at the maximum width (16384).
    const NSUInteger batchRows=MIN(64u,bandBytes/(width*sizeof(*tiled)));
    if (scale) {
        for (NSUInteger x=0;x<width;x++) columns[x]=(2*x+1)*w/(2*width);
    }
    NSUInteger destY=0;
    G3DualContent content={0};
    for (unsigned y=0;y<h;y+=64) {
        const size_t offset=(size_t)y*pitch*8;
        if (!g3ReadMappedBand(draw->color_source+offset,physical+offset,tiled,bandBytes)) {
            *failure=G3DualRead;
            free(tiled);
            return nil;
        }
        if (!g3_dual_color_band(w,h,pitch,y,tiled,bandBytes,pixels,bandPixels,&content)) {
            *failure=G3DualDetile;
            free(tiled);
            return nil;
        }
        const unsigned rows=MIN(64u,h-y);
        if (!scale) {
            [image replaceRegion:MTLRegionMake2D(0,y,w,rows) mipmapLevel:0 withBytes:pixels bytesPerRow:w*4];
            continue;
        }
        // The dual fragment reads at integer raster coordinates. Map the
        // center of each physical texel to the corresponding guest texel.
        while (destY<height) {
            const NSUInteger start=destY;
            while (destY<height && destY-start<batchRows) {
                const NSUInteger srcY=(2*destY+1)*h/(2*height);
                if (srcY>=y+rows) break;
                const unsigned *src=pixels+(srcY-y)*w;
                unsigned *dst=tiled+(destY-start)*width;
                for (NSUInteger x=0;x<width;x++) dst[x]=src[columns[x]];
                ++destY;
            }
            if (destY==start) break;
            [image replaceRegion:MTLRegionMake2D(0,start,width,destY-start)
                     mipmapLevel:0 withBytes:tiled bytesPerRow:width*4];
        }
    }
    free(tiled);
    static atomic_flag logged=ATOMIC_FLAG_INIT;
    if (!atomic_flag_test_and_set(&logged))
        g3RenderLog("metal-dual-upload draw=%ux%u pitch=%u varying=%u mixedSamples=%u",
                    w,h,pitch,content.varying,content.mixedSamples);
    return image;
}

// The dedicated post pass and the indexed composite can both sample a
// guest clear or a populated tiled image before there is a Metal producer.
// Never read through a live physical alias or an outstanding writeback.
- (id<MTLTexture>)newGuestDualColor:(const G3Draw *)draw target:(id<MTLTexture>)target
                           failure:(G3DualStage *)failure {
#if G3_INTERNAL_540_LOCAL_PROOF
    const BOOL local540=YES;
#else
    const BOOL local540=NO;
#endif
    *failure=G3DualLayout;
    size_t length=g3DualColorBytes(draw->width,draw->height,draw->tex_pitch,local540);
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_DUAL_PADDED_PROOF
    const size_t padded=g3PlayPaddedSource(draw->width,draw->height,draw->tex_pitch);
    if (padded) length=padded;
    if (draw->context && !g3PlayDualAttachments(draw->context,draw->tex_pitch,length)) return nil;
#endif
    if (!length) return nil;
    *failure=G3DualOwner;
    uint64_t physical=0;
    uint64_t epoch=[_replay dualColorBacking:draw->color_source bytes:length physical:&physical];
    if (!epoch) return nil;
    *failure=G3DualRead;
    G3DualPixel clear;
    const BOOL copied=
#if G3_PLAY_ASPECT || G3_AIR_NATIVE_DUAL_PADDED_PROOF
        (padded || draw->context) ? g3PlayDualLease(draw->address,draw->second,draw->color_source,length,&clear) :
#endif
        g3ReadDualPixel(draw->color_source,length,&clear);
    if (!copied || runtime_memory_metal_generation()!=epoch) return nil;
    *failure=G3DualUpload;
    return clear.uniform ? [self newUniformColor:clear.pixel target:target] :
        [self newTiledDualColor:draw target:target bytes:length physical:physical failure:failure];
}

#if G3_PLAY_ASPECT
- (id<MTLTexture>)indexedGuestColor:(const uint32_t *)t draw:(const G3Draw *)draw target:(id<MTLTexture>)target {
    const uint32_t *c=draw->context;
    const unsigned w=(t[2]&16383)+1,h=((t[2]>>14)&16383)+1,pitch=((t[4]>>13)&16383)+1;
    const uintptr_t source=((uintptr_t)t[0] | ((uintptr_t)(t[1]&63)<<32))<<8;
    // Only the known resolved 2D read of the two-sample sRGB scene.
    // A failed view of an existing producer must not expose stale CPU bytes.
    if (!c || !source || gow3_ios_slot(source)!=16 || (t[1]>>20)!=0x24a || t[3]!=0xe4e10f2e ||
        (t[4]&8191) || t[5] ||
        w!=draw->width || h!=draw->height || w!=_guestSize.width || h!=_guestSize.height ||
        pitch!=g3PlayPitch(w) || draw->color_samples!=1 || draw->format!=0x28e28 ||
        g3ColorWriteMask(c)!=255 || c[0x32b]!=0x28e28 || !c[0x327] ||
        !g3Matches(target,w,h) || !g3BGRAColor(target.pixelFormat)) return nil;
    if (G3_SURFACE_GET(source)) {
        G3DepthOwnerState owner;
        if ([_replay valid:@(source) depthOwner:&owner] || owner!=G3DepthOwnerRemapped) return nil;
    }
    // Binding receives the allocation, which may have a linear format
    // even when this draw uses its sRGB attachment view.
    if (target.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB) {
        target=[target newTextureViewWithPixelFormat:MTLPixelFormatBGRA8Unorm_sRGB];
        if (!target) return nil;
    }
    G3Draw dual={.address=draw->address,.second=(uintptr_t)c[0x327]<<8,.context=c,
                 .color_source=source,.width=w,.height=h,.tex_pitch=pitch};
    G3DualStage failure;
    id<MTLTexture> image=[self newGuestDualColor:&dual target:target failure:&failure];
    if (image) g3TagScene(image,(G3PlayExtent){w,h});
    else g3RenderLog("gnm-indexed-guest-color-failed stage=%u size=%ux%u pitch=%u",failure,w,h,pitch);
    return image;
}
#endif

static id<MTLTexture> g3SurfaceReject(G3SurfaceFailure *failure,G3IndexedStage stage) {
    if (failure) failure->stage=stage;
    return nil;
}

// Only these four private intermediate sizes participate. The final
// shared 1x1 stays live for ordered CPU readback.
static unsigned g3ExposureSlot(G3PlayExtent size) {
    if (size.width==640 && size.height==360) return 0;
    if (size.width==320 && size.height==270) return 1;
    if (size.width==40 && size.height==45) return 2;
    if (size.width==8 && size.height==9) return 3;
    return G3ExposureTargets;
}

- (void)detachExposure:(id<MTLTexture>)old {
    if (old.pixelFormat!=MTLPixelFormatRG16Float || old.parentTexture || old.buffer || old.heap ||
        old.storageMode!=MTLStorageModePrivate || old.textureType!=MTLTextureType2D ||
        old.sampleCount!=1 || old.mipmapLevelCount!=1 || g3TextureContent(old)) return;
    unsigned stage=g3ExposureSlot(g3LogicalSize(old));
    if (stage>=G3ExposureTargets || (stage==3 && (old.width!=8 || old.height!=9))) return;
    MTLTextureUsage usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget|MTLTextureUsagePixelFormatView;
    if (stage==3) usage|=MTLTextureUsageShaderWrite;
    if (old.usage!=usage) return;
    // A second guest name or any mapped view still owns this allocation.
    for (uint32_t i=0;i<_surfaceMap.cap;++i) {
        id<MTLTexture> t=(__bridge id)_surfaceMap.vals[i];
        if (t && g3TextureRoot(t)==old) return;
    }
    [_replay retireExposure:old stage:stage];
}

- (id<MTLTexture>)surface:(const G3Draw *)draw policy:(unsigned)policy failure:(G3SurfaceFailure *)failure {
    MTLPixelFormat format = draw->depth_samples ? MTLPixelFormatDepth32Float_Stencil8 :
        draw->format == 0x61714 ? MTLPixelFormatRG16Float :
        draw->format == 0x60710 ? MTLPixelFormatR32Float :
        draw->format == 0x28e28 ? MTLPixelFormatBGRA8Unorm_sRGB : MTLPixelFormatBGRA8Unorm;
    unsigned guest = draw->depth_samples ?: draw->color_samples;
    NSUInteger samples=hostSamples(guest,_singleSample);
    id<MTLTexture> prior=G3_SURFACE_GET(draw->address),target=prior;
    if (failure) {
        G3PlayExtent previous=g3LogicalSize(prior);
        *failure=(G3SurfaceFailure){.count=(unsigned)G3_SURFACE_COUNT,.hostSamples=(unsigned)samples,
            .width=previous.width,.height=previous.height,
            .textureWidth=(unsigned)prior.width,.textureHeight=(unsigned)prior.height,.samples=(unsigned)prior.sampleCount};
    }
    // Registration and invalidation use the same physical index on both OSes.
    if (prior) {
        BOOL valid=[self validColorSource:prior address:draw->address status:failure ? &failure->status : NULL];
        if (!valid && !(policy & (G3SurfaceDiscardStale|G3SurfaceReplace)))
            return g3SurfaceReject(failure,G3IxSurfaceOwner);
        if (!valid || (policy&G3SurfaceReplace)) target=nil;
    }
    if (_singleSample && g3HasTwoSamples(&_twoSampleSurfaces,draw->address)!=(guest==2)) target=nil;
    if (target && g3Matches(target,draw->width,draw->height) &&
        target.pixelFormat == format && target.sampleCount == samples) {
        if (_traceFetch) ++_textureReused;
        if (draw->depth_samples) _stencilAddresses[@(draw->address)] = @(draw->stencil_address);
        return target;
    }
    // Both surface and physical range maps grow on insertion. A guest
    // address count says nothing about available Metal storage. Preserve
    // the prior mapping until registration succeeds, even on a pool hit.
    if (![_device supportsTextureSampleCount:samples]) return g3SurfaceReject(failure,G3IxSurfaceUnsupportedSamples);
    G3PlayExtent logical={draw->width,draw->height},size=logical;
#if G3_PLAY_ASPECT
    size=g3SceneTarget(_guestSize,_scene,logical);
#endif
    NSUInteger extent;
    if (!g3TextureSurfaceBytes(draw->width,draw->height,guest,&extent)) return g3SurfaceReject(failure,G3IxSurfaceSize);
    unsigned stage=G3ExposureTargets;
#if G3_PLAY_ASPECT
    if (format==MTLPixelFormatRG16Float && policy==G3SurfaceDiscardStale && guest==1 &&
        !draw->context && draw->vertex_count==3 && !draw->post_blend && !draw->texture && _replay.reuseExposure)
        stage=g3ExposureSlot(logical);
#endif
    target=stage<G3ExposureTargets ? [_replay takeExposure:stage width:size.width height:size.height] : nil;
    BOOL reused=target!=nil;
    if (!target) {
        MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                            width:size.width height:size.height mipmapped:NO];
        desc.storageMode = MTLStorageModePrivate;
        desc.usage = MTLTextureUsageShaderRead | MTLTextureUsageRenderTarget;
        desc.usage |= MTLTextureUsagePixelFormatView;
#if G3_PLAY_ASPECT
        // The last two exposure targets can be produced by a single dispatch.
        // Incomplete draws can still use them as ordinary render attachments.
        if (format==MTLPixelFormatRG16Float && samples==1 &&
            ((size.width==8 && size.height==9) || (size.width==1 && size.height==1)))
            desc.usage|=MTLTextureUsageShaderWrite;
#endif
        if (format==MTLPixelFormatRG16Float && draw->width==1 && draw->height==1)
            desc.storageMode=MTLStorageModeShared;
        if (samples>1) {
            desc.textureType = MTLTextureType2DMultisample;
            desc.sampleCount = samples;
        }
        desc.usage=g3TextureUsageForSurface(_textureUsageMode,_textureApple5,desc,draw->depth_samples!=0);
        target = [self newRenderTexture:desc];
    }
    if (target) {
        if (!reused) g3TagScene(target,logical);
        BOOL minimal=!(target.usage&MTLTextureUsagePixelFormatView);
        if (_textureUsageMode==G3TextureAdaptive) {
            if (![self installAdaptiveSurface:target address:draw->address bytes:extent upgradeable:minimal])
                return g3SurfaceReject(failure,G3IxSurfaceRegistration);
        } else
        {
            if (![_replay registerTextureTarget:draw->address bytes:extent owner:nil]) return g3SurfaceReject(failure,G3IxSurfaceRegistration);
            G3_SURFACE_PUT(draw->address,target);
            [self invalidateColorResolveAt:draw->address];
        }
        if (stage<G3ExposureTargets && prior) [self detachExposure:prior];
        if (reused) {
            if (_traceFetch) ++_textureReused;
        } else if (_traceFetch || _textureUsageTrace) { ++_textureAllocated; _textureMinimal+=minimal; }
        if (!reused && _textureUsageTrace && _textureAllocated<=192)
            printf("G3 texuse alloc %lux%lu format=%lu usage=%lu storage=%lu samples=%lu parent=%d minimal=%d\n",
                   target.width,target.height,(NSUInteger)target.pixelFormat,(NSUInteger)target.usage,
                   (NSUInteger)target.storageMode,target.sampleCount,target.parentTexture!=nil,minimal);
        if (_singleSample) g3SetTwoSamples(&_twoSampleSurfaces,draw->address,guest==2);
        _stencilAddresses[@(draw->address)] = draw->depth_samples ? @(draw->stencil_address) : nil;
    } else return g3SurfaceReject(failure,G3IxSurfaceAllocation);
    return target;
}

- (id<MTLTexture>)surface:(const G3Draw *)draw policy:(unsigned)policy {
    return [self surface:draw policy:policy failure:NULL];
}

- (id<MTLTexture>)surface:(const G3Draw *)draw {
    unsigned policy=0;
    // Non-geometry color will Clear unless one of the three Load cases
    // below applies. Non-geometry depth is an explicit later depth clear.
    if (!draw->context && !draw->depth_sync && (draw->depth_samples ||
        (!draw->texture && !draw->post_blend && draw->vertex_count!=2)))
        policy=G3SurfaceDiscardStale;
    return [self surface:draw policy:policy];
}
