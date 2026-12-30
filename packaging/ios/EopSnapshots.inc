// SPDX-License-Identifier: GPL-2.0-or-later
// Private immutable copies made at the ordered guest EOP. A pending/reading
// allocation is never a victim; saturation falls back rather than waiting.
@interface G3EopSnapshot : NSObject {
@public
    id<MTLTexture> image;
    G3ObservedWriter writer;
    BOOL textured;
    unsigned state; // 0 free, 1 encode/pending, 2 ready, 3 claimed, 4 poisoned
}
@end
@implementation G3EopSnapshot
@end

@interface G3EopSnapshots : NSObject {
    G3EopSnapshot *_entries[4];
    uint64_t _issued;
}
- (G3EopSnapshot *)reserve:(G3ObservedWriter)w source:(id<MTLTexture>)source;
- (void)complete:(G3EopSnapshot *)e key:(uint64_t)key ok:(BOOL)ok;
- (G3EopSnapshot *)claim:(G3ObservedWriter)w;
- (void)releaseRead:(G3EopSnapshot *)e key:(uint64_t)key ok:(BOOL)ok;
@end
@implementation G3EopSnapshots
- (G3EopSnapshot *)reserve:(G3ObservedWriter)w source:(id<MTLTexture>)source {
    if (!w.job || !w.storage || !w.write || w.slot>=16 || source.sampleCount!=1 ||
        source.pixelFormat!=MTLPixelFormatBGRA8Unorm_sRGB || !source.width || !source.height ||
        source.width>1280 || source.height>720) return nil;
    @synchronized(self) {
        if (_issued==UINT64_MAX) return nil;
        int best=-1;
        for (int i=0;i<4;i++) {
            G3EopSnapshot *e=_entries[i];
            if (!e || !e->state) { best=i; break; }
            if (e->state==2 && (best<0 || e->writer.snapshot<_entries[best]->writer.snapshot)) best=i;
        }
        if (best<0) return nil;
        G3EopSnapshot *e=_entries[best];
        if (!e) _entries[best]=e=[G3EopSnapshot new];
        if (!e || e->state==1 || e->state==3 || e->state==4) return nil;
        if (!e->image || e->image.width!=source.width || e->image.height!=source.height) {
            MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:source.pixelFormat
                            width:source.width height:source.height mipmapped:NO];
            d.storageMode=MTLStorageModePrivate;
            d.usage=MTLTextureUsageShaderRead|MTLTextureUsagePixelFormatView;
            e->image=[source.device newTextureWithDescriptor:d];
            if (!e->image) return nil;
        }
        w.snapshot=++_issued; e->writer=w; e->state=1;
        return e;
    }
}
- (void)complete:(G3EopSnapshot *)e key:(uint64_t)key ok:(BOOL)ok {
    @synchronized(self) { if (e && e->writer.snapshot==key && e->state==1) e->state=ok ? 2 : 4; }
}
- (G3EopSnapshot *)claim:(G3ObservedWriter)w {
    if (!w.snapshot) return nil;
    @synchronized(self) {
        for (int i=0;i<4;i++) {
            G3EopSnapshot *e=_entries[i];
            if (e && e->state==2 && e->writer.snapshot==w.snapshot && e->writer.slot==w.slot &&
                e->writer.job==w.job && e->writer.write==w.write && e->writer.storage==w.storage) {
                e->state=3; return e;
            }
        }
        return nil;
    }
}
- (void)releaseRead:(G3EopSnapshot *)e key:(uint64_t)key ok:(BOOL)ok {
    @synchronized(self) { if (e && e->writer.snapshot==key && e->state==3) e->state=ok ? 0 : 4; }
}
@end
