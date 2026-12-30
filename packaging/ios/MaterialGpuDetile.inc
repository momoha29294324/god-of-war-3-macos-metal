// SPDX-License-Identifier: GPL-2.0-or-later
#import "FrameGraph.h"
// Inspired by PS4 Native's guarded upload lane (40062a1, Draw.mm 6602–6633).
// The kernel below implements this project's existing Thin1D RGBA8 Morton
// formula, on the same immutable CPU snapshot as the fallback.
- (unsigned)g3UploadMaterial:(id<MTLTexture>)image address:(uintptr_t)address
                         size:(NSUInteger)size width:(unsigned)w height:(unsigned)h tiles:(unsigned)tiles {
    if (_pass) return 1;  // Never insert an encoder into a live render pass.
    id<MTL4CommandBuffer> commands=_replay.commands;
    id<MTLResidencySet> set=_replay.residency;
    if (!commands || !set) return 2;
    if (!_ps4DetilePipe && _supplement) {
        MTL4ComputePipelineDescriptor *pd=[MTL4ComputePipelineDescriptor new];
        pd.computeFunctionDescriptor=function(_supplement,@"g3_ps4_material_detile");
        _ps4DetilePipe=[_compiler newComputePipelineStateWithDescriptor:pd compilerTaskOptions:nil error:NULL];
    }
    id<MTLComputePipelineState> pipeline=_ps4DetilePipe;
    if (!pipeline) return 3;
    const unsigned row=((w*4+255)&~255u);
    id<MTLBuffer> src=[_device newBufferWithLength:size options:MTLResourceStorageModeShared];
    id<MTLBuffer> dst=[_device newBufferWithLength:(NSUInteger)row*h options:MTLResourceStorageModePrivate];
    uint32_t p[]={w,h,tiles,row/4};
    id<MTLBuffer> params=[_device newBufferWithBytes:p length:sizeof p options:MTLResourceStorageModeShared];
    MTL4ArgumentTableDescriptor *desc=[MTL4ArgumentTableDescriptor new];
    desc.maxBufferBindCount=3;
    id<MTL4ArgumentTable> table=[_device newArgumentTableWithDescriptor:desc error:NULL];
    if (!src || !dst || !params || !table || !g3Read(address,src.contents,size)) return 4;
    [table setAddress:src.gpuAddress atIndex:0];
    [table setAddress:dst.gpuAddress atIndex:1];
    [table setAddress:params.gpuAddress atIndex:2];
    id<MTL4ComputeCommandEncoder> e=[commands computeCommandEncoder];
    if (!e) return 5;
    [set addAllocation:src];
    [set addAllocation:dst];
    [set addAllocation:params];
    [set addAllocation:image];
    orderedCompute(e);
    G3_GRAPH(g3ProfileStart(e,'C',nil); g3ProfileProgram(e,"detile",0,w,h,1));
    [e setComputePipelineState:pipeline];
    [e setArgumentTable:table];
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) g3FixedCompute(commands,@[dst],NULL,0);
#endif
    [e dispatchThreadgroups:MTLSizeMake((w+7)/8,(h+7)/8,1) threadsPerThreadgroup:MTLSizeMake(8,8,1)];
    G3_GRAPH(g3ProfileEnd(e,0,'C'));
    [e endEncoding];
    [_replay encoded:@[commands,set,src,dst,params,table,pipeline,image]];
    e=[commands computeCommandEncoder];
    if (!e) return 5;
    orderedCompute(e);
    G3_GRAPH(g3ProfileStart(e,'B',nil); g3GraphImage("write",0,image));
    [e copyFromBuffer:dst sourceOffset:0 sourceBytesPerRow:row sourceBytesPerImage:0
        sourceSize:MTLSizeMake(w,h,1) toTexture:image destinationSlice:0 destinationLevel:0
        destinationOrigin:MTLOriginMake(0,0,0)];
    G3_GRAPH(g3ProfileEnd(e,0,'B'));
    [e endEncoding];
    [_replay encoded:@[commands,set,dst,image]];
    return 0;
}
