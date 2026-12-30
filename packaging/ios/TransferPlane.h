// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import <Metal/Metal.h>
#include <string.h>

// The serial transfer worker retires the dispatch before either view is
// reused. Never borrow a live render target based only on a matching VA.
typedef struct {
    id<MTLTexture> __strong input, output;
    uint32_t pixel;
} G3TransferPlane;

static inline BOOL g3TransferPlanePrepare(G3TransferPlane *plane,id<MTLDevice> device,
                                          unsigned w,unsigned h,uint32_t pixel) {
    if (!w || !h || (uint64_t)w*h>5u*1024*1024/4) return NO;
    const NSUInteger row=(NSUInteger)w*4;
    if (plane->input.width!=w || plane->input.height!=h) {
        MTLPixelFormat format=MTLPixelFormatRGBA8Uint;
        NSUInteger align=[device minimumLinearTextureAlignmentForPixelFormat:format];
        if (!align || row%align) return NO;
        MTLTextureDescriptor *d=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                             width:w height:h mipmapped:NO];
        d.storageMode=MTLStorageModeShared;
        id<MTLTexture> views[2];
        for (unsigned i=0;i<2;i++) {
            id<MTLBuffer> buffer=[device newBufferWithLength:row*h options:MTLResourceStorageModeShared];
            d.usage=i ? MTLTextureUsageShaderWrite : MTLTextureUsageShaderRead;
            views[i]=[buffer newTextureWithDescriptor:d offset:0 bytesPerRow:row];
            if (!views[i] || !views[i].buffer.contents) return NO;
        }
        plane->input=views[0];
        plane->output=views[1];
    } else if (pixel==plane->pixel) return YES;
    memset_pattern4(plane->input.buffer.contents,&pixel,row*h);
    plane->pixel=pixel;
    return YES;
}

// Compare the actual result after the GPU fence. Unwritten columns may
// contain arbitrary bytes from an earlier dispatch and are never consumed.
static inline BOOL g3TransferPlaneMatches(const G3TransferPlane *plane,MTLRegion region) {
    const NSUInteger x=region.origin.x,y=region.origin.y,w=region.size.width,h=region.size.height;
    if (!w || !h || region.origin.z || region.size.depth!=1 ||
        x>=plane->input.width || w>plane->input.width-x ||
        y>=plane->input.height || h>plane->input.height-y) return NO;
    const uint8_t *in=plane->input.buffer.contents,*out=plane->output.buffer.contents;
    NSUInteger pitch=plane->input.bufferBytesPerRow;
    // Input is uniform, so even a shifted source has this same row.
    for (NSUInteger row=y;row<y+h;row++)
        if (memcmp(in+row*pitch+x*4,out+row*pitch+x*4,w*4)) return NO;
    return YES;
}
