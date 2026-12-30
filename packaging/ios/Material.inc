// SPDX-License-Identifier: GPL-2.0-or-later
// GCN T# and sampler descriptors. Index cached texture data by the complete
// descriptor. Framebuffer views stay live in the surface table instead.
#include "MaterialCache.h"
#include "MaterialGpuDetile.inc"
- (id<MTLTexture>)resolveColor:(id<MTLTexture>)source address:(uintptr_t)address format:(MTLPixelFormat)format {
    if (source.sampleCount<=1) return nil;
    NSNumber *key=@(address);
    id<MTLTexture> resolved=_resolved[key];
    if (![self validColorSource:source address:address]) return nil;
    if (resolved && ![self validColorResolve:key source:source]) resolved=nil;
    if (resolved && resolved.pixelFormat==format) return resolved;
    id<MTLTexture> view=[self colorView:source address:address format:format swizzle:NO];
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                            width:source.width height:source.height mipmapped:NO];
    desc.storageMode=MTLStorageModePrivate;
    desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageRenderTarget;
    resolved=[self newRenderTexture:desc];
    NSError *error=nil;
    id<MTLResidencySet> set=_replay.residency;
    id<MTL4CommandBuffer> commands=_replay.commands;
    if (!set || !commands || !resolved || !view) return nil;
    [set addAllocation:source];
    [set addAllocation:resolved];
    MTL4RenderPassDescriptor *pass=[MTL4RenderPassDescriptor new];
    pass.colorAttachments[0].texture=view;
    pass.colorAttachments[0].loadAction=MTLLoadActionLoad;
    pass.colorAttachments[0].storeAction=MTLStoreActionStoreAndMultisampleResolve;
    pass.colorAttachments[0].resolveTexture=resolved;
    id<MTL4RenderCommandEncoder> encoder=[commands renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return nil;
    orderedRender(encoder);
    g3ProfileStart(encoder,'R',pass);
    g3ProfileEnd(encoder,0,'R');
    [encoder endEncoding];
    [_replay encoded:@[commands,set,source,view,resolved]];
    g3TagScene(resolved,g3LogicalSize(source));
    _resolved[key]=resolved;
    if (_textureUsageMode==G3TextureAdaptive) {
        G3TextureContent *content=g3TextureContent(source);
        if (content) {
            [_resolvedSources setObject:source forKey:key];
            _resolvedEpochs[key]=@(content->epoch);
        }
    }
    return resolved;
}

- (id<MTLTexture>)readableCopy:(id<MTLTexture>)source {
    G3PlayExtent logical=g3LogicalSize(source.parentTexture ?: source);
    id<MTLTexture> copy=[_replay feedbackTextureFor:source logicalSize:g3PackScene(logical)];
    id<MTL4CommandBuffer> commands=_replay.commands;
    NSError *err=nil;
    id<MTLResidencySet> set=_replay.residency;
    if (!copy || !commands || !set || source.sampleCount!=1) return nil;
    [set addAllocation:source.parentTexture ?: source];
    [set addAllocation:copy];
    id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];
    if (!encoder) return nil;
    orderedCompute(encoder);
    g3ProfileStart(encoder,'B',nil);
    G3_GRAPH(g3GraphImage("copy",0,source); g3GraphImage("write",0,copy));
    [encoder copyFromTexture:source toTexture:copy];
    g3ProfileEnd(encoder,0,'B');
    [encoder endEncoding];
    [_replay encoded:@[source,copy,commands,set]];
    g3TagScene(copy,logical);
    return copy;
}

- (id<MTLTexture>)groupMaterial:(NSData *)key descriptor:(const uint32_t *)t {
    uintptr_t address=((uintptr_t)t[0] | ((uintptr_t)(t[1]&63)<<32))<<8;
    if (gow3_ios_slot(address)<16 || G3_SURFACE_GET(address)) return nil;
    return [_replay sampled:key];
}

- (id<MTLTexture>)material:(const uint32_t *)t {
    return [self material:t multisample:NO reduce:NO];
}

static MTLTextureSwizzleChannels g3MaterialChannels(uint32_t word) {
    static const MTLTextureSwizzle channels[]={MTLTextureSwizzleZero,MTLTextureSwizzleOne,
        MTLTextureSwizzleZero,MTLTextureSwizzleZero,MTLTextureSwizzleRed,MTLTextureSwizzleGreen,
        MTLTextureSwizzleBlue,MTLTextureSwizzleAlpha};
    return MTLTextureSwizzleChannelsMake(channels[word&7],channels[(word>>3)&7],
                                         channels[(word>>6)&7],channels[(word>>9)&7]);
}

- (id<MTLTexture>)material:(const uint32_t *)t multisample:(BOOL)multisample reduce:(BOOL)reduce {
    uintptr_t address=((uintptr_t)t[0] | ((uintptr_t)(t[1]&63)<<32))<<8;
    unsigned w=(t[2]&16383)+1,h=((t[2]>>14)&16383)+1,pitch=((t[4]>>13)&16383)+1;
    unsigned fmt=(t[1]>>20)&63,num=(t[1]>>26)&15,tile=(t[3]>>20)&31;
    if ((t[3]>>28)==10 && tile==8 && fmt==10 && num==0 && (t[3]&0xfffff)==0xfac) {
        // Linear volume texture used by the scene color grading pass.
        unsigned depth=(t[4]&8191)+1;
        if (pitch<w || pitch>512 || h>512 || depth>512) return nil;
        unsigned row=g3_padded_extent(pitch,t[3])*4;
        unsigned slice=row*g3_padded_extent(h,t[3]);
        size_t size=(size_t)slice*depth;
        if (size>64u*1024*1024) return nil;
        NSMutableData *lut=[NSMutableData dataWithLength:size];
        if (!g3Read(address,lut.mutableBytes,size)) return nil;
        MTLTextureDescriptor *d=[MTLTextureDescriptor new];
        d.textureType=MTLTextureType3D;
        d.pixelFormat=MTLPixelFormatRGBA8Unorm;
        d.width=w; d.height=h; d.depth=depth;
        d.storageMode=MTLStorageModeShared;
        d.usage=MTLTextureUsageShaderRead;
        id<MTLTexture> volume=[_device newTextureWithDescriptor:d];
        [volume replaceRegion:MTLRegionMake3D(0,0,0,w,h,depth) mipmapLevel:0 slice:0
                    withBytes:lut.bytes bytesPerRow:row bytesPerImage:slice];
        return volume;
    }
    if ((t[3]>>28)==10 && fmt==12 && num==7 && (t[3]&4095)==0x977) {
        id<MTLTexture> volume=G3_SURFACE_GET(address);
        if (volume.textureType!=MTLTextureType3D || volume.width!=w || volume.height!=h ||
            volume.depth!=(t[4]&8191)+1) return nil;
        return g3PassVolumeABGR(_pass,volume);
    }
    if (!address || pitch<w || pitch>8192 || h>8192 || (t[3]>>28!=9 && t[3]>>28!=11 && t[3]>>28!=13 && t[3]>>28!=14) || ((t[3]>>12)&15)) return nil;
    unsigned slot=gow3_ios_slot(address);
    id<MTLTexture> surface=slot<16 ? _targets[slot] : G3_SURFACE_GET(address);
    // An alias or a late shader variant can still reference the pending
    // attachment. Materialize the clear before any resolve or feedback copy.
    if (_pendingDepth && surface && g3TextureRoot(surface)==g3TextureRoot(_pendingDepth) &&
        ![self landClear:NULL]) return nil;
    // Same exact layout and G/R/0/1 mapping as the specialized exposure
    // pass. This is a view of the live producer, not a CPU texture upload.
    if (t[1]>>20==0x1c5 && t[3]==0x94e00225) {
        return multisample || slot!=16 ? nil : [self exposureView:surface address:address width:w height:h];
    }
    if (surface && g3Matches(surface,w,h) && surface.sampleCount==2 && fmt==4 && num==7) {
        if (multisample && t[3]>>28==14 && ((t[3]>>16)&15)==1 &&
            surface.textureType==MTLTextureType2DMultisample &&
            surface.pixelFormat==MTLPixelFormatDepth32Float_Stencil8 && [_replay valid:@(address)])
            return surface;
        G3Draw depth={.input_z=address,.tex_width=w,.tex_height=h};
        NSError *error=nil;
        if (![self resolveDepth:&depth error:&error]) return nil;
        return _depthPlane;
    }
    if (surface && g3Matches(surface,w,h) && surface.sampleCount>1 && fmt==10) {
        // resolveColor has checked the original owner. Its single-sample
        // derivative is not itself the owner at this guest address.
        MTLPixelFormat view=num==9 ? MTLPixelFormatBGRA8Unorm_sRGB : MTLPixelFormatBGRA8Unorm;
        // A texture2d_ms input addresses individual samples. Retain the
        // original multisample owner and its component mapping in this case.
        if (multisample && surface.textureType==MTLTextureType2DMultisample &&
            t[3]>>28==14 && surface.sampleCount==(1u<<((t[3]>>16)&15)))
            return [self colorView:surface address:address format:view swizzle:(t[3]&4095)==0xf2e];
        id<MTLTexture> resolved=[self resolveColor:surface address:address format:view];
        return (t[3]&4095)==0xf2e ? g3PassBGR(_pass,resolved,view) : resolved;
    }
    if (surface && g3Matches(surface,w,h) && surface.sampleCount==1) {
        if (fmt==4 && num==7 && (surface.pixelFormat==MTLPixelFormatR32Float ||
                                  surface.pixelFormat==MTLPixelFormatDepth32Float_Stencil8))
            return slot<16 || [_replay valid:@(address)] ? surface : nil;
        if (surface.textureType==MTLTextureTypeCube && fmt==10)
            return g3PassCubeArray(_pass,surface);
    }
    if (surface && g3Matches(surface,w,h) && surface.sampleCount==1 && fmt==10) {
        MTLPixelFormat view=num==9 ? MTLPixelFormatBGRA8Unorm_sRGB : MTLPixelFormatBGRA8Unorm;
        if (surface.pixelFormat!=MTLPixelFormatBGRA8Unorm && surface.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB) return nil;
        return [self colorView:surface address:address format:view swizzle:(t[3]&4095)==0xf2e];
    }
    if (tile==8 && (t[3]>>28)==9 && (((fmt==1 || fmt==3) && num==0) ||
        (fmt==10 && (num==0 || num==9) && !(t[3]&0xff000)))) {
        // Linear decoder planes and single-level RGBA8 images can be
        // rewritten in place. Read the current rows, including guest pitch.
        unsigned channels=fmt==10 ? 4 : fmt==3 ? 2 : 1;
        unsigned row=g3_padded_extent(pitch,t[3])*channels;
        NSUInteger length=(NSUInteger)row*h;
        if (length>32u*1024*1024) return nil;
        if (fmt==10 && ![_replay backingCurrent:address bytes:length]) return nil;
        NSMutableData *bytes=[NSMutableData dataWithLength:length];
        if (!g3Read(address,bytes.mutableBytes,length)) return nil;
        MTLPixelFormat format=channels==4 ? (num==9 ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm) :
            channels==2 ? MTLPixelFormatRG8Unorm : MTLPixelFormatR8Unorm;
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:w height:h mipmapped:NO];
        d.storageMode=MTLStorageModeShared;
        d.usage=MTLTextureUsageShaderRead;
        if (channels==1) d.swizzle=MTLTextureSwizzleChannelsMake(MTLTextureSwizzleRed, MTLTextureSwizzleRed,
                                                                 MTLTextureSwizzleRed, MTLTextureSwizzleRed);
        if (channels==4) d.swizzle=g3MaterialChannels(t[3]);
        id<MTLTexture> plane=[_device newTextureWithDescriptor:d];
        [plane replaceRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0 withBytes:bytes.bytes bytesPerRow:row];
        return plane;
    }
    BOOL tiled2D=(tile==10 || tile==14) && (t[3]>>28)==9 && fmt==10 && !(t[3]&0xff000);
    if ((!tiled2D && tile!=13) || (num!=0 && num!=9)) return nil;
    // Intern only descriptors. The renderer's physical cache owns the
    // actual image, its current mapping generation and the write aliases.
    NSData *key=g3MaterialKey(&_materialKeys,t);
    if (!key) return nil;
    BOOL hadObject=NO;
    const BOOL reduced=reduce && !multisample && slot==16 && !surface && g3ReducibleBC(t);
    // Reject a smaller mip chain before recording a GPU read. A completed
    // reduced allocation must remain reclaimable during promotion.
    NSUInteger requiredWidth=!reduced && g3ReducibleBC(t) ? w : 0;
    const BOOL tiledColor=tiled2D && tile==14;
    id<MTLTexture> image=[_replay sampled:key requiredWidth:requiredWidth wasTracked:&hadObject
                               matchTiled:tiledColor ? runtime_memory_metal_matches : NULL];
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    BOOL phaseMeasure=g3PhaseActive();
    if (phaseMeasure) g3PhaseMaterialMiss(t,runtime_memory_metal_generation(),hadObject,image!=nil);
    uint64_t phasePayload=0;
#endif
    static _Thread_local uint64_t hits,misses,eligible,reasons[7],cpuNS,cpuBytes,gpuBytes,repeatBytes;
    if (_ps4DetileStats) {
        hits+=image!=nil; misses+=image==nil;
        if (hits+misses==4096) {
            fprintf(stderr,"g3-detile binds=4096 hits=%llu misses=%llu eligible=%llu gpu=%llu pass=%llu no_command=%llu pso=%llu staging=%llu encoder=%llu off=%llu cpu_ns=%llu cpu_bytes=%llu gpu_bytes=%llu stale_reupload_bytes=%llu\n",
            (unsigned long long)hits,(unsigned long long)misses,(unsigned long long)eligible,
            (unsigned long long)reasons[0],(unsigned long long)reasons[1],(unsigned long long)reasons[2],
            (unsigned long long)reasons[3],(unsigned long long)reasons[4],(unsigned long long)reasons[5],
            (unsigned long long)reasons[6],(unsigned long long)cpuNS,(unsigned long long)cpuBytes,
            (unsigned long long)gpuBytes,(unsigned long long)repeatBytes);
            hits=misses=eligible=cpuNS=cpuBytes=gpuBytes=repeatBytes=0; memset(reasons,0,sizeof reasons);
        }
    }
    if (image) return image;
    const uint64_t readEpoch=runtime_memory_metal_generation();
    NSData *snapshot=nil;
    uintptr_t begin=address;
    BOOL srgb=num==9;
    unsigned bytes,block=1;
    MTLPixelFormat format;
    switch (fmt) {
        case 1: bytes=1; format=MTLPixelFormatR8Unorm; break;
        case 3: bytes=2; format=MTLPixelFormatRG8Unorm; break;
        case 10: bytes=4; format=srgb ? MTLPixelFormatRGBA8Unorm_sRGB : MTLPixelFormatRGBA8Unorm; break;
        case 35: bytes=8; block=4; format=srgb ? MTLPixelFormatBC1_RGBA_sRGB : MTLPixelFormatBC1_RGBA; break;
        case 36: bytes=16; block=4; format=srgb ? MTLPixelFormatBC2_RGBA_sRGB : MTLPixelFormatBC2_RGBA; break;
        case 37: bytes=16; block=4; format=srgb ? MTLPixelFormatBC3_RGBA_sRGB : MTLPixelFormatBC3_RGBA; break;
        case 38: bytes=8; block=4; format=MTLPixelFormatBC4_RUnorm; break;
        case 39: bytes=16; block=4; format=MTLPixelFormatBC5_RGUnorm; break;
        case 41: bytes=16; block=4; format=srgb ? MTLPixelFormatBC7_RGBAUnorm_sRGB : MTLPixelFormatBC7_RGBAUnorm; break;
        default: return nil;
    }
    if (block==4 && !_device.supportsBCTextureCompression) return nil;
    unsigned mips=1+((t[3]>>16)&15);
    if (mips>32-__builtin_clz(w|h)) return nil;
    // Use one guest layout for full and reduced uploads, including the
    // original POW2PAD dimensions and the 256-byte alignment of thin slices.
    G3ThinLayout layout;
    size_t perLayer=0;
    if (tile==13) {
        perLayer=g3_thin_layout(pitch,h,bytes,block==4,mips,(t[3]>>25)&1,&layout);
        if (!perLayer) return nil;
    }
    if (reduced) {
        // Advance by the complete padded BC mip, keeping the original
        // address for physical alias tracking and invalidation.
        size_t skip=layout.level[0].sliceBytes;
        if (skip>64u*1024*1024 || skip>UINTPTR_MAX-address) return nil;
        address+=skip;
        perLayer-=skip;
        w>>=1; h>>=1;
        --mips;
    }
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:w height:h mipmapped:mips>1];
    unsigned layers=g3MaterialLayers(t);
    if (layers>64) return nil;
    const unsigned storedLayers=g3_padded_extent(layers,t[3]);
    if (layers>1) {
        desc.textureType=MTLTextureType2DArray;
        desc.arrayLength=layers;
    }
    desc.mipmapLevelCount=mips;
    desc.storageMode=MTLStorageModeShared;
    desc.usage=MTLTextureUsageShaderRead;
    desc.swizzle=g3MaterialChannels(t[3]);
    image=[_device newTextureWithDescriptor:desc];
    if (!image) {
        // Reuse a retired BC allocation in place if possible. Releasing
        // other textures alone need not make a contiguous allocation fit.
        NSUInteger before=_device.currentAllocatedSize;
        long long available=g3ProcessHeadroom();
        NSUInteger scratchBytes=_materialScratch.length;
        _materialScratch=nil;
        int64_t windows=[_replay reclaimIdleWindows];
        if (windows<0) {
            g3RenderLog("gnm-material-window-index-failed");
            return nil;
        }
        if (block==4) image=[_replay takeCompletedTexture:desc];
        BOOL reused=image!=nil;
        uint64_t reclaimed=reused ? 0 : [_replay reclaimSampledTextures];
        if (!reused && (windows || reclaimed || scratchBytes)) image=[_device newTextureWithDescriptor:desc];
        g3RenderLog("gnm-material-allocation size=%ux%u format=%u mips=%u scratchBytes=%lu evictedBytes=%llu windowBytes=%llu availableBytes=%lld beforeBytes=%lu allocatedBytes=%lu reused=%d recovered=%d",
                    w,h,fmt,mips,(unsigned long)scratchBytes,(unsigned long long)reclaimed,(unsigned long long)windows,
                    available,(unsigned long)before,(unsigned long)_device.currentAllocatedSize,reused,image!=nil);
        if (!image) return nil;
    }
    const unsigned tiles=tile==13 ? layout.level[0].tileColumns : 0;
    const NSUInteger gpuSize=tile==13 ? layout.level[0].sliceBytes : 0;
    const BOOL gpuEligible=(_ps4DetileGPU || _ps4DetileStats) && tile==13 && fmt==10 && layers==1 && mips==1 && gpuSize>=256*1024 &&
        gpuSize<=8*1024*1024 && !surface && !(readEpoch&1);
    unsigned result=6;
    if (gpuEligible && _ps4DetileGPU)
        result=[self g3UploadMaterial:image address:address size:gpuSize width:w height:h tiles:tiles];
    uint64_t cpuStart=_ps4DetileStats && result ? clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) : 0;
    const uintptr_t payloadStart=address;
    // All mips, slices and bands must come from the same mapping. A
    // single uncompressed snapshot is already atomic under the VM lock.
    const size_t chain=perLayer*storedLayers;
    uint64_t physical=0,capacity;
    const BOOL multiRead=chain && (block==4 || mips>1 || layers>1);
    const BOOL mapped=multiRead && runtime_memory_metal_window(address,chain,&physical,&capacity)>=0;
    const uint64_t chainEpoch=multiRead && !mapped ? runtime_memory_metal_generation() : 0;
    if (gpuEligible && _ps4DetileStats) { eligible++; reasons[result]++; }
    if (!result) {
        address+=gpuSize;
        if (_ps4DetileStats) gpuBytes+=(uint64_t)w*h*4;
    } else if (tiled2D) {
        // A transfer can cover just the visible part of the last row.
        // The subsequent shader sees the whole padded allocation.
        unsigned row,size;
        unsigned storagePitch=g3_padded_extent(pitch,t[3]);
        unsigned storageHeight=g3_padded_extent(h,t[3]);
        if (!g3_tile_layout(tile,w,storageHeight,storagePitch,32,&row,&size) || size>64u*1024*1024) return nil;
        NSMutableData *tiled=[NSMutableData dataWithLength:size];
        NSMutableData *linear=[NSMutableData dataWithLength:size];
        if (!g3Read(address,tiled.mutableBytes,size)) return nil;
        if (tiledColor && hadObject) snapshot=tiled;
        {
            G3_PHASE_SCOPE(detileTiming,GTDetile);
            if (!g3_tile_copy(tile,w,storageHeight,storagePitch,32,linear.mutableBytes,tiled.mutableBytes,size,0)) return nil;
        }
        {
            G3_PHASE_SCOPE(uploadTiming,GTUpload);
            [image replaceRegion:MTLRegionMake2D(0,0,w,h) mipmapLevel:0 withBytes:linear.bytes bytesPerRow:row];
        }
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
        if (phaseMeasure) phasePayload+=(uint64_t)w*h*4;
#endif
        address+=size;
    } else for (unsigned level=0;level<mips;level++) {
        unsigned cols=(w+block-1)/block,rows=(h+block-1)/block;
        const G3ThinLevel mip=layout.level[level+reduced];
        const unsigned tileColumns=mip.tileColumns;
        const size_t size=mip.sliceBytes;
        if (size>64u*1024*1024) return nil;
        // Bound temporary storage for large BC images. Each band starts
        // on a complete row of 8x8 Morton tiles. The last read includes tile
        // padding, but replaceRegion must stop at the visible mip edge.
        const size_t tileRow=(size_t)tileColumns*64*bytes;
        const size_t rowBytes=(size_t)cols*bytes;
        unsigned bandRows=rows;
        if (block==4) {
            unsigned tileRows=MAX(1u,(unsigned)((512u<<10)/(tileRow+8*rowBytes)));
            bandRows=MIN(rows,8*tileRows);
        }
        const size_t sourceBytes=((bandRows+7)/8)*tileRow;
        const size_t need=sourceBytes+bandRows*rowBytes;
        __attribute__((objc_precise_lifetime)) NSMutableData *scratch=_materialScratch;
        if (scratch.length<need) {
            scratch=[[NSMutableData alloc] initWithLength:need];
            if (!scratch) {
                g3RenderLog("gnm-material-scratch-failed level=%u bytes=%zu",level,need);
                return nil;
            }
            if (need<=8u*1024*1024) _materialScratch=scratch;
        }
        uint8_t *src=scratch.mutableBytes;
        uint8_t *dst=src+sourceBytes;
        for (unsigned layer=0;layer<layers;layer++) {
            for (unsigned y=0;y<rows;y+=bandRows) {
                unsigned count=MIN(rows-y,bandRows);
                size_t span=((count+7)/8)*tileRow;
                const uintptr_t at=address+(y/8)*tileRow;
                BOOL ok=mapped ? g3ReadMappedBand(at,physical+(at-payloadStart),src,span) : g3Read(at,src,span);
                // A fragmented chain has no single physical base. Its
                // snapshots must all belong to one stable mapping epoch.
                if (!ok || (multiRead && !mapped && (mips>1 || layers>1 || bandRows<rows) &&
                            ((chainEpoch&1) || chainEpoch!=runtime_memory_metal_generation()))) {
                    if (chain && readEpoch!=runtime_memory_metal_generation())
                        g3RenderLog("gnm-material-remapped level=%u layer=%u row=%u",level,layer,y);
                    else
                        g3RenderLog("gnm-material-read-failed level=%u layer=%u row=%u bytes=%zu",level,layer,y,span);
                    return nil;
                }
                {
                    G3_PHASE_SCOPE(detileTiming,GTDetile);
                    if (!g3UnswizzleMaterial(dst,src,cols,count,tileColumns,bytes)) return nil;
                }
                {
                    G3_PHASE_SCOPE(uploadTiming,GTUpload);
                    unsigned height=MIN(count*block,h-y*block);
                    [image replaceRegion:MTLRegionMake2D(0,y*block,w,height) mipmapLevel:level slice:layer
                                     withBytes:dst bytesPerRow:rowBytes bytesPerImage:rowBytes*count];
                }
            }
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
            if (phaseMeasure) phasePayload+=rowBytes*rows;
#endif
            address+=size;
        }
        address+=(storedLayers-layers)*size;
        w=MAX(1,w>>1); h=MAX(1,h>>1);
    }
    if (chain && address-payloadStart!=chain) {
        g3RenderLog("gnm-material-span-mismatch expected=%zu actual=%zu",chain,(size_t)(address-payloadStart));
        return nil;
    }
    if (_ps4DetileStats) {
        if (result) { cpuNS+=clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)-cpuStart; cpuBytes+=address-payloadStart; }
        if (hadObject) repeatBytes+=address-payloadStart;
    }
    // Decode/read code still sees the same data as before, but a texture
    // assembled across a changing address map must not be a persistent hit.
    BOOL tracked=!(readEpoch&1) && readEpoch==runtime_memory_metal_generation() &&
        [_replay cacheSampled:image key:key address:begin bytes:address-begin generation:readEpoch];
    if (tracked && snapshot) [_replay rememberTiledBytes:snapshot forKey:key];
#if TARGET_OS_IOS && defined(G3_IOS_FIRST_BATTLE)
    if (phaseMeasure) {
        if (!result) phasePayload+=(uint64_t)w*h*4;
        uint64_t validatedEpoch=runtime_memory_metal_generation();
        g3PhaseMaterialUpload(t,readEpoch==validatedEpoch ? readEpoch : 0,phasePayload,tracked);
    }
#else
    (void)tracked;
#endif
    return image;
}

- (id<MTLSamplerState>)materialSampler:(const uint32_t *)s {
    id<MTLSamplerState> sampler=g3MaterialSampler(&_samplerStates,s);
    if (sampler) return sampler;
    static const MTLSamplerAddressMode address[]={MTLSamplerAddressModeRepeat,MTLSamplerAddressModeMirrorRepeat,
        MTLSamplerAddressModeClampToEdge,MTLSamplerAddressModeMirrorClampToEdge,MTLSamplerAddressModeClampToEdge,
        MTLSamplerAddressModeMirrorClampToEdge,MTLSamplerAddressModeClampToZero,MTLSamplerAddressModeClampToZero};
    MTLSamplerDescriptor *d=[MTLSamplerDescriptor new];
    d.sAddressMode=address[s[0]&7];
    d.tAddressMode=address[(s[0]>>3)&7];
    d.rAddressMode=address[(s[0]>>6)&7];
    if (s[0]&0x7000) d.compareFunction=(s[0]>>12)&7;
    d.magFilter=(s[2]>>20)&1;
    d.minFilter=(s[2]>>22)&1;
    d.mipFilter=MIN(2,(s[2]>>26)&3);
    d.lodMinClamp=(s[1]&0xfff)/256.0f;
    d.lodMaxClamp=((s[1]>>12)&0xfff)/256.0f;
#if defined(G3_HOST_EOP_PROBE)
    // Diagnostic only. Use the same deterministic material level for the
    // original and grouped descriptors, including sampler cache warm-up.
    const char *mode=getenv("G3_FIXED_CONTROL");
    if (mode && !strcmp(mode,"mesh-lod0")) {
        d.mipFilter=MTLSamplerMipFilterNotMipmapped;
        d.lodMinClamp=d.lodMaxClamp=0;
    }
#endif
    d.supportArgumentBuffers=YES;
    sampler=[_device newSamplerStateWithDescriptor:d];
    g3MaterialKeepSampler(&_samplerStates,s,sampler);
    return sampler;
}
