// SPDX-License-Identifier: GPL-2.0-or-later
#import "PlayOutput.h"
#import "SpatialOutput.h"
#import "QueueOrder.h"
#include <assert.h>

static void checkModes(id<MTLDevice> device) {
    MTKView *view=[[MTKView alloc] initWithFrame:CGRectMake(0,0,912,420) device:device];
    view.paused=YES;
    view.enableSetNeedsDisplay=YES;
    CGSize native=view.preferredDrawableSize;
    assert(native.width>0 && native.height>0);
    assert([g3OutputLabel(0) isEqual:@"原生"]);
    assert([g3OutputLabel(1080) isEqual:@"1080p"]);
    const unsigned ascending[]={360,432,540,720,900,1080,0};
    assert(G3OutputModeCount==sizeof(ascending)/sizeof(*ascending));
    for (unsigned i=0;i<G3OutputModeCount;++i) {
        unsigned h=g3OutputHeights[i];
        assert(h==ascending[i]);
        g3ApplyOutput(view,h);
        if (!h) {
            assert(view.autoResizeDrawable && CGSizeEqualToSize(native,view.drawableSize));
            continue;
        }
        assert(!view.autoResizeDrawable);
        assert(view.drawableSize.height==h && view.drawableSize.width==round(912.0*h/420));
    }
    assert(!g3SpatialExtent(1564,720,1172,540).width);
    assert(!g3SpatialExtent(1564,720,1564,720).width);
    G3PlayExtent full=g3SpatialExtent(1564,720,2345,1080);
    assert(full.width==2346 && full.height==1080);
}

static void checkScale(id<MTLDevice> device) {
    assert([MTLFXSpatialScalerDescriptor supportsMetal4FX:device]);
    NSError *error=nil;
    id<MTL4Compiler> compiler=[device newCompilerWithDescriptor:[MTL4CompilerDescriptor new] error:&error];
    id<MTL4CommandQueue> queue=[device newMTL4CommandQueue];
    id<MTL4CommandAllocator> allocator=[device newCommandAllocator];
    id<MTL4CommandBuffer> commands=[device newCommandBuffer];
    assert(compiler && queue && allocator && commands);
    MTLTextureDescriptor *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:1564 height:720 mipmapped:NO];
    desc.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite|MTLTextureUsageRenderTarget;
    desc.storageMode=MTLStorageModeShared;
    id<MTLTexture> source=[device newTextureWithDescriptor:desc];
    assert(source);
    G3PlayExtent extent=g3SpatialExtent(1564,720,2346,1080);
    id<MTL4FXSpatialScaler> fx=g3SpatialScaler(nil,compiler,source,extent,&error);
    assert(fx && fx.fence && !error && fx.outputTexture.storageMode==MTLStorageModePrivate);
    assert(g3SpatialScaler(fx,compiler,source,extent,&error)==fx);
    desc.width=extent.width;
    desc.height=extent.height;
    id<MTLTexture> readback=[device newTextureWithDescriptor:desc];
    id<MTLResidencySet> set=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:&error];
    [set addAllocation:source];
    [set addAllocation:fx.outputTexture];
    [set addAllocation:readback];
    [set commit];
    size_t pitch=4*source.width;
    uint8_t *data=malloc(pitch*source.height);
    for (unsigned i=0;i<2;++i) {
        for (unsigned y=0;y<source.height;++y) {
            memset(data+y*pitch,i ? 200 : 40,pitch/2);
            memset(data+y*pitch+pitch/2,i ? 40 : 200,pitch/2);
        }
        [source replaceRegion:MTLRegionMake2D(0,0,source.width,source.height) mipmapLevel:0
                    withBytes:data bytesPerRow:pitch];
        [commands beginCommandBufferWithAllocator:allocator];
        [commands useResidencySet:set];
        fx.colorTexture=source;
        [fx encodeToCommandBuffer:commands];
        id<MTL4ComputeCommandEncoder> copy=[commands computeCommandEncoder];
        orderedCompute(copy);
        [copy copyFromTexture:fx.outputTexture toTexture:readback];
        [copy endEncoding];
        [commands endCommandBuffer];
        dispatch_semaphore_t done=dispatch_semaphore_create(0);
        MTL4CommitOptions *options=[MTL4CommitOptions new];
        [options addFeedbackHandler:^(id<MTL4CommitFeedback> feedback) {
            assert(!feedback.error);
            dispatch_semaphore_signal(done);
        }];
        const id<MTL4CommandBuffer> batch[]={commands};
        [queue commit:batch count:1 options:options];
        assert(!dispatch_semaphore_wait(done,dispatch_time(DISPATCH_TIME_NOW,5*NSEC_PER_SEC)));
        uint8_t left[4],right[4];
        [readback getBytes:left bytesPerRow:4 fromRegion:MTLRegionMake2D(300,500,1,1) mipmapLevel:0];
        [readback getBytes:right bytesPerRow:4 fromRegion:MTLRegionMake2D(2000,500,1,1) mipmapLevel:0];
        assert(abs((int)left[0]-(i ? 200 : 40))<5 && abs((int)right[0]-(i ? 40 : 200))<5);
        [allocator reset];
    }
    free(data);
}

int main(void) {
    @autoreleasepool {
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();
        assert(device);
        checkModes(device);
        checkScale(device);
    }
}
