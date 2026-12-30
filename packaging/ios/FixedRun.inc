// SPDX-License-Identifier: GPL-2.0-or-later
// Called on the serial PM4 producer. Compute argument tables hold opaque
// GPU addresses, so each dispatch declares its writes at the binding site.
void g3FixedCompute(id<MTL4CommandBuffer> commands,NSArray *outputs,void *arguments,size_t length) {
    if (!fixedFrame) return;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        ++fixedFrame->registered;
        for (id output in outputs) fixedWrite(output);
        if (arguments) {
            // Predicate rows are appended AFTER encoding their dispatch.
            // Freeze only once the pass has closed, before the GPU sees it.
            [fixedFrame->pendingArgs addObject:^{
                NSData *original=[NSData dataWithBytes:arguments length:length];
                [fixedFrame->restoreArgs addObject:^{ memcpy(arguments,original.bytes,length); }];
            }];
        }
    });
}

// Capture the original resolve and both consumers. Only variant B drops
// the marked compute encoders and uses the new PSOs and texture IDs.
static BOOL fixedDepthMode(const char *mode) {
    return mode && (!strcmp(mode,"depth") || !strcmp(mode,"depth-aa"));
}

BOOL g3FixedCompareDepth(void) {
    if (fixedFrame) return fixedFrame->depthPosts!=nil;
    return fixedDepthMode(getenv("G3_FIXED_CONTROL"));
}

BOOL g3FixedCompareParticles(void) {
    return fixedFrame && fixedFrame->compareParticles;
}

void g3FixedParticles(id<MTLTexture> srgb,id<MTLRenderPipelineState> pipeline) {
    FIXED_REQUIRE(g3FixedCompareParticles() && !fixedFrame->splitFill && pipeline &&
                  srgb.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB);
    fixedFrame->particleSrgb=srgb;
    fixedFrame->splitFill=pipeline;
}

// Mark the two original encoder boundaries after all attachment checks.
// Geometry rebinds the full argument tables and state at both points.
void g3FixedParticleStep(id<MTL4CommandBuffer> commands,BOOL dual) {
    if (!g3FixedCompareParticles()) return;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        G3FixedFrame *f=fixedFrame;
        NSUInteger i=f->calls.length/sizeof(rec_t);
        FIXED_REQUIRE(i && !f->particleDual && (!f->particleFirst || dual));
        if (!f->particleFirst) f->particleFirst=i;
        if (dual) f->particleDual=i;
    });
}

BOOL g3FixedCompareCut(BOOL shadow) {
    return fixedFrame && fixedFrame->passCuts && fixedFrame->shadowCuts==shadow;
}

void g3FixedPassCut(id<MTL4CommandBuffer> commands) {
    FIXED_REQUIRE(fixedFrame && fixedFrame->passCuts);
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        G3FixedFrame *f=fixedFrame;
        [f->passCuts addIndex:f->calls.length/sizeof(rec_t)];
    });
}

BOOL g3FixedCompareMeshes(void) {
    if (fixedFrame) return fixedFrame->meshPipelines!=nil;
    const char *mode=getenv("G3_FIXED_CONTROL");
    return mode && (!strcmp(mode,"mesh") || !strcmp(mode,"mesh-lod0"));
}

void g3FixedMesh(id<MTLRenderPipelineState> packed,id<MTLRenderPipelineState> separate,unsigned fields) {
    G3FixedFrame *f=fixedFrame;
    FIXED_REQUIRE(f && f->meshPipelines && packed && separate && packed!=separate && fields);
    [f->meshPipelines setObject:separate forKey:packed];
    ++f->meshDraws;
    f->meshFields+=fields;
}

BOOL g3FixedCompareQuads(void) {
    if (fixedFrame) return fixedFrame->quadStreams!=nil;
    const char *mode=getenv("G3_FIXED_CONTROL");
    return mode && !strcmp(mode,"quads");
}

void g3FixedQuad(id<MTLRenderPipelineState> packed,id<MTLRenderPipelineState> separate,const uint64_t *addresses) {
    G3FixedFrame *f=fixedFrame;
    FIXED_REQUIRE(f && f->quadStreams && packed && separate);
    [f->quadPipelines setObject:separate forKey:packed];
    [f->quadStreams appendBytes:addresses length:G3QuadAttributes*sizeof(*addresses)];
}

BOOL g3FixedCompareOverlay(void) {
    const char *mode=getenv("G3_FIXED_CONTROL");
    return mode && (!strcmp(mode,"overlay") || !strcmp(mode,"overlay-prefix"));
}

BOOL g3FixedComparePrefix(void) {
    return fixedFrame && fixedFrame->comparePrefix;
}

void g3FixedOverlayPipeline(id<MTLRenderPipelineState> merged,id<MTLRenderPipelineState> split) {
    if (!fixedFrame || !fixedFrame->overlaySingle) return;
    FIXED_REQUIRE(merged && split);
    [fixedFrame->overlayPipelines setObject:split forKey:merged];
}

// The next two commands rebind the vertex and fragment tables, just as
// they would after the original change of render targets.
void g3FixedOverlayStep(id<MTL4CommandBuffer> commands,BOOL dual) {
    if (!fixedFrame || !fixedFrame->overlaySingle) return;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        G3FixedFrame *f=fixedFrame;
        [(dual ? f->overlayDual : f->overlaySingle) addIndex:f->calls.length/sizeof(rec_t)];
    });
}

BOOL g3FixedCompareFills(void) {
    return fixedFrame && fixedFrame->compareFills;
}

void g3FixedSplitFill(id<MTLRenderPipelineState> original) {
    FIXED_REQUIRE(g3FixedCompareFills() && original && !fixedFrame->splitFill);
    fixedFrame->splitFill=original;
}

BOOL g3FixedCompareOutput(void) {
    if (fixedFrame) return fixedFrame->compareOutput;
    const char *mode=getenv("G3_FIXED_CONTROL");
    return mode && !strcmp(mode,"output");
}

static BOOL fixedOutputBarrier(rec_t call) {
    return call.op==RO_BAR_QUEUE && call.a[0]==kAllStages && call.a[1]==MTLStageFragment &&
           call.a[2]==kGuestVisibility;
}

// All post-transform comparisons pin the same three live color views.
BOOL g3FixedUsesPostColor(void) {
    G3FixedFrame *f=fixedFrame;
    return f && (f->depthPosts || f->compareGrade || f->compareOutput || f->compareExposure ||
                 f->compareFills || f->compareParticles || f->compareParticleDepth || f->overlaySingle || f->meshPipelines || f->quadStreams || f->passCuts);
}

BOOL g3FixedCompareExposure(void) {
    if (fixedFrame) return fixedFrame->compareExposure;
    const char *mode=getenv("G3_FIXED_CONTROL");
    return mode && !strcmp(mode,"exposure");
}

// Record both real render passes, then identify their exact bounds. Preserve
// intervening table updates on both arms. No other GPU work can intervene.
void g3FixedExposure(id<MTL4CommandBuffer> commands,id<MTLComputePipelineState> pipeline,
                     id<MTLTexture> src,id<MTLTexture> blocks,id<MTLTexture> result) {
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        G3FixedFrame *f=fixedFrame;
        FIXED_REQUIRE(f && f->compareExposure && !f->exposurePipeline && pipeline &&
                      src.width==40 && src.height==45 && blocks.width==8 && blocks.height==9 &&
                      result.width==1 && result.height==1 && (blocks.usage & result.usage & MTLTextureUsageShaderWrite));
        const rec_t *calls=f->calls.bytes;
        NSUInteger i=f->calls.length/sizeof(rec_t);
        for (int j=1;j>=0;--j) {
            FIXED_REQUIRE(i>=3 && calls[i-1].op==RO_END && calls[i-2].op==RO_R_DRAW);
            rec_t draw=calls[i-2];
            FIXED_REQUIRE(draw.a[0]==MTLPrimitiveTypeTriangle && !draw.a[1] && draw.a[2]==3);
            f->exposureEnd[j]=i-1;
            i-=2;
            while (i && calls[i-1].op!=RO_RE_BEGIN) {
                unsigned op=calls[--i].op;
                FIXED_REQUIRE(op==RO_R_PSO || op==RO_R_TABLE || op==RO_R_VIEWPORT || op==RO_BAR_QUEUE);
            }
            FIXED_REQUIRE(i && fixedOutputBarrier(calls[i]));
            f->exposureStart[j]=--i;
            MTL4RenderPassDescriptor *pass=rec_id(calls[i].a[0]);
            FIXED_REQUIRE(pass.colorAttachments[0].texture==(j ? result : blocks) &&
                          pass.colorAttachments[0].storeAction==MTLStoreActionStore &&
                          !pass.colorAttachments[1].texture && !pass.depthAttachment.texture);
            if (j) while (i && calls[i-1].op!=RO_END) {
                unsigned op=calls[--i].op;
                FIXED_REQUIRE(op==G3Bindings || op==RO_T_TEX || op==RO_T_SAMP || op==RO_T_ADDR ||
                              op==RO_T_ADDR_STRIDE || op==RO_T_RESOURCE);
            }
        }
        MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
        layout.maxTextureBindCount=3;
        f->exposureTable=[src.device newArgumentTableWithDescriptor:layout error:NULL];
        FIXED_REQUIRE(f->exposureTable);
        [f->exposureTable setTexture:src.gpuResourceID atIndex:0];
        [f->exposureTable setTexture:blocks.gpuResourceID atIndex:1];
        [f->exposureTable setTexture:result.gpuResourceID atIndex:2];
        f->exposurePipeline=pipeline;
    });
}

// A is recorded with two real submissions. B removes only the boundary
// between their strips, retaining all commands that set up the second draw.
void g3FixedOutput(id<MTL4CommandBuffer> commands,id<MTLTexture> target) {
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        G3FixedFrame *f=fixedFrame;
        FIXED_REQUIRE(f && f->compareOutput && !f->outputTarget && target && target==f->video);
        const rec_t *calls=f->calls.bytes;
        NSUInteger i=f->calls.length/sizeof(rec_t);
        f->outputBegin=i;
        while (i && calls[i-1].op!=RO_COMMIT) {
            unsigned op=calls[--i].op;
            FIXED_REQUIRE(op==G3Bindings || op==RO_T_TEX || op==RO_T_SAMP || op==RO_T_ADDR ||
                          op==RO_T_ADDR_STRIDE || op==RO_T_RESOURCE);
        }
        FIXED_REQUIRE(i>=3 && calls[i-2].op==RO_END && calls[i-3].op==RO_R_DRAW);
        f->fillEnd=i-2;
        i-=2;
        unsigned draws=0;
        while (i && calls[i-1].op!=RO_RE_BEGIN) {
            rec_t r=calls[--i];
            FIXED_REQUIRE(r.op!=RO_END && r.op!=RO_COMMIT && r.op!=RO_CE_BEGIN);
            if (r.op==RO_R_DRAW)
                FIXED_REQUIRE(r.a[0]==MTLPrimitiveTypeTriangleStrip && !r.a[1] && r.a[2]==4 && ++draws==1);
        }
        FIXED_REQUIRE(i && draws==1 && fixedOutputBarrier(calls[i]));
        MTL4RenderPassDescriptor *pass=rec_id(calls[i-1].a[0]);
        FIXED_REQUIRE(pass.colorAttachments[0].texture==target && !pass.colorAttachments[1].texture &&
                      !pass.depthAttachment.texture && pass.colorAttachments[0].storeAction==MTLStoreActionStore);
        f->outputTarget=target;
    });
}

BOOL g3FixedCompareGrade(void) {
    if (fixedFrame) return fixedFrame->compareGrade;
    const char *mode=getenv("G3_FIXED_CONTROL");
    return mode && !strcmp(mode,"grade");
}

// Mark the actual attachment feedback encoder, including its barriers.
// Only accept a single whole-surface copy with no other work in the pass.
void g3FixedGrade(id<MTL4CommandBuffer> commands,id<MTLTexture> target,id<MTLTexture> copy,
                  id<MTLRenderPipelineState> original,id<MTLRenderPipelineState> fetch) {
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        G3FixedFrame *f=fixedFrame;
        FIXED_REQUIRE(f && f->compareGrade && !f->gradeTarget && target && copy && original && fetch);
        const rec_t *calls=f->calls.bytes;
        NSUInteger i=f->calls.length/sizeof(rec_t);
        // The LUT and fragment arguments can already be on the tape.
        while (i && calls[i-1].op!=RO_END) {
            unsigned op=calls[--i].op;
            FIXED_REQUIRE(op==G3Bindings || op==RO_T_TEX || op==RO_T_SAMP || op==RO_T_ADDR ||
                          op==RO_T_ADDR_STRIDE || op==RO_T_RESOURCE);
        }
        FIXED_REQUIRE(i);
        --i;
        f->gradeEnd=i;
        unsigned copies=0;
        while (i && calls[--i].op!=RO_CE_BEGIN) {
            rec_t r=calls[i];
            if (r.op==G3CopyAll) {
                id<MTLTexture> source=rec_id(r.a[0]);
                FIXED_REQUIRE((source.parentTexture ?: source)==(target.parentTexture ?: target) &&
                              rec_id(r.a[1])==copy.parentTexture && ++copies==1);
            } else FIXED_REQUIRE(r.op==RO_BAR_QUEUE || r.op==RO_BAR_AFTER_STAGES || r.op==RO_BAR_ENCODER);
        }
        FIXED_REQUIRE(copies==1 && calls[i].op==RO_CE_BEGIN);
        f->gradeBegin=i;
        f->gradeTarget=target;
        f->gradeOriginal=original;
        f->gradeFetch=fetch;
    });
}

void g3FixedDepthCompute(id<MTL4CommandBuffer> commands) {
    if (!fixedFrame) return;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        const rec_t *calls=fixedFrame->calls.bytes;
        NSUInteger i=fixedFrame->calls.length/sizeof(rec_t);
        while (i && calls[i-1].op!=RO_CE_BEGIN) {
            FIXED_REQUIRE(calls[i-1].op!=RO_END && calls[i-1].op!=RO_COMMIT);
            --i;
        }
        FIXED_REQUIRE(i && ![fixedFrame->depthComputes containsIndex:i-1]);
        [fixedFrame->depthComputes addIndex:i-1];
    });
}

void g3FixedDepthPost(id<MTL4CommandBuffer> commands,id<MTLRenderPipelineState> pipeline,
                      id<MTLTexture> source,id<MTLTexture> stencil,id<MTLTexture> plane,id<MTLTexture> mask) {
    if (!fixedFrame) return;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        FIXED_REQUIRE(source && plane && !!stencil==!!mask && source.width==1280 && source.height==720);
        G3FixedDepth *post=[G3FixedDepth new];
        post->start=fixedFrame->calls.length/sizeof(rec_t);
        post->source=source;
        post->stencil=stencil;
        post->planes[0]=plane.gpuResourceID._impl;
        post->planes[1]=mask.gpuResourceID._impl;
        post->pipeline=pipeline;
        [fixedFrame->depthPosts addObject:post];
    });
}

static void fixedDepthTexture(G3FixedDepth *post,unsigned slot,uint64_t *binding,BOOL variant,unsigned *seen) {
    FIXED_REQUIRE(slot<(post->stencil ? 2 : 1) && !(*seen & (1u<<slot)) && *binding==post->planes[slot]);
    *seen|=1u<<slot;
    id<MTLTexture> input=slot ? post->stencil : post->source;
    if (variant) *binding=input.gpuResourceID._impl;
}

// Keep the live reference and arm A on the original Load action. The
// recorder copies descriptors, so associate the variant after that copy.
BOOL g3FixedPostLoad(id<MTL4CommandBuffer> commands,id<MTLTexture> target,unsigned kind) {
    if (!fixedFrame) {
        const char *mode=getenv("G3_FIXED_CONTROL");
        return mode && !strcmp(mode,"loads");
    }
    if (!fixedFrame->compareLoads) return NO;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        FIXED_REQUIRE(!fixedFrame->pendingLoad && kind && kind<G3CoverageCount);
        fixedFrame->pendingLoad=target;
        ++fixedFrame->loadCounts[kind];
    });
    return YES;
}

// Only mark a prefix once the first indexed draw has passed every hazard
// check. The callback sees the recorder's own tape up to that draw.
void g3FixedMotionJoin(id<MTL4CommandBuffer> commands,unsigned images) {
    if (!fixedFrame || !fixedFrame->motionPasses) return;
    rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
        (void)cb;
        const rec_t *calls=fixedFrame->calls.bytes;
        NSUInteger i=fixedFrame->calls.length/sizeof(rec_t);
        while (i && calls[i-1].op!=RO_RE_BEGIN) {
            FIXED_REQUIRE(calls[i-1].op!=RO_END && calls[i-1].op!=RO_COMMIT);
            --i;
        }
        FIXED_REQUIRE(i && ![fixedFrame->motionPasses containsIndex:i-1]);
        FIXED_REQUIRE(images<3);
        ++fixedFrame->motionInputs[images];
        [fixedFrame->motionPasses addIndex:i-1];
    });
}

void g3FixedBegin(uint64_t job,uint64_t bytes) {
    static uint64_t anchor;
    static unsigned start,stride,count,groups;
    const char *config=getenv("G3_FIXED_REPLAY");
    if (!config) return;
    FIXED_REQUIRE(!fixedFrame && job);
    if (!anchor) {
        if (job<1900 || bytes<1000000) return;
        char extra;
        FIXED_REQUIRE(sscanf(config,"%u:%u:%u:%u%c",&start,&stride,&count,&groups,&extra)==4);
        // mac_velocity --late-combat repeats the inputs 1,440 flips later.
        // The host checks the final sample against the selected window.
        FIXED_REQUIRE(start<=2820 && stride && count && count<=720 && groups && groups<=16);
        const char *mode=getenv("G3_FIXED_CONTROL");
        FIXED_REQUIRE(!mode || !strcmp(mode,"isolate") || !strcmp(mode,"verify") || !strcmp(mode,"loads") || !strcmp(mode,"motion") ||
                      !strcmp(mode,"grade") || !strcmp(mode,"output") || !strcmp(mode,"exposure") || !strcmp(mode,"fills") ||
                      !strcmp(mode,"particles") || !strcmp(mode,"particle-depth") || g3FixedCompareOverlay() ||
                      !strcmp(mode,"quads") || !strcmp(mode,"quad-pass") || !strcmp(mode,"shadow-pass") ||
                      !strcmp(mode,"mesh") || !strcmp(mode,"mesh-lod0") || fixedDepthMode(mode));
        FIXED_REQUIRE(!!mode!=!!getenv("G3_RAY_LIBRARY"));
        FIXED_REQUIRE(!getenv("G3_RAY_CHECK") && !getenv("DM_NVN_GPUPROF"));
        anchor=job;
        fprintf(stderr,"fixed anchor=%llu start=%u stride=%u count=%u groups=%u\n",job,start,stride,count,groups);
    }
    if (job<anchor+start || (job-anchor-start)%stride || (job-anchor-start)/stride>=count) return;
    rec_drain();
    FIXED_REQUIRE(g3RecordClaimed && !g3MergeEnabled && !g_rx_enc && !g_rx_npend && !g3RecFailed);
    G3FixedFrame *f=[G3FixedFrame new];
    const char *control=getenv("G3_FIXED_CONTROL");
    f->compareExposure=control && !strcmp(control,"exposure");
    f->compareParticleDepth=control && !strcmp(control,"particle-depth");
    f->compareParticles=control && !strcmp(control,"particles");
    f->shadowCuts=control && !strcmp(control,"shadow-pass");
    if (f->shadowCuts || (control && !strcmp(control,"quad-pass"))) f->passCuts=[NSMutableIndexSet indexSet];
    if (control && (!strcmp(control,"mesh") || !strcmp(control,"mesh-lod0"))) f->meshPipelines=[NSMapTable strongToStrongObjectsMapTable];
    if (control && !strcmp(control,"quads")) {
        f->quadPipelines=[NSMapTable strongToStrongObjectsMapTable];
        f->quadStreams=[NSMutableData data];
    }
    if (g3FixedCompareOverlay()) {
        f->comparePrefix=!strcmp(control,"overlay-prefix");
        f->overlaySingle=[NSMutableIndexSet indexSet];
        f->overlayDual=[NSMutableIndexSet indexSet];
        f->overlayPipelines=[NSMapTable strongToStrongObjectsMapTable];
    }
    f->compareFills=control && !strcmp(control,"fills");
    f->compareOutput=control && !strcmp(control,"output");
    f->compareGrade=control && !strcmp(control,"grade");
    f->compareLoads=control && !strcmp(control,"loads");
    if (control && !strcmp(control,"motion")) f->motionPasses=[NSMutableIndexSet indexSet];
    if (fixedDepthMode(control)) {
        f->depthPosts=[NSMutableArray array];
        f->depthComputes=[NSMutableIndexSet indexSet];
    }
    f->job=job;
    f->reuseThrough=UINT64_MAX;
    f->groups=groups;
    f->calls=[NSMutableData data];
    f->resources=[NSMutableArray array];
    f->flightObjects=[NSMutableArray array];
    f->recordObjects=[NSMutableArray array];
    f->written=[NSMutableArray array];
    f->initial=[NSMutableArray array];
    f->pendingArgs=[NSMutableArray array];
    f->restoreArgs=[NSMutableArray array];
    f->seen=[NSHashTable hashTableWithOptions:NSPointerFunctionsObjectPointerPersonality];
    fixedFrame=f;
}

// The multi-draw effects pass can vary in its mip-filtered color even
// with the primary scene pinned. Its destination is later overwritten by
// VideoOut, so take the snapshot at first use, before the first post draw.
// A recorder callback runs only on the live submission, outside GPU timing.
void g3FixedPostColor(id<MTL4CommandBuffer> commands,id<MTLResidencySet> set,unsigned slot,id<MTLTexture> t) {
    G3FixedFrame *f=fixedFrame;
    id<MTLTexture> root=t.parentTexture ?: t;
    FIXED_REQUIRE(f && g3FixedUsesPostColor() && commands && set && slot>=1 && slot<=3 && !f->postIDs[slot]);
    FIXED_REQUIRE(!root.parentTexture && t.width==1280 && t.height==720 && !t.parentRelativeLevel &&
                  !t.parentRelativeSlice && t.sampleCount==1 && t.textureType==MTLTextureType2D &&
                  root.width==t.width && root.height==t.height && t.pixelFormat==MTLPixelFormatBGRA8Unorm);
    if (slot==1) {
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:root.pixelFormat
                                                           width:t.width height:t.height mipmapped:NO];
        d.storageMode=MTLStorageModePrivate;
        d.usage=MTLTextureUsagePixelFormatView|MTLTextureUsageShaderRead;
        id<MTLTexture> snapshot=[t.device newTextureWithDescriptor:d];
        FIXED_REQUIRE(snapshot);
        f->postRoot=root;
        f->postSnapshot=snapshot;
        [set addAllocation:snapshot];
        rec_cb_block(commands,^(id<MTL4CommandBuffer> cb) {
            id<MTL4ComputeCommandEncoder> copy=[cb computeCommandEncoder];
            FIXED_REQUIRE(copy);
            orderedCompute(copy);
            [copy copyFromTexture:root sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                      sourceSize:MTLSizeMake(1280,720,1) toTexture:snapshot destinationSlice:0
                destinationLevel:0 destinationOrigin:MTLOriginMake(0,0,0)];
            [copy endEncoding];
        });
    }
    FIXED_REQUIRE(f->postRoot==root);
    f->postIDs[slot]=t.gpuResourceID._impl;
    f->postViews[slot]=[f->postSnapshot newTextureViewWithPixelFormat:t.pixelFormat textureType:t.textureType
                                   levels:NSMakeRange(0,1) slices:NSMakeRange(0,1) swizzle:t.swizzle];
    FIXED_REQUIRE(f->postIDs[slot] && f->postViews[slot]);
}

// The scene is still rendered in full. Substitute sampled colors by
// slot and view ID, without adding any copies to the timed replay.
static void fixedSceneBinding(uint64_t *value,unsigned slot,BOOL raw,unsigned *hits) {
    if (slot && slot<=3 && fixedFrame->postIDs[slot] && *value==fixedFrame->postIDs[slot]) {
        FIXED_REQUIRE(!(fixedFrame->postSeen & (1u<<slot)));
        fixedFrame->postSeen|=1u<<slot;
        *value=fixedFrame->postViews[slot].gpuResourceID._impl;
        return;
    }
    if (!fixedFrame->sceneID || *value!=fixedFrame->sceneID) return;
    FIXED_REQUIRE(slot==1 && ++*hits==1);
    if (!raw) *value=fixedFrame->referenceID;
}

// On the two untimed warm-ups, inspect the products before any later
// encoder can cover them up (or the fixed scene view can mask a change).
static void fixedPostRead(id<MTL4CommandBuffer> cb,MTL4RenderPassDescriptor *pass,
                          id<MTLResidencySet> set,NSMutableArray *outputs) {
    id<MTL4ComputeCommandEncoder> copy=[cb computeCommandEncoder];
    FIXED_REQUIRE(copy);
    orderedCompute(copy);
    BOOL motion=fixedFrame->motionPasses || fixedFrame->depthPosts;
    BOOL particles=fixedFrame->compareParticles || fixedFrame->compareParticleDepth || fixedFrame->overlaySingle;
    unsigned colors=motion ? 1 : 2;
    unsigned planes=(fixedFrame->compareParticleDepth || fixedFrame->overlaySingle) ? 4 : (motion || particles ? 3 : 2);
    if (fixedFrame->meshPipelines) {
        colors=pass.colorAttachments[0].texture ? 1 : 0;
        planes=colors+1+(pass.stencilAttachment.texture!=nil);
    } else if (fixedFrame->shadowCuts) {
        colors=0;
        planes=2;
    } else if (fixedFrame->quadStreams || fixedFrame->passCuts) {
        colors=pass.colorAttachments[1].texture ? 2 : 1;
        planes=2*colors;
    }
    for (unsigned i=0;i<planes;++i) {
        MTLRenderPassAttachmentDescriptor *a=i<colors ? pass.colorAttachments[i] :
            i==colors ? pass.depthAttachment : pass.stencilAttachment;
        id<MTLTexture> t=a.texture;
        if (!t && !motion && !particles) continue;
        FIXED_REQUIRE(t && !a.slice && !a.level && t.textureType==MTLTextureType2D && t.sampleCount==1);
        MTLBlitOption plane=MTLBlitOptionNone;
        if (i>=colors) {
            FIXED_REQUIRE(t==pass.depthAttachment.texture && t.pixelFormat==MTLPixelFormatDepth32Float_Stencil8);
            plane=i==colors ? MTLBlitOptionDepthFromDepthStencil : MTLBlitOptionStencilFromDepthStencil;
        } else FIXED_REQUIRE(a.storeAction==MTLStoreActionStore &&
                      (t.pixelFormat==MTLPixelFormatBGRA8Unorm || t.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB ||
                       t.pixelFormat==MTLPixelFormatR32Float ||
                       (fixedFrame->compareExposure && t.pixelFormat==MTLPixelFormatRG16Float)));
        NSUInteger row=t.width*(plane==MTLBlitOptionStencilFromDepthStencil ? 1 : 4);
        id<MTLBuffer> b=[t.device newBufferWithLength:row*t.height options:MTLResourceStorageModeShared];
        FIXED_REQUIRE(b);
        [outputs addObject:b];
        [set addAllocation:b];
        [copy copyFromTexture:t sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0,0,0)
                   sourceSize:MTLSizeMake(t.width,t.height,1) toBuffer:b destinationOffset:0
           destinationBytesPerRow:row destinationBytesPerImage:b.length options:plane];
    }
    [copy endEncoding];
}

static void fixedSplitMotion(MTL4RenderPassDescriptor *motion,id<MTLResidencySet> set,NSMutableArray *outputs) {
    // Reload all three planes before replaying geometry. The motion
    // comparison splits A only. The depth check splits both warm-ups.
    id<MTL4RenderCommandEncoder> enc=g_rx_enc;
    [enc setDepthStoreAction:MTLStoreActionStore];
    [enc setStencilStoreAction:MTLStoreActionStore];
    [enc endEncoding];
    if (outputs) fixedPostRead(g_rx_cb,motion,set,outputs);
    MTL4RenderPassDescriptor *next=[motion copy];
    next.colorAttachments[0].loadAction=MTLLoadActionLoad;
    next.depthAttachment.loadAction=next.stencilAttachment.loadAction=MTLLoadActionLoad;
    FIXED_REQUIRE(motion.colorAttachments[0].loadAction==MTLLoadActionDontCare &&
                  motion.depthAttachment.loadAction==MTLLoadActionDontCare &&
                  motion.stencilAttachment.loadAction==MTLLoadActionDontCare);
    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:next];
    FIXED_REQUIRE(g_rx_enc);
    g3OrderDraw(g_rx_enc,YES);
}

static void fixedBeginFill(id<MTLTexture> target) {
    MTL4RenderPassDescriptor *p=[MTL4RenderPassDescriptor new];
    p.colorAttachments[0].texture=target;
    p.colorAttachments[0].loadAction=MTLLoadActionDontCare;
    p.colorAttachments[0].storeAction=MTLStoreActionStore;
    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:p];
    FIXED_REQUIRE(g_rx_enc);
}

// Visibility results can be consumed by a later predicate. Copy exactly
// the consecutive 64-bit counting slots recorded in this encoder.
static void fixedMeshRead(id<MTL4CommandBuffer> cb,MTL4RenderPassDescriptor *pass,
                          id<MTLResidencySet> set,NSMutableArray *outputs,G3MeshOutputs *stats,
                          NSUInteger first,unsigned slots) {
    id<MTLTexture> z=pass.depthAttachment.texture,c=pass.colorAttachments[0].texture;
    FIXED_REQUIRE(z && !pass.colorAttachments[1].texture && !!pass.visibilityResultBuffer==!!slots);
    stats->depthPixels+=z.width*z.height;
    if (c) {
        ++stats->colors;
        stats->colorPixels+=c.width*c.height;
    }
    if (pass.stencilAttachment.texture) {
        ++stats->stencils;
        stats->stencilPixels+=z.width*z.height;
    }
    fixedPostRead(cb,pass,set,outputs);
    if (slots) {
        id<MTLBuffer> source=pass.visibilityResultBuffer;
        NSUInteger bytes=slots*sizeof(uint64_t);
        FIXED_REQUIRE(first<=source.length && bytes<=source.length-first);
        id<MTLBuffer> result=[source.device newBufferWithLength:bytes options:MTLResourceStorageModeShared];
        FIXED_REQUIRE(result);
        [set addAllocation:result];
        [outputs addObject:result];
        id<MTL4ComputeCommandEncoder> copy=[cb computeCommandEncoder];
        FIXED_REQUIRE(copy);
        orderedCompute(copy);
        [copy copyFromBuffer:source sourceOffset:first toBuffer:result destinationOffset:0 size:bytes];
        [copy endEncoding];
        ++stats->visibility;
        stats->slots+=slots;
    }
}

static double fixedPlay(BOOL variant,BOOL raw,id<MTLResidencySet> set,unsigned *variants,unsigned *sceneBindings,
                        NSMutableArray *outputs) {
    G3FixedFrame *f=fixedFrame;
    id<MTLDevice> dev=g_q4.device;
    __attribute__((objc_precise_lifetime)) id<MTL4CommandAllocator> allocator=[dev newCommandAllocator];
    id<MTL4CommandBuffer> buffers[128];
    FIXED_REQUIRE(allocator && f->buffers && f->buffers<=128 && !g_rx_enc && !g_rx_npend);
    f->postSeen=0;
    const rec_t *calls=f->calls.bytes;
    unsigned n=0,changed=0;
    MTL4RenderPassDescriptor *inspect=nil,*motion=nil;
    MTL4RenderPassDescriptor *fills=nil,*particles=nil,*particleDepth=nil;
    MTL4RenderPassDescriptor *overlay=nil;
    BOOL splitOverlay=NO,singleOutput=NO;
    NSUInteger overlaySteps=0;
    MTL4RenderPassDescriptor *quadPass=nil;
    id<MTL4ArgumentTable> quadTable=nil;
    BOOL quadBound=NO,quadSeen=NO;
    BOOL meshBound=NO,meshSeen=NO;
    unsigned meshDraws=0,meshSlots=0,meshStores=0;
    NSUInteger meshFirst=0;
    G3MeshOutputs mesh={0};
    MTL4RenderPassDescriptor *meshPass=nil;
    unsigned shadowStores=0;
    unsigned quadDual=0;
    NSUInteger quadAt=0;
    unsigned depthDraws=0,particleStores=0;
    unsigned fillDraws=0;
    BOOL remapped=NO;
    unsigned motionDraws=0,stores=0;
    BOOL awaitingGrade=NO;
    G3FixedDepth *post=nil,*nextPost=f->depthPosts.firstObject;
    unsigned bindings=0;
    MTL4RenderPassDescriptor *depthPass=nil;
    id previous=g_rx_cb;
    g_rx_cb=nil;
    for (NSUInteger i=0;i<f->calls.length/sizeof(rec_t);++i) {
        rec_t r=calls[i];
        if (!g_rx_cb) {
            FIXED_REQUIRE(n<f->buffers);
            id<MTL4CommandBuffer> cb=[dev newCommandBuffer];
            FIXED_REQUIRE(cb);
            [cb beginCommandBufferWithAllocator:allocator];
            [cb useResidencySet:set];
            g_rx_cb=cb;
        }
        if (f->passCuts) {
            if (r.op==RO_RE_BEGIN) quadPass=rec_id(r.a[0]);
            if ([f->passCuts containsIndex:i]) {
                // Both arms rebind all draw state. A pays the extra encoder
                // store/load in this command buffer, with identical planes.
                BOOL dual=quadPass.colorAttachments[1].texture!=nil;
                FIXED_REQUIRE(quadPass && g_rx_enc && !quadPass.visibilityResultBuffer &&
                              r.op==RO_R_TABLE && r.a[1]==MTLRenderStageVertex &&
                              i+1<f->calls.length/sizeof(rec_t) && calls[i+1].op==RO_R_TABLE &&
                              calls[i+1].a[1]==MTLRenderStageFragment &&
                              !!quadPass.colorAttachments[0].texture==!f->shadowCuts && quadPass.depthAttachment.texture &&
                              (dual || f->shadowCuts)==!!quadPass.stencilAttachment.texture);
                if (f->shadowCuts) {
                    id<MTLTexture> depth=quadPass.depthAttachment.texture;
                    FIXED_REQUIRE(!dual && !shadowStores && depth==quadPass.stencilAttachment.texture &&
                                  depth.width==2048 && depth.height==2048 && depth.sampleCount==1 &&
                                  quadPass.depthAttachment.loadAction==MTLLoadActionClear &&
                                  quadPass.stencilAttachment.loadAction==MTLLoadActionClear);
                    shadowStores=3;
                }
                ++changed;
                quadDual+=dual;
                if (outputs) inspect=quadPass;
                if (!variant) {
                    id<MTL4RenderCommandEncoder> e=g_rx_enc;
                    [e setDepthStoreAction:MTLStoreActionStore];
                    if (dual || f->shadowCuts) [e setStencilStoreAction:MTLStoreActionStore];
                    [e endEncoding];
                    MTL4RenderPassDescriptor *next=[quadPass copy];
                    if (f->shadowCuts) {
                        // Only the initial clear binds stencil. The original
                        // continuation has depth testing and no stencil use.
                        next.stencilAttachment.texture=nil;
                        next.stencilAttachment.loadAction=MTLLoadActionDontCare;
                        next.stencilAttachment.storeAction=MTLStoreActionDontCare;
                    } else next.colorAttachments[0].loadAction=MTLLoadActionLoad;
                    next.depthAttachment.loadAction=MTLLoadActionLoad;
                    if (dual) {
                        next.colorAttachments[1].loadAction=MTLLoadActionLoad;
                        next.stencilAttachment.loadAction=MTLLoadActionLoad;
                    }
                    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:next];
                    FIXED_REQUIRE(g_rx_enc);
                    g3OrderDraw(g_rx_enc,YES);
                }
                quadPass=nil;
            }
            if (shadowStores && (r.op==RO_R_STORE_S || r.op==RO_R_STORE_D)) {
                unsigned bit=r.op==RO_R_STORE_D ? 1 : 2;
                FIXED_REQUIRE((shadowStores&bit) && r.a[0]==MTLStoreActionStore);
                shadowStores&=~bit;
                if (!variant && r.op==RO_R_STORE_S) continue;
            }
            if (r.op==RO_END) {
                FIXED_REQUIRE(!shadowStores);
                quadPass=nil;
            }
        }
        if (f->meshPipelines) {
            if (r.op==RO_RE_BEGIN) {
                meshPass=rec_id(r.a[0]);
                meshBound=meshSeen=NO;
                meshSlots=meshStores=0;
            } else if (r.op==RO_R_PSO) {
                id<MTLRenderPipelineState> split=[f->meshPipelines objectForKey:rec_id(r.a[0])];
                meshBound=split!=nil;
                if (split && !variant) r.a[0]=(uintptr_t)(__bridge void *)split;
            } else if (r.op==RO_R_VIS && r.a[0]==MTLVisibilityResultModeCounting) {
                if (!meshSlots) meshFirst=r.a[1];
                FIXED_REQUIRE(r.a[1]==meshFirst+8ull*meshSlots);
                ++meshSlots;
            } else if (meshBound && (r.op==RO_R_DRAW_IDX || r.op==RO_R_DRAW_IDX_IND)) {
                FIXED_REQUIRE(meshPass);
                ++meshDraws;
                if (!meshSeen) ++changed;
                meshSeen=YES;
            } else if (meshSeen && (r.op==RO_R_STORE_D || r.op==RO_R_STORE_S)) {
                FIXED_REQUIRE(r.a[0]==MTLStoreActionStore);
                meshStores|=r.op==RO_R_STORE_D ? 1 : 2;
            } else if (r.op==RO_END && meshSeen) {
                FIXED_REQUIRE(meshStores==(meshPass.stencilAttachment.texture ? 3 : 1));
                if (outputs) inspect=meshPass;
                meshBound=meshSeen=NO;
                meshPass=nil;
            }
        }
        if (f->quadStreams) {
            if (r.op==RO_RE_BEGIN) {
                quadPass=rec_id(r.a[0]);
                quadTable=nil;
                quadBound=quadSeen=NO;
            } else if (r.op==RO_R_TABLE && (r.a[1]&MTLRenderStageVertex)) {
                quadTable=rec_id(r.a[0]);
            } else if (r.op==RO_R_PSO) {
                id<MTLRenderPipelineState> split=[f->quadPipelines objectForKey:rec_id(r.a[0])];
                quadBound=split!=nil;
                if (quadBound && !variant) r.a[0]=(uintptr_t)(__bridge void *)split;
            } else if (quadBound && r.op==RO_R_DRAW_INST) {
                FIXED_REQUIRE(quadPass && quadTable && r.a[0]==MTLPrimitiveTypeTriangle && !r.a[1] &&
                              r.a[2]==G3QuadVertices && r.a[3]==1 && !r.a[4] &&
                              (quadAt+G3QuadAttributes)*sizeof(uint64_t)<=f->quadStreams.length);
                if (!quadSeen) {
                    BOOL dual=quadPass.colorAttachments[1].texture!=nil;
                    FIXED_REQUIRE(quadPass.depthAttachment.texture && quadPass.colorAttachments[0].texture &&
                                  !quadPass.visibilityResultBuffer && dual==!!quadPass.stencilAttachment.texture);
                    ++changed;
                    quadDual+=dual;
                    quadSeen=YES;
                    if (outputs) inspect=quadPass;
                }
                // All other state comes from the same tape. The seven
                // separate uploads were checked against the packed bytes.
                const uint64_t *addresses=f->quadStreams.bytes;
                if (!variant) for (unsigned k=0;k<G3QuadAttributes;++k)
                    [quadTable setAddress:addresses[quadAt+k] atIndex:g3VertexSlot(k)];
                quadAt+=G3QuadAttributes;
            }
        }
        if (f->overlaySingle) {
            if (r.op==RO_RE_BEGIN) overlay=rec_id(r.a[0]);
            BOOL single=[f->overlaySingle containsIndex:i];
            if (single || [f->overlayDual containsIndex:i]) {
                FIXED_REQUIRE(overlay && g_rx_enc && single!=singleOutput &&
                              r.op==RO_R_TABLE && r.a[1]==MTLRenderStageVertex &&
                              i+1<f->calls.length/sizeof(rec_t) && calls[i+1].op==RO_R_TABLE &&
                              calls[i+1].a[1]==MTLRenderStageFragment &&
                              !overlay.visibilityResultBuffer && overlay.depthAttachment.texture &&
                              overlay.stencilAttachment.texture==overlay.depthAttachment.texture &&
                              overlay.depthAttachment.loadAction==MTLLoadActionClear &&
                              overlay.stencilAttachment.loadAction==MTLLoadActionClear &&
                              overlay.colorAttachments[0].loadAction==MTLLoadActionLoad &&
                              overlay.colorAttachments[1].loadAction==MTLLoadActionLoad &&
                              overlay.colorAttachments[0].texture.pixelFormat==MTLPixelFormatBGRA8Unorm &&
                              overlay.colorAttachments[1].texture.pixelFormat==MTLPixelFormatBGRA8Unorm);
                if (!splitOverlay) {
                    ++changed;
                    if (outputs) inspect=overlay;
                }
                if (!variant) {
                    // A closes the previous pass, including the
                    // initial stencil clear. Later draws only use depth.
                    id<MTL4RenderCommandEncoder> e=g_rx_enc;
                    [e setDepthStoreAction:MTLStoreActionStore];
                    if (!splitOverlay)
                        [e setStencilStoreAction:MTLStoreActionStore];
                    [e endEncoding];
                    MTL4RenderPassDescriptor *next=[overlay copy];
                    next.stencilAttachment.texture=nil;
                    next.depthAttachment.loadAction=MTLLoadActionLoad;
                    next.colorAttachments[0].loadAction=MTLLoadActionLoad;
                    if (single) next.colorAttachments[1].texture=nil;
                    else next.colorAttachments[1].loadAction=MTLLoadActionLoad;
                    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:next];
                    FIXED_REQUIRE(g_rx_enc);
                    g3OrderDraw(g_rx_enc,YES);
                }
                singleOutput=single;
                splitOverlay=YES;
                ++overlaySteps;
            }
            if (singleOutput && r.op==RO_R_PSO) {
                id<MTLRenderPipelineState> split=[f->overlayPipelines objectForKey:rec_id(r.a[0])];
                FIXED_REQUIRE(split);
                if (!variant) r.a[0]=(uintptr_t)(__bridge void *)split;
            }
            if (splitOverlay && (r.op==RO_R_STORE_S || r.op==RO_R_STORE_D)) {
                FIXED_REQUIRE(r.a[0]==MTLStoreActionStore);
                if (!variant && r.op==RO_R_STORE_S) continue;
            }
            if (r.op==RO_END) {
                overlay=nil;
                splitOverlay=singleOutput=NO;
            }
        }
        // A restores the original depth-only encoder and loads its result
        // into the mapped pair. Keep the stencil store on the first encoder.
        if (f->compareParticleDepth && r.op==RO_RE_BEGIN) {
            MTL4RenderPassDescriptor *p=rec_id(r.a[0]);
            if (p.supportColorAttachmentMapping && p.stencilAttachment.texture) {
                FIXED_REQUIRE(!changed && !particleDepth && !inspect && !g_rx_enc &&
                              p.depthAttachment.texture==p.stencilAttachment.texture &&
                              p.depthAttachment.loadAction==MTLLoadActionClear &&
                              p.stencilAttachment.loadAction==MTLLoadActionClear);
                for (unsigned j=0;j<2;++j) {
                    MTLRenderPassColorAttachmentDescriptor *color=p.colorAttachments[j];
                    FIXED_REQUIRE(color.texture.pixelFormat==MTLPixelFormatBGRA8Unorm &&
                                  color.loadAction==MTLLoadActionDontCare && color.storeAction==MTLStoreActionStore);
                }
                particleDepth=p;
                if (outputs) inspect=p;
                ++changed;
                if (!variant) {
                    MTL4RenderPassDescriptor *z=[p copy];
                    z.supportColorAttachmentMapping=NO;
                    z.colorAttachments[0].texture=z.colorAttachments[1].texture=nil;
                    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:z];
                    FIXED_REQUIRE(g_rx_enc);
                    continue;
                }
            }
        }
        if (particleDepth) {
            if (r.op==RO_R_STORE_S || r.op==RO_R_STORE_D) {
                FIXED_REQUIRE(r.a[0]==MTLStoreActionStore);
                particleStores|=r.op==RO_R_STORE_D ? 1 : 2;
                if (!variant && r.op==RO_R_STORE_S) continue;
            } else if (r.op==RO_R_DRAW && depthDraws<3) {
                FIXED_REQUIRE(depthDraws && r.a[0]==MTLPrimitiveTypeTriangleStrip && r.a[2]==4);
                ++depthDraws;
            } else if (r.op==RO_END) {
                FIXED_REQUIRE(depthDraws==3 && particleStores==3);
                particleDepth=nil;
            }
        }
        // In A, restore the mapped sRGB pair and the original one- and
        // two-color passes. B replays the recorded encoder without edits.
        if (f->particleSrgb && r.op==RO_RE_BEGIN) {
            MTL4RenderPassDescriptor *p=rec_id(r.a[0]);
            if (p.supportColorAttachmentMapping) {
                FIXED_REQUIRE(!changed && !particles && !inspect && !g_rx_enc &&
                              p.colorAttachments[1].texture.parentTexture==f->particleSrgb &&
                              p.colorAttachments[1].texture.pixelFormat==MTLPixelFormatBGRA8Unorm &&
                              p.depthAttachment.texture && !p.stencilAttachment.texture &&
                              p.depthAttachment.loadAction==MTLLoadActionLoad);
                particles=p;
                if (outputs) inspect=p;
                ++changed;
                if (!variant) {
                    MTL4RenderPassDescriptor *pair=[p copy];
                    pair.depthAttachment.texture=nil;
                    pair.depthAttachment.storeAction=MTLStoreActionDontCare;
                    pair.colorAttachments[1].texture=f->particleSrgb;
                    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:pair];
                    FIXED_REQUIRE(g_rx_enc);
                    continue;
                }
            }
        }
        if (particles) {
            if (i==f->particleFirst || i==f->particleDual) {
                FIXED_REQUIRE(fillDraws==2 && g_rx_enc);
                if (!variant) {
                    id<MTL4RenderCommandEncoder> enc=g_rx_enc;
                    if (i!=f->particleFirst) [enc setDepthStoreAction:MTLStoreActionStore];
                    [enc endEncoding];
                    MTL4RenderPassDescriptor *p=[particles copy];
                    p.supportColorAttachmentMapping=NO;
                    p.colorAttachments[0].loadAction=MTLLoadActionLoad;
                    if (i==f->particleDual) p.colorAttachments[1].loadAction=MTLLoadActionLoad;
                    else p.colorAttachments[1].texture=nil;
                    g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:p];
                    FIXED_REQUIRE(g_rx_enc);
                    g3OrderDraw(g_rx_enc,YES);
                }
            }
            if (r.op==RO_BAR_QUEUE && r.a[1]==MTLStageVertex && !fillDraws) {
                FIXED_REQUIRE(r.a[0]==(MTLStageDispatch|MTLStageBlit));
                if (!variant) continue;
            } else if (r.op==RO_R_CMAP) {
                FIXED_REQUIRE(fillDraws==1 && !remapped);
                remapped=YES;
            } else if (r.op==RO_R_PSO && remapped && fillDraws==1 && !variant) {
                r.a[0]=(uintptr_t)(__bridge void *)f->splitFill;
            } else if (r.op==RO_R_DRAW && fillDraws<2) {
                FIXED_REQUIRE(fillDraws==(unsigned)remapped && r.a[0]==MTLPrimitiveTypeTriangleStrip && r.a[2]==4);
                ++fillDraws;
            } else if (r.op==RO_R_STORE_D) {
                FIXED_REQUIRE(r.a[0]==MTLStoreActionStore);
                if (!variant && !f->particleFirst) continue;
            } else if (r.op==RO_END) {
                FIXED_REQUIRE(fillDraws==2);
                particles=nil;
            }
        }
        // Recreate the original two encoders at the exact remap command.
        // Both versions use the same argument tables and both full strips.
        if (f->compareFills && r.op==RO_RE_BEGIN) {
            MTL4RenderPassDescriptor *p=rec_id(r.a[0]);
            if (p.supportColorAttachmentMapping) {
                FIXED_REQUIRE(f->splitFill && !changed && !fills && !inspect && !g_rx_enc &&
                              i+1<f->calls.length/sizeof(rec_t) && fixedOutputBarrier(calls[i+1]) &&
                              p.colorAttachments[0].texture.pixelFormat==MTLPixelFormatBGRA8Unorm &&
                              p.colorAttachments[1].texture.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB);
                for (unsigned j=0;j<2;++j) {
                    MTLRenderPassColorAttachmentDescriptor *a=p.colorAttachments[j];
                    FIXED_REQUIRE(a.loadAction==MTLLoadActionDontCare && a.storeAction==MTLStoreActionStore &&
                                  a.texture.width==640 && a.texture.height==360);
                }
                fills=p;
                if (outputs) inspect=p;
                ++changed;
                if (!variant) {
                    fixedBeginFill(p.colorAttachments[0].texture);
                    continue;
                }
            }
        }
        if (fills) {
            if (r.op==RO_R_CMAP) {
                MTLLogicalToPhysicalColorAttachmentMap *map=rec_id(r.a[0]);
                FIXED_REQUIRE(fillDraws==1 && !remapped && g_rx_enc &&
                              [map getPhysicalIndexForLogicalIndex:0]==1);
                remapped=YES;
                if (!variant) {
                    [(id<MTL4RenderCommandEncoder>)g_rx_enc endEncoding];
                    fixedBeginFill(fills.colorAttachments[1].texture);
                    g3OrderDraw(g_rx_enc,NO);
                    continue;
                }
            } else if (r.op==RO_R_PSO && remapped && !variant) {
                r.a[0]=(uintptr_t)(__bridge void *)f->splitFill;
            } else if (r.op==RO_R_DRAW) {
                FIXED_REQUIRE(fillDraws==(unsigned)remapped && r.a[0]==MTLPrimitiveTypeTriangleStrip &&
                              !r.a[1] && r.a[2]==4);
                ++fillDraws;
            } else if (r.op==RO_END) {
                FIXED_REQUIRE(fillDraws==2);
                fills=nil;
            }
        }
        if (f->exposurePipeline && (i==f->exposureStart[0] || i==f->exposureStart[1])) {
            unsigned j=i==f->exposureStart[1];
            FIXED_REQUIRE(!g_rx_enc && !inspect && r.op==RO_RE_BEGIN);
            if (!j) ++changed;
            if (variant) {
                if (!j) {
                    id<MTL4ComputeCommandEncoder> e=[(id<MTL4CommandBuffer>)g_rx_cb computeCommandEncoder];
                    FIXED_REQUIRE(e);
                    orderedCompute(e);
                    [e setComputePipelineState:f->exposurePipeline];
                    [e setArgumentTable:f->exposureTable];
                    [e dispatchThreadgroups:MTLSizeMake(1,1,1) threadsPerThreadgroup:MTLSizeMake(8,9,1)];
                    [e endEncoding];
                }
                if (outputs) fixedPostRead(g_rx_cb,rec_id(r.a[0]),set,outputs);
                i=f->exposureEnd[j];
                continue;
            }
            if (outputs) inspect=rec_id(r.a[0]);
        }
        if (f->outputTarget && i==f->fillEnd && variant) {
            FIXED_REQUIRE(g_rx_enc && r.op==RO_END && calls[i+1].op==RO_COMMIT);
            ++i;
            continue;
        }
        if (f->outputTarget && i==f->outputBegin) {
            FIXED_REQUIRE(r.op==RO_RE_BEGIN && !changed && !inspect);
            MTL4RenderPassDescriptor *pass=rec_id(r.a[0]);
            FIXED_REQUIRE(pass.colorAttachments[0].texture==f->outputTarget &&
                          pass.colorAttachments[0].loadAction==MTLLoadActionDontCare &&
                          pass.colorAttachments[0].storeAction==MTLStoreActionStore &&
                          !pass.colorAttachments[1].texture && !pass.depthAttachment.texture);
            if (outputs) inspect=pass;
            ++changed;
            if (variant) {
                FIXED_REQUIRE(g_rx_enc && i+1<f->calls.length/sizeof(rec_t) &&
                              fixedOutputBarrier(calls[i+1]));
                ++i; // The first fullscreen pass has the identical queue barrier.
                continue;
            }
        }
        if (r.op==RO_COMMIT) {
            FIXED_REQUIRE(!g_rx_enc);
            [(id<MTL4CommandBuffer>)g_rx_cb endCommandBuffer];
            buffers[n++]=g_rx_cb;
            g_rx_cb=nil;
            continue;
        }
        if (f->gradeTarget && i==f->gradeBegin) {
            FIXED_REQUIRE(!g_rx_enc && !changed && r.op==RO_CE_BEGIN);
            awaitingGrade=YES;
            if (variant) {
                i=f->gradeEnd;
                continue;
            }
        }
        if (awaitingGrade && r.op==RO_RE_BEGIN) {
            MTL4RenderPassDescriptor *pass=rec_id(r.a[0]);
            FIXED_REQUIRE(pass.colorAttachments[0].texture==f->gradeTarget &&
                          pass.colorAttachments[0].loadAction==MTLLoadActionLoad &&
                          !pass.colorAttachments[1].texture && !pass.depthAttachment.texture);
            if (outputs) inspect=pass;
        }
        if (awaitingGrade && r.op==RO_R_PSO) {
            FIXED_REQUIRE(rec_id(r.a[0])==f->gradeOriginal && (!outputs || inspect));
            if (variant) r.a[0]=(uintptr_t)(__bridge void *)f->gradeFetch;
            ++changed;
            awaitingGrade=NO;
        }
        if (variant && r.op==RO_CE_BEGIN && [f->depthComputes containsIndex:i]) {
            unsigned dispatches=0;
            while (++i<f->calls.length/sizeof(rec_t) && calls[i].op!=RO_END) {
                unsigned op=calls[i].op;
                FIXED_REQUIRE(op!=RO_COMMIT && op!=RO_RE_BEGIN && op!=RO_CE_BEGIN);
                dispatches+=op==G3DispatchThreads;
            }
            FIXED_REQUIRE(i<f->calls.length/sizeof(rec_t) && dispatches==1);
            continue;
        }
        if (nextPost && nextPost->start==i) {
            FIXED_REQUIRE(!post && !g_rx_enc && !inspect);
            post=nextPost;
            bindings=0;
        }
        if (post) {
            FIXED_REQUIRE(r.op!=RO_END && r.op!=RO_CE_BEGIN);
            if (r.op==RO_T_TEX) fixedDepthTexture(post,r.a[2],&r.a[1],variant,&bindings);
            if (r.op==G3Bindings) for (unsigned k=0;k<r.a[1];++k) {
                uint64_t key=r.a[2+2*k];
                if ((key&3)==G3BindTextureID) fixedDepthTexture(post,key>>2,&r.a[3+2*k],variant,&bindings);
            }
            if (r.op==RO_RE_BEGIN) {
                FIXED_REQUIRE(!depthPass);
                depthPass=rec_id(r.a[0]);
            }
            if (r.op==RO_R_PSO) {
                FIXED_REQUIRE(depthPass && bindings==(post->stencil ? 3 : 1));
                bindings|=4;
                if (variant) r.a[0]=(uintptr_t)(__bridge void *)post->pipeline;
            }
        }
        if (r.op==RO_RE_BEGIN && [f->motionPasses containsIndex:i]) {
            FIXED_REQUIRE(!motion && !inspect);
            motion=rec_id(r.a[0]);
            id<MTLTexture> color=motion.colorAttachments[0].texture,z=motion.depthAttachment.texture;
            FIXED_REQUIRE(color && z && !motion.colorAttachments[1].texture && !motion.visibilityResultBuffer &&
                          z==motion.stencilAttachment.texture && z.width==color.width && z.height==color.height &&
                          color.width==640 && color.height==360 && color.pixelFormat==MTLPixelFormatBGRA8Unorm);
            ++changed;
            motionDraws=stores=0;
            if (outputs) inspect=motion;
        }
        if (motion && !motionDraws && r.op==RO_BAR_QUEUE && r.a[1]==MTLStageVertex) {
            // In the original split pass, only the indexed encoder waits
            // on buffer producers. Restore that barrier when it opens.
            FIXED_REQUIRE(r.a[0]==(MTLStageDispatch|MTLStageBlit));
            if (!variant) continue;
        }
        if (!f->motionPasses && !g3FixedUsesPostColor() && r.op==(f->compareLoads ? RO_RE_BEGIN : RO_R_PSO)) {
            id alt=objc_getAssociatedObject(rec_id(r.a[0]),&fixedVariantKey);
            if (alt) {
                ++changed;
                if (variant) r.a[0]=(uintptr_t)(__bridge void *)alt;
                if (outputs) {
                    FIXED_REQUIRE(!inspect && r.op==RO_RE_BEGIN);
                    inspect=rec_id(r.a[0]);
                }
            }
        }
        if (r.op==RO_T_TEX) fixedSceneBinding(&r.a[1],(unsigned)r.a[2],raw,sceneBindings);
        if (r.op==G3Bindings) {
            for (unsigned k=0;k<r.a[1];++k) {
                uint64_t key=r.a[2+2*k];
                if ((key&3)==G3BindTextureID) fixedSceneBinding(&r.a[3+2*k],(unsigned)(key>>2),raw,sceneBindings);
            }
        }
        rec_exec(&r);
        if (particleDepth && !depthDraws && r.op==RO_R_DRAW_INST) {
            FIXED_REQUIRE(r.a[0]==MTLPrimitiveTypeTriangle && r.a[2]==3 && r.a[3]==1);
            ++depthDraws;
            if (!variant) {
                id<MTL4RenderCommandEncoder> enc=g_rx_enc;
                [enc setDepthStoreAction:MTLStoreActionStore];
                [enc setStencilStoreAction:MTLStoreActionStore];
                [enc endEncoding];
                MTL4RenderPassDescriptor *p=[particleDepth copy];
                p.depthAttachment.loadAction=MTLLoadActionLoad;
                p.stencilAttachment.texture=nil;
                p.stencilAttachment.storeAction=MTLStoreActionDontCare;
                g_rx_enc=[(id<MTL4CommandBuffer>)g_rx_cb renderCommandEncoderWithDescriptor:p];
                FIXED_REQUIRE(g_rx_enc);
                g3OrderDraw(g_rx_enc,YES);
            }
        }
        if (post && r.op==RO_R_DRAW) {
            FIXED_REQUIRE(depthPass && (bindings&4) && r.a[0]==MTLPrimitiveTypeTriangle && !r.a[1] && r.a[2]==3);
            // In the two untimed arms, inspect the fullscreen motion
            // result before indexed geometry can overwrite any pixels.
            if (outputs && depthPass.depthAttachment.storeAction==MTLStoreActionUnknown) {
                FIXED_REQUIRE(post->stencil);
                fixedSplitMotion(depthPass,set,outputs);
            } else if (outputs) inspect=depthPass;
            ++changed;
            nextPost=changed<f->depthPosts.count ? f->depthPosts[changed] : nil;
            post=nil;
            depthPass=nil;
        }
        if (motion) {
            if (r.op==RO_R_DRAW || r.op==RO_R_DRAW_IDX || r.op==RO_R_DRAW_INST ||
                r.op==RO_R_DRAW_IND || r.op==RO_R_DRAW_IDX_IND) {
                if (!motionDraws++) {
                    FIXED_REQUIRE(r.op==RO_R_DRAW && r.a[0]==MTLPrimitiveTypeTriangle && !r.a[1] && r.a[2]==3);
                    if (!variant) fixedSplitMotion(motion,nil,nil);
                }
            } else if (r.op==RO_R_STORE_D || r.op==RO_R_STORE_S) {
                FIXED_REQUIRE(r.a[0]==MTLStoreActionStore);
                stores|=r.op==RO_R_STORE_D ? 1 : 2;
            } else if (r.op==RO_END) {
                FIXED_REQUIRE(motionDraws>=2 && stores==3);
                motion=nil;
            }
        }
        if (inspect && r.op==RO_END) {
            if (f->meshPipelines) fixedMeshRead(g_rx_cb,inspect,set,outputs,&mesh,meshFirst,meshSlots);
            else fixedPostRead(g_rx_cb,inspect,set,outputs);
            inspect=nil;
        }
        if (r.op==RO_RE_BEGIN || r.op==RO_CE_BEGIN) FIXED_REQUIRE(g_rx_enc);
    }
    FIXED_REQUIRE(!g_rx_cb && !g_rx_enc && n+(variant && f->outputTarget)==f->buffers && !inspect && !motion && !fills && !particles && !particleDepth && !post && !nextPost);
    if (g3FixedUsesPostColor()) FIXED_REQUIRE(f->postSeen==(f->scene ? 14 : 0));
    if (f->overlaySingle) FIXED_REQUIRE(overlaySteps==f->overlaySingle.count+f->overlayDual.count);
    if (f->meshPipelines) {
        FIXED_REQUIRE(meshDraws==f->meshDraws && !meshSeen);
        if (outputs && !variant) f->meshOutputs=mesh;
        if (outputs) FIXED_REQUIRE(!memcmp(&mesh,&f->meshOutputs,sizeof(mesh)));
    }
    if (f->quadStreams || f->passCuts) {
        FIXED_REQUIRE(quadAt*sizeof(uint64_t)==f->quadStreams.length);
        if (f->passCuts) FIXED_REQUIRE(changed==f->passCuts.count);
        if (outputs && !variant) f->quadDual=quadDual;
        FIXED_REQUIRE(quadDual==f->quadDual);
    }
    if (outputs) [set commit];
    g_rx_cb=previous;
    *variants=changed;
    // Keep the logical Metal command buffer boundaries. One physical
    // commit gives a single GPUStartTime..GPUEndTime for the entire frame.
    fixedCopy(f->initial,YES,nil);
    for (dispatch_block_t restore in f->restoreArgs) restore();
    double ms=fixedSubmit(buffers,n);
    FIXED_REQUIRE(ms>0 && ms<1000);
    return ms;
}

static void fixedFinish(id<MTLResidencySet> arena) {
    G3FixedFrame *f=fixedFrame;
    FIXED_REQUIRE(f && f->buffers && !g3RecFailed && f->dispatches==f->registered && f->initial.count==f->written.count);
    FIXED_REQUIRE(f->video && f->video.width==1280 && f->video.height==720 &&
                  (f->video.pixelFormat==MTLPixelFormatBGRA8Unorm_sRGB || f->video.pixelFormat==MTLPixelFormatBGRA8Unorm));
    FIXED_REQUIRE([f->seen containsObject:f->video] && f->draws && f->passes);
    id<MTLDevice> dev=g_q4.device;
    __attribute__((objc_precise_lifetime)) id<MTLResidencySet> set=[dev newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:NULL];
    FIXED_REQUIRE(set);
    if (f->postSnapshot) [set addAllocation:f->postSnapshot];
    for (id r in f->resources) [set addAllocation:r];
    for (id r in arena.allAllocations) [set addAllocation:r];
    for (id r in f->written) [set addAllocation:r];
    [set commit];
    NSMutableArray *live=[NSMutableArray array];
    fixedCopy(live,NO,nil);
    // A movie or overlay-only job can write VideoOut without invoking
    // the scene composite. Compare all its native bindings unmodified.
    if (!f->scene) {
        FIXED_REQUIRE((f->compareLoads || f->motionPasses || g3FixedUsesPostColor()) && !f->sceneID && !f->loadCounts[G3CompositeColor]);
    } else {
        id<MTLTexture> root=f->scene.parentTexture ?: f->scene;
        FIXED_REQUIRE(root && !root.parentTexture && root!=f->video && root.width==1280 && root.height==720);
        NSUInteger index=[f->written indexOfObjectIdenticalTo:root];
        FIXED_REQUIRE(index!=NSNotFound);
        id<MTLTexture> snapshot=live[index];
        f->sceneView=[snapshot newTextureViewWithPixelFormat:f->scene.pixelFormat textureType:MTLTextureType2D
                                                    levels:NSMakeRange(0,1) slices:NSMakeRange(0,1) swizzle:f->scene.swizzle];
        FIXED_REQUIRE(f->sceneView);
        f->referenceID=f->sceneView.gpuResourceID._impl;
        FIXED_REQUIRE(f->referenceID && f->sceneID && f->referenceID!=f->sceneID);
        [set addAllocation:snapshot];
        [set commit];
    }
    NSUInteger bytes=5120*720;
    id<MTLBuffer> reference=[dev newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    id<MTLBuffer> readback=[dev newBufferWithLength:bytes options:MTLResourceStorageModeShared];
    FIXED_REQUIRE(reference && readback);
    fixedCopy(nil,NO,reference);
    uint32_t *pixel=reference.contents;
    NSUInteger j=1;
    while (j<bytes/4 && pixel[j]==pixel[0]) ++j;
    FIXED_REQUIRE(j<bytes/4 || !f->scene);
    unsigned variants=0,binds=0;
    NSMutableArray *baseline=nil;
    NSUInteger checked=0;
    const char *mode=getenv("G3_FIXED_CONTROL");
    BOOL isolate=mode && !strcmp(mode,"isolate");
    BOOL checkPlanes=f->motionPasses || f->depthPosts;
    BOOL compareBytes=f->motionPasses || g3FixedUsesPostColor();
    BOOL compare=f->compareLoads || compareBytes;
    BOOL alternate=(!mode || compare) && !(mode && !strcmp(mode,"depth-aa"));
    NSMutableData *first=isolate ? [NSMutableData dataWithLength:bytes] : nil;
    fprintf(stderr,"fixed frame=%llu commands=%lu buffers=%u passes=%u draws=%u dispatches=%u writes=%lu\n",
            f->job,f->calls.length/sizeof(rec_t),f->buffers,f->passes,f->draws,f->dispatches,f->written.count);
    for (unsigned i=0;i<2+4*f->groups;++i) @autoreleasepool {
        unsigned step=i-2;
        BOOL raw=isolate && !(i&1);
        BOOL variant=alternate && (i<2 ? i==1 : ((step%4==1 || step%4==2) ^ ((step/4)&1)));
        unsigned changed=0,sceneBindings=0;
        NSMutableArray *outputs=compare && i<2 ? [NSMutableArray array] : nil;
        double ms=fixedPlay(variant,raw,set,&changed,&sceneBindings,outputs);
        if (outputs) {
            NSUInteger expected=f->meshPipelines ? changed+f->meshOutputs.colors+f->meshOutputs.stencils+f->meshOutputs.visibility :
                                (f->quadStreams || f->passCuts) ? 2*(changed+f->quadDual) :
                                (f->compareParticleDepth || f->overlaySingle) ? 4*changed :
                                (checkPlanes || f->compareParticles) ? 3*changed : (f->compareExposure || f->compareFills) ? 2*changed :
                                changed+f->loadCounts[G3CompositeColor];
            FIXED_REQUIRE(outputs.count==expected);
            if (!i) baseline=outputs;
            else {
                FIXED_REQUIRE(baseline.count==outputs.count);
                for (NSUInteger k=0;k<outputs.count;++k) {
                    id<MTLBuffer> a=baseline[k],b=outputs[k];
                    if (a.length!=b.length || memcmp(a.contents,b.contents,a.length))
                        g3RecordFatal("fixed attachment mismatch job=%llu index=%lu",f->job,k);
                    checked+=compareBytes ? a.length : a.length/4;
                    [set removeAllocation:a];
                    [set removeAllocation:b];
                }
                [set commit];
                baseline=nil;
            }
        }
        if (!i) { variants=changed; binds=sceneBindings; }
        FIXED_REQUIRE(variants==changed && binds==sceneBindings && binds==(f->scene ? 1u : 0u));
        fixedCopy(nil,NO,readback);
        uint32_t *other=readback.contents;
        if (raw) {
            if (!i) memcpy(first.mutableBytes,other,bytes);
            const uint32_t *base=first.bytes;
            unsigned diff=0,liveDiff=0;
            for (unsigned k=0;k<bytes/4;k++) {
                diff+=base[k]!=other[k];
                liveDiff+=pixel[k]!=other[k];
            }
            fprintf(stderr,"fixed raw=%llu index=%u repeat=%u live=%u\n",f->job,i,diff,liveDiff);
            continue;
        }
        if (memcmp(pixel,other,bytes)) {
            unsigned diff=0;
            for (unsigned k=0;k<bytes/4;k++) diff+=pixel[k]!=other[k];
            g3RecordFatal("fixed mismatch job=%llu index=%u live=%u variants=%u sceneBindings=%u",f->job,i,diff,changed,sceneBindings);
        }
        fprintf(stderr,"fixed sample=%llu index=%u arm=%c variants=%u ms=%.6f equal=921600\n",
                f->job,i,variant ? 'B' : 'A',variants,ms);
    }
    if (f->meshPipelines) {
        G3MeshOutputs m=f->meshOutputs;
        FIXED_REQUIRE(checked==4*(m.depthPixels+m.colorPixels)+m.stencilPixels+8ull*m.slots);
        fprintf(stderr,"fixed %s=%llu passes=%u bytes=%lu colorViews=%u draws=%u fields=%u depth=%llu color=%llu stencil=%llu queries=%u\n",
                mode,f->job,variants,checked,__builtin_popcount(f->postSeen),f->meshDraws,f->meshFields,
                m.depthPixels,m.colorPixels,m.stencilPixels,m.slots);
    }
    if (f->shadowCuts) {
        FIXED_REQUIRE(checked==5ull*variants*2048*2048);
        fprintf(stderr,"fixed shadow-pass=%llu joins=%u bytes=%lu colorViews=%u\n",
                f->job,variants,checked,__builtin_popcount(f->postSeen));
    } else if (f->passCuts) {
        FIXED_REQUIRE(checked==(8ull*variants+5ull*f->quadDual)*1280*720);
        fprintf(stderr,"fixed quad-pass=%llu joins=%u bytes=%lu colorViews=%u dual=%u\n",
                f->job,variants,checked,__builtin_popcount(f->postSeen),f->quadDual);
    }
    if (f->quadStreams) {
        FIXED_REQUIRE(checked==(8ull*variants+5ull*f->quadDual)*1280*720);
        fprintf(stderr,"fixed quads=%llu joins=%u bytes=%lu colorViews=%u draws=%lu dual=%u\n",
                f->job,variants,checked,__builtin_popcount(f->postSeen),
                f->quadStreams.length/(G3QuadAttributes*sizeof(uint64_t)),f->quadDual);
    }
    if (f->overlaySingle) {
        FIXED_REQUIRE(checked==variants*13ull*1280*720);
        fprintf(stderr,"fixed %s=%llu joins=%u bytes=%lu colorViews=%u single=%lu dual=%lu\n",
                f->comparePrefix ? "overlay-prefix" : "overlay",f->job,variants,checked,
                __builtin_popcount(f->postSeen),f->overlaySingle.count,f->overlayDual.count);
    }
    if (f->compareParticleDepth) {
        FIXED_REQUIRE(variants<=1 && checked==variants*13u*640*360);
        fprintf(stderr,"fixed particle-depth=%llu joins=%u bytes=%lu colorViews=%u\n",f->job,
                variants,checked,__builtin_popcount(f->postSeen));
    }
    if (f->compareParticles) {
        FIXED_REQUIRE(variants==(f->particleSrgb ? 1u : 0u) && checked==variants*3u*640*360*4);
        fprintf(stderr,"fixed particles=%llu joins=%u bytes=%lu colorViews=%u indexed=%u dual=%u\n",f->job,
                variants,checked,__builtin_popcount(f->postSeen),!!f->particleFirst,!!f->particleDual);
    }
    if (f->compareFills) {
        FIXED_REQUIRE(variants==(f->splitFill ? 1u : 0u) && checked==variants*2u*640*360*4);
        fprintf(stderr,"fixed fills=%llu joins=%u bytes=%lu colorViews=%u\n",f->job,
                variants,checked,__builtin_popcount(f->postSeen));
    }
    if (f->compareExposure) {
        FIXED_REQUIRE(variants==(f->exposurePipeline ? 1u : 0u) && checked==variants*73u*4);
        fprintf(stderr,"fixed exposure=%llu joins=%u bytes=%lu colorViews=%u\n",f->job,
                variants,checked,__builtin_popcount(f->postSeen));
    }
    if (f->compareOutput) {
        FIXED_REQUIRE(variants==(f->outputTarget ? 1u : 0u) && checked==variants*bytes);
        fprintf(stderr,"fixed output=%llu joins=%u bytes=%lu colorViews=%u\n",f->job,
                variants,checked,__builtin_popcount(f->postSeen));
    }
    if (f->compareGrade) {
        FIXED_REQUIRE(variants==(f->gradeTarget ? 1u : 0u) && checked==variants*bytes);
        fprintf(stderr,"fixed grade=%llu copies=%u bytes=%lu colorViews=%u\n",f->job,
                variants,checked,__builtin_popcount(f->postSeen));
    }
    if (f->compareLoads) {
        unsigned *c=f->loadCounts;
        unsigned total=0;
        for (unsigned k=1;k<G3CoverageCount;++k) total+=c[k];
        FIXED_REQUIRE(!f->pendingLoad && variants==total);
        fprintf(stderr,"fixed loads=%llu fill=%u motion=%u depth=%u output=%u composite=%u rays=%u filters=%u checked=%lu\n",f->job,
                c[G3FillColor],c[G3MotionColor],c[G3DepthColor],c[G3OutputColor],
                c[G3CompositeColor],c[G3RayColor],c[G3FilterColor],checked);
    }
    if (f->motionPasses) {
        FIXED_REQUIRE(variants==f->motionPasses.count && checked==variants*640ul*360*9);
        unsigned *inputs=f->motionInputs;
        FIXED_REQUIRE(variants==inputs[0]+inputs[1]+inputs[2]);
        fprintf(stderr,"fixed motion=%llu joins=%u bytes=%lu inputs=%u,%u,%u\n",f->job,variants,checked,
                inputs[0],inputs[1],inputs[2]);
    }
    if (f->depthPosts) {
        unsigned motion=0;
        for (G3FixedDepth *post in f->depthPosts) motion+=post->stencil!=nil;
        FIXED_REQUIRE(variants==f->depthPosts.count && checked==(motion*640ul*360+(variants-motion)*1280ul*720)*9);
        fprintf(stderr,"fixed depth=%llu resolves=%lu motion=%u linear=%u bytes=%lu colorViews=%u\n",f->job,
                f->depthComputes.count,motion,variants-motion,checked,__builtin_popcount(f->postSeen));
    }
    fixedCopy(live,YES,nil);
    fprintf(stderr,"fixed end=%llu sceneBindings=%u\n",f->job,binds);
    fixedFrame=nil;
}
#undef FIXED_REQUIRE
