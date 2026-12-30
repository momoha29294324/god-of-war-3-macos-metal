// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#import "MetalReplay.h"
#import "QueueOrder.h"

enum { G3PredicateLimit=1024 };
typedef struct {
    MTLDrawIndexedPrimitivesIndirectArguments draw;
    uint32_t slot;
} G3PredicateRow;
typedef struct {
    uint32_t used;
    G3PredicateRow rows[G3PredicateLimit];
} G3PredicateDraws;
_Static_assert(sizeof(G3PredicateRow)==24 && offsetof(G3PredicateDraws,rows)==4,
               "g3_predicate_indexed argument layout");

// Reserve the dispatch before the render encoder opens. Only this encoder
// appends rows. The serial producer cannot cut/commit until endEncoding.
static inline BOOL g3BeginPredicateDraws(G3MetalReplay *replay,id<MTLDevice> device,
    id<MTLComputePipelineState> pipeline,id<MTLBuffer> counts,G3Range *range,NSError **error) {
    *range=[replay allocate:sizeof(G3PredicateDraws)];
    if (!range->contents || !range->gpuAddress || !counts || !pipeline) return NO;
    ((G3PredicateDraws *)range->contents)->used=0;
    MTL4ArgumentTableDescriptor *desc=[MTL4ArgumentTableDescriptor new];
    desc.maxBufferBindCount=2;
    id<MTL4ArgumentTable> args=[device newArgumentTableWithDescriptor:desc error:error];
    if (!args) return NO;
    [args setAddress:range->gpuAddress atIndex:0];
    [args setAddress:counts.gpuAddress atIndex:1];
    [replay.residency addAllocation:counts];
    id<MTL4ComputeCommandEncoder> encoder=[replay.commands computeCommandEncoder];
    if (!encoder) return NO;
    orderedCompute(encoder);
    G3_GRAPH(g3ProfileStart(encoder,'C',nil); g3ProfileProgram(encoder,"predicate",0,1,1,1));
    [encoder setComputePipelineState:pipeline];
    [encoder setArgumentTable:args];
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) g3FixedCompute(replay.commands,@[],range->contents,sizeof(G3PredicateDraws));
#endif
    [encoder dispatchThreadgroups:MTLSizeMake(G3PredicateLimit/32,1,1) threadsPerThreadgroup:MTLSizeMake(32,1,1)];
    G3_GRAPH(g3ProfileEnd(encoder,0,'C'));
    [encoder endEncoding];
    [replay encoded:@[counts,args,pipeline]];
    return YES;
}

static inline MTLGPUAddress g3AppendPredicate(G3Range range,unsigned slot,unsigned indices,
                                              unsigned instances,int32_t base,unsigned first) {
    G3PredicateDraws *batch=range.contents;
    if (!batch || batch->used>=G3PredicateLimit) return 0;
    unsigned i=batch->used++;
    batch->rows[i]=(G3PredicateRow){{indices,instances,0,base,first},slot};
    return range.gpuAddress+offsetof(G3PredicateDraws,rows)+i*sizeof(G3PredicateRow);
}
