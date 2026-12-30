// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <MetalFX/MetalFX.h>
#include "PlayAspect.h"

// Scale both axes uniformly for MetalFX. The final display triangle maps
// the entire intermediate texture to the live picture, just as for linear.
static inline G3PlayExtent g3SpatialExtent(unsigned iw,unsigned ih,unsigned w,unsigned h) {
    if (!iw || !ih || w<=iw || h<=ih) return (G3PlayExtent){0};
    double scale=fmax((double)w/iw,(double)h/ih);
    return (G3PlayExtent){(unsigned)round(iw*scale),(unsigned)round(ih*scale)};
}

// Only the presentation thread configures this scaler. VideoOut is already
// gamma-corrected BGRA8. Sample it directly, without an extra input copy.
static inline id<MTL4FXSpatialScaler> g3SpatialScaler(id<MTL4FXSpatialScaler> cached,
        id<MTL4Compiler> compiler,id<MTLTexture> source,G3PlayExtent size,NSError **error) {
    if (cached && cached.inputWidth==source.width && cached.inputHeight==source.height &&
        cached.colorTextureFormat==source.pixelFormat &&
        cached.outputWidth==size.width && cached.outputHeight==size.height) return cached;
    MTLFXSpatialScalerDescriptor *desc=[MTLFXSpatialScalerDescriptor new];
    desc.inputWidth=source.width;
    desc.inputHeight=source.height;
    desc.outputWidth=size.width;
    desc.outputHeight=size.height;
    desc.colorTextureFormat=source.pixelFormat;
    desc.outputTextureFormat=MTLPixelFormatBGRA8Unorm;
    desc.colorProcessingMode=MTLFXSpatialScalerColorProcessingModePerceptual;
    id<MTL4FXSpatialScaler> scaler=[desc newSpatialScalerWithDevice:source.device compiler:compiler];
    if (scaler && (source.usage & scaler.colorTextureUsage)==scaler.colorTextureUsage) {
        MTLTextureDescriptor *out=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:desc.outputTextureFormat
            width:size.width height:size.height mipmapped:NO];
        out.storageMode=MTLStorageModePrivate;
        out.usage=scaler.outputTextureUsage | MTLTextureUsageShaderRead;
        scaler.outputTexture=[source.device newTextureWithDescriptor:out];
        // Give MetalFX a fence for its internal encoders. Metal 4 API
        // validation on macOS 26 also requires this synchronization path.
        scaler.fence=[source.device newFence];
        if (scaler.outputTexture && scaler.fence) {
            scaler.outputTexture.label=@"MetalFX spatial output";
            scaler.inputContentWidth=source.width;
            scaler.inputContentHeight=source.height;
            return scaler;
        }
    }
    if (error) *error=[NSError errorWithDomain:@"GOW3.MetalFX" code:1 userInfo:@{
        NSLocalizedDescriptionKey:[NSString stringWithFormat:@"Metal 4 MetalFX setup failed for %lu×%lu → %u×%u",
            (unsigned long)source.width,(unsigned long)source.height,size.width,size.height]}];
    return nil;
}
