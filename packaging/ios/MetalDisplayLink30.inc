// SPDX-License-Identifier: GPL-2.0-or-later
// Imported inside G3Screen's iOS Play implementation. Only main accesses
// link ownership/phase. The ring monitor binds the exact selected snapshot
// through existing GPU event waits; never fetch a drawable under that lock.
- (BOOL)wantsHost30:(MTKView *)view scene:(G3MobileState)scene {
    return scene.active && self.showVideo && self.mobilePresentationFPSCap==30 && !self.frameGeneration &&
           view.window && view.drawableSize.width>0 && view.drawableSize.height>0 &&
           [view.layer isKindOfClass:CAMetalLayer.class] && _displayRing;
}

- (void)stopMobileCappedPresentation {
#if G3_PLAY_ASPECT
    [self stopFrameGeneration];
#endif
    [_host30 invalidate];
    _host30=nil;
    _host30Phase=(G3Link30Phase){0};
    // Outstanding submitted drawables retain their Metal resources and
    // still release their admission slot on feedback, even across epochs.
}

- (BOOL)host30Pending {
    @synchronized(_displayRing) {
        return g3Link30Pending(_host30Phase,_displayRing->picture);
    }
}

// Called for new content, slot retirement and after consuming a staged drawable.
// Start asynchronously only for genuinely pending content; never under the ring lock.
- (void)prefetchHost30:(G3MetalDisplay30 *)driver {
    if (driver!=_host30 || !driver.fallback || driver.fallbackDrawable ||
        _host30InFlight>=G3Link30MaxInFlight) return;
    const G3MobileState scene=g3_mobile_state();
    if (driver.generation==scene.generation && [self wantsHost30:driver.view scene:scene] &&
        [self host30Pending]) [driver acquireFallbackDrawable];
}

- (void)armHost30Watch:(G3MetalDisplay30 *)driver {
    if (driver.watchdog || !driver.metal || ![self host30Pending]) return;
    driver.watchdog=YES;
    __weak G3Screen *screen=self;
    __weak G3MetalDisplay30 *weakDriver=driver;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW,800*NSEC_PER_MSEC),dispatch_get_main_queue(),^{
        G3MetalDisplay30 *current=weakDriver;
        if (current) [screen host30Watch:current];
    });
}
- (void)host30Watch:(G3MetalDisplay30 *)driver {
    driver.watchdog=NO;
    const G3MobileState scene=g3_mobile_state();
    if (driver!=_host30 || !driver.metal || scene.generation!=driver.generation ||
        ![self wantsHost30:driver.view scene:scene] || ![self host30Pending]) return;
    if (g3NxNow()-driver.lastUsable>=800*NSEC_PER_MSEC) {
        [driver startFallback];
        [self prefetchHost30:driver];
        driver.targets=(G3Link30Targets){0};
        // Retain the previous target validation: transitions must not
        // submit two copies into one physical display period.
        if (_pacing) g3_mobile_log("present-driver 30 mode=display-link-fallback reason=metal-no-drawable");
    } else [self armHost30Watch:driver];
}
- (void)requestMobilePresentation:(MTKView *)view retained:(BOOL)retained {
    const G3MobileState scene=g3_mobile_state();
#if G3_PLAY_ASPECT
    CGSize pixels=view.drawableSize;
    atomic_store(&_outputPixels,g3PackScene((G3PlayExtent){(unsigned)pixels.width,(unsigned)pixels.height}));
    if (_fgRetiring) return;
    if (self.frameGeneration && [self requestFrameGeneration:view]) return;
#endif
    const BOOL wanted=[self wantsHost30:view scene:scene];
    if (_host30 && (!wanted || _host30.view!=view || _host30.layer!=view.layer || _host30.generation!=scene.generation))
        [self stopMobileCappedPresentation];
    if (!wanted) { if (!g3LayerLeased((CAMetalLayer *)view.layer)) requestDraw(view); return; }
    if (!_host30 && g3LayerLeased((CAMetalLayer *)view.layer)) return;
    if (!_host30) {
        G3MetalDisplay30 *driver=[G3MetalDisplay30 new];
        driver.screen=self; driver.view=view; driver.layer=(CAMetalLayer *)view.layer;
        driver.generation=scene.generation;
        driver.lastUsable=g3NxNow();
        _host30=driver;
        g3Link30Invalidate(&_host30Phase);
        const BOOL metal=[driver startMetal];
        if (!metal) [driver startFallback];
        if (_pacing) g3_mobile_log("present-driver 30 mode=%s",metal ? "metal-display-link" : "display-link-fallback");
    }
    if (retained) g3Link30Invalidate(&_host30Phase);
    [self armHost30Watch:_host30];
    [self prefetchHost30:_host30];
}

- (void)host30Tick:(G3MetalDisplay30 *)driver drawable:(id<CAMetalDrawable>)drawable target:(CFTimeInterval)target interval:(CFTimeInterval)interval {
    if (driver!=_host30) return;
    const G3MobileState scene=g3_mobile_state();
    MTKView *view=driver.view;
    if (driver.generation!=scene.generation || driver.layer!=view.layer || ![self wantsHost30:view scene:scene]) {
        [self stopMobileCappedPresentation];
        return;
    }
    const CGSize size=view.drawableSize;
    if (driver.metal && drawable && drawable.texture.width==(NSUInteger)size.width &&
        drawable.texture.height==(NSUInteger)size.height && isfinite(target) && target>0) driver.lastUsable=g3NxNow();
    if (!g3Link30Observe(&_host30Phase,target,interval)) return;
    if (_pacing) {
        G3Link30Targets sampled=driver.targets;
        if (_host30Phase.bridged) ++sampled.bridged;
        if (g3Link30TargetNote(&sampled,target)) {
            g3_mobile_log("present-driver-targets scene=%llu mode=%s callbacks=%u rate=%.2f max_gap_ms=%.2f bridged=%u",
                          (unsigned long long)scene.generation,driver.metal ? "metal-display-link" : "display-link-fallback",
                          sampled.count,(sampled.count-1)/(sampled.last-sampled.first),sampled.maxGap*1000.0,sampled.bridged);
            sampled=(G3Link30Targets){0};
        }
        driver.targets=sampled;
    }
    if (![self host30Pending]) { driver.fallbackDrawable=nil; return; }
    if (!drawable) [self prefetchHost30:driver];
    if (!_host30Phase.lastTarget) {
        @synchronized(_displayRing) {
            BOOL pair=[_displayRing nextPicture:self.frameBuffering]<_displayRing->picture;
            if (g3Link30Prime(&_host30Phase,self.frameBuffering,pair,target)) return;
        }
    }
    if (!g3Link30Due(_host30Phase,target)) {
        if (_pacing) [self pacingEvent:G3PaceCap scene:scene.generation];
        return;
    }
    if (_host30InFlight>=G3Link30MaxInFlight) return;
    if (_pacing) [self pacingEvent:G3PaceOpportunity scene:scene.generation];
    if (!drawable || drawable.texture.width!=(NSUInteger)size.width || drawable.texture.height!=(NSUInteger)size.height) {
        if (_pacing) [self pacingEvent:G3PaceNoDrawable scene:scene.generation];
        [self armHost30Watch:driver];
        return;
    }
    driver.fallbackDrawable=nil;
    unsigned requestHz=0;
    @synchronized(_displayRing) {
        const uint64_t picture=[_displayRing nextPicture:self.frameBuffering];
        id<MTLTexture> source=[_displayRing textureForPicture:picture];
        if (!source || !g3Link30Pending(_host30Phase,picture)) return;
        ++_host30InFlight;
        __weak G3Screen *weak=self;
        if ([self submitViewDrawable:drawable explicitSource:source retire:^{
            dispatch_async(dispatch_get_main_queue(),^{
                G3Screen *owner=weak;
                if (owner && owner->_host30InFlight) --owner->_host30InFlight;
                if (owner) [owner prefetchHost30:owner->_host30];
            });
        }]) {
            if (driver.metal && picture!=_host30Phase.picture && _host30Phase.lastTarget>0) {
                G3Link30Cadence cadence=driver.cadence;
                const uint64_t copies=picture>_host30Phase.picture ? picture-_host30Phase.picture : 0;
                requestHz=g3Link30Request(&cadence,target-_host30Phase.lastTarget,copies);
                driver.cadence=cadence;
            }
            g3Link30Admit(&_host30Phase,picture,target);
        }
    }
    if (requestHz) {
        driver.metal.preferredFrameRateRange=CAFrameRateRangeMake(requestHz,requestHz,requestHz);
        driver.targets=(G3Link30Targets){0};
        if (_pacing) g3_mobile_log("present-driver-cadence scene=%llu request_hz=%u cap=30",
                                  (unsigned long long)scene.generation,requestHz);
    }
    [self prefetchHost30:driver];
}
