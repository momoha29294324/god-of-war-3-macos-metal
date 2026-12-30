// SPDX-License-Identifier: MIT
// Metal 4 port of nxnative nvn_fg_flow.inc. See third_party/nxnative/README.md.
#pragma once
#import "QueueOrder.h"
#import <mach-o/getsect.h>
#import <mach-o/ldsyms.h>

// v1.5.4 fgwarp shader and dispatch parameters from upstream
// 100a5f2fe9e5ec6425ac80c54e3ea555ca089baf (MIT; see fgwarp.LICENSE).
// Own the history here; capture, GPU completion, and presentation are shared.
typedef struct { int32_t radius, coarse, patch, sub; float lambda, zbias; int32_t gx, gy; } FgwParams;
enum { FW_LUMA, FW_DOWN, FW_SEARCH, FW_MED, FW_CONF, FW_PIN, FW_PICK, FW_WARP };
@interface FgFlow : NSObject { @public
    id<MTLComputePipelineState> pipe[8];
    id<MTLTexture> history[3], pyramid[3][5], mv[5], filtered, confidence, pinned, picked;
    id<MTLBuffer> parameters[3];
    NSUInteger widths[5], heights[5];
    uint64_t seq[3];
    int top;
    id<MTLResidencySet> resident;
    id<MTL4ArgumentTable> args; // Metal snapshots bindings at dispatch.
}
@end
@implementation FgFlow
@end
static id<MTLTexture> fg_flow_tex(id<MTLDevice> device, MTLPixelFormat format, NSUInteger w, NSUInteger h) {
    MTLTextureDescriptor *desc = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format width:w height:h mipmapped:NO];
    desc.storageMode = MTLStorageModePrivate;
    desc.usage = MTLTextureUsageShaderRead | MTLTextureUsageShaderWrite;
    return [device newTextureWithDescriptor:desc];
}
static id<MTLLibrary> g3FlowLibrary(id<MTLDevice> device, NSError **error) {
    unsigned long length=0;
    const void *bytes=getsectiondata(&_mh_execute_header,"__TEXT","__g3flow",&length);
    if (!bytes || !length) return nil;
    dispatch_data_t data=dispatch_data_create(bytes,length,nil,^{});
    return [device newLibraryWithData:data error:error];
}

static FgFlow *fg_flow_create(id<MTLDevice> device, id<MTL4Compiler> compiler, id<MTLLibrary> lib,
                           NSUInteger w, NSUInteger h, BOOL vectorsOnly, NSError **error) {
    MTLPixelFormat format=MTLPixelFormatBGRA8Unorm;
    FgFlow *flow = [FgFlow new];
    flow->resident=[device newResidencySetWithDescriptor:[MTLResidencySetDescriptor new] error:error];
    if (!flow->resident) return nil;
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxTextureBindCount=5;
    layout.maxBufferBindCount=1;
    flow->args=[device newArgumentTableWithDescriptor:layout error:error];
    if (!flow->args) return nil;
    NSArray *names = @[@"fgw_luma0", @"fgw_down2", @"fgw_search", @"fgw_median", @"fgw_conf", @"fgw_pin", @"fgw_pick", @"fgw_interp"];
    for (int i = 0; i < (vectorsOnly ? FW_PICK : 8); ++i) {
        MTL4LibraryFunctionDescriptor *fn=[MTL4LibraryFunctionDescriptor new];
        fn.library=lib;
        fn.name=names[i];
        MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];
        desc.computeFunctionDescriptor=fn;
        flow->pipe[i]=[compiler newComputePipelineStateWithDescriptor:desc compilerTaskOptions:nil error:error];
        if (!flow->pipe[i]) return nil;
    }
    NSUInteger lw = (w + 3)/4, lh = (h + 3)/4;
    for (int l = 0; l < 5; ++l) {
        flow->widths[l] = lw; flow->heights[l] = lh;
        if (lw >= 12 && lh >= 8) flow->top = l;
        flow->mv[l] = fg_flow_tex(device, MTLPixelFormatRG16Float, lw, lh);
        if (!flow->mv[l]) return nil;
        for (int k = 0; k < 3; ++k) {
            flow->pyramid[k][l] = fg_flow_tex(device, MTLPixelFormatR16Float, lw, lh);
            if (!flow->pyramid[k][l]) return nil;
        }
        lw = (lw + 1)/2; lh = (lh + 1)/2;
    }
    for (int k = 0; k < 3; ++k) {
        if (!vectorsOnly) flow->history[k] = fg_flow_tex(device, format, w, h);
        flow->parameters[k] = [device newBufferWithLength:256 * 8 options:MTLResourceStorageModeShared];
        if ((!vectorsOnly && !flow->history[k]) || !flow->parameters[k]) return nil;
        *(FgwParams *)((char *)flow->parameters[k].contents + 7 * 256) =
            (FgwParams){0, 0, 0, 30, .6f, 1.2f, 0, 0};
        for (int l = 0; l <= flow->top; ++l) {
            FgwParams *p = (void *)((char *)flow->parameters[k].contents + l * 256);
            *p = (FgwParams){l == flow->top ? (int)MIN(4, MAX(flow->widths[l]/4, 2)) : 1, l != flow->top, 1, l == 0, .02f, .005f, 0, 0};
        }
    }
    lw = flow->widths[0]; lh = flow->heights[0];
    flow->filtered = fg_flow_tex(device, MTLPixelFormatRG16Float, lw, lh);
    flow->confidence = fg_flow_tex(device, MTLPixelFormatR16Float, lw, lh);
    flow->pinned = fg_flow_tex(device, MTLPixelFormatRG16Float, lw, lh);
    if (!vectorsOnly) flow->picked = fg_flow_tex(device, MTLPixelFormatRGBA32Float, (w + 1)/2, (h + 1)/2);
    if (!flow->filtered || !flow->confidence || !flow->pinned || (!vectorsOnly && !flow->picked)) return nil;
    for (int l=0;l<5;l++) {
        [flow->resident addAllocation:flow->mv[l]];
        for (int k=0;k<3;k++) [flow->resident addAllocation:flow->pyramid[k][l]];
    }
    for (int k=0;k<3;k++) {
        if (!vectorsOnly) [flow->resident addAllocation:flow->history[k]];
        [flow->resident addAllocation:flow->parameters[k]];
    }
    [flow->resident addAllocation:flow->filtered];
    [flow->resident addAllocation:flow->confidence];
    [flow->resident addAllocation:flow->pinned];
    if (!vectorsOnly) [flow->resident addAllocation:flow->picked];
    [flow->resident commit];
    return flow;
}
static inline FgFlow *fg_flow_new(id<MTLDevice> device,id<MTL4Compiler> compiler,id<MTLLibrary> lib,
                                  NSUInteger w,NSUInteger h,NSError **error) {
    return fg_flow_create(device,compiler,lib,w,h,NO,error);
}

static BOOL fg_flow_dispatch(id<MTL4CommandBuffer> cb, FgFlow *f, int step,
                             id<MTLTexture> a, id<MTLTexture> b, id<MTLTexture> c,
                             id<MTLTexture> d, id<MTLTexture> e, int slot, int param,
                             NSUInteger w, NSUInteger h) {
    id<MTL4ComputeCommandEncoder> cmd = [cb computeCommandEncoder];
    if (!cmd) return NO;
    orderedCompute(cmd);
    [cmd setComputePipelineState:f->pipe[step]];
    [f->args setTexture:a.gpuResourceID atIndex:0];
    [f->args setTexture:b.gpuResourceID atIndex:1];
    if (c) [f->args setTexture:c.gpuResourceID atIndex:2];
    if (d) [f->args setTexture:d.gpuResourceID atIndex:3];
    if (e) [f->args setTexture:e.gpuResourceID atIndex:4];
    if (param >= 0) [f->args setAddress:f->parameters[slot].gpuAddress+param*256 atIndex:0];
    [cmd setArgumentTable:f->args];
    [cmd dispatchThreads:MTLSizeMake(w, h, 1) threadsPerThreadgroup:MTLSizeMake(16, 8, 1)];
    [cmd endEncoding];
    return YES;
}
static int fg_flow_encode(id<MTL4CommandBuffer> cb, FgFlow *f, id<MTLTexture> input, id<MTLTexture> output,
                          uint64_t seq, int64_t previous, int reset) {
    BOOL vectorsOnly=!f->picked;
    // Match the upstream history-slot order. Parameter slot reuse is serialized by
    // the same in-order command queue; immutable search args need no CPU rewriting.
    if (reset) memset(f->seq, 0, sizeof(f->seq));
    int k = seq % 3, p = (k + 2)%3, p2 = (k + 1)%3;
    [cb useResidencySet:f->resident];
    // Temporal scaling only needs the luma history and the pinned field.
    // Keep full-resolution history exclusively for frame interpolation.
    if (!vectorsOnly) {
        id<MTL4ComputeCommandEncoder> blit = [cb computeCommandEncoder];
        if (!blit) return -1;
        orderedCompute(blit);
        [blit copyFromTexture:input toTexture:f->history[k]];
        [blit endEncoding];
    }
    if (!fg_flow_dispatch(cb, f, FW_LUMA, input, f->pyramid[k][0], nil, nil, nil, k, -1, f->widths[0], f->heights[0])) return -1;
    for (int l = 1; l < 5; ++l)
        if (!fg_flow_dispatch(cb, f, FW_DOWN, f->pyramid[k][l-1], f->pyramid[k][l], nil, nil, nil, k, -1, f->widths[l], f->heights[l])) return -1;
    f->seq[k] = seq;
    if ((!output && !vectorsOnly) || seq < 2 || previous != (int64_t)(seq - 1) || f->seq[p] != seq - 1) return 0;
    if (seq < 3 || f->seq[p2] != seq - 2) p2 = p;
    // The coarsest search ignores its predictor. Bind a distinct read-only texture.
    for (int l = f->top; l >= 0; --l)
        if (!fg_flow_dispatch(cb, f, FW_SEARCH, f->pyramid[k][l], f->pyramid[p][l],
                         l == f->top ? f->filtered : f->mv[l+1], f->mv[l], nil, k, l, f->widths[l], f->heights[l])) return -1;
    NSUInteger lw = f->widths[0], lh = f->heights[0];
    if (!fg_flow_dispatch(cb, f, FW_MED, f->mv[0], f->filtered, nil, nil, nil, k, -1, lw, lh)) return -1;
    // Slot 6 has both writable global-motion output and constant pick parameters.
    // Encode GPU initialization to avoid overwriting an in-flight CPU buffer.
    id<MTL4ComputeCommandEncoder> clear = [cb computeCommandEncoder];
    if (!clear) return -1;
    orderedCompute(clear);
    [clear copyFromBuffer:f->parameters[k] sourceOffset:7 * 256 toBuffer:f->parameters[k] destinationOffset:6 * 256 size:sizeof(FgwParams)];
    [clear endEncoding];
    if (!fg_flow_dispatch(cb, f, FW_CONF, f->pyramid[k][0], f->pyramid[p][0], f->filtered, f->confidence, nil, k, 6, lw, lh)) return -1;
    if (!fg_flow_dispatch(cb, f, FW_PIN, f->filtered, f->confidence, f->pinned, nil, nil, k, -1, lw, lh)) return -1;
    if (vectorsOnly) return 1;
    if (!fg_flow_dispatch(cb, f, FW_PICK, f->history[p], f->history[k], f->pinned, f->picked, nil,
                     k, 6, f->picked.width, f->picked.height)) return -1;
    if (!fg_flow_dispatch(cb, f, FW_WARP, f->history[p], f->history[k], f->picked, output, f->history[p2],
                     k, -1, output.width, output.height)) return -1;
    return 1;
}
