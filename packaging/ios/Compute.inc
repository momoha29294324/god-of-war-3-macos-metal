// SPDX-License-Identifier: GPL-2.0-or-later
// Embedded compute dispatches. Each connected set of overlapping guest
// buffer ranges gets one Metal allocation so the kernel sees real aliases.
// A dispatch is made synchronous before its writes are copied to guest memory.
#include "ComputeBinding.h"
extern int runtime_memory_write_backing_if_generation(uintptr_t address,const void *data,uint64_t size,
                                                      uint64_t expected,uint64_t *physical);
typedef struct {
    G3ComputeSpan span;
    __strong id<MTLBuffer> data;
} G3ComputeAllocation;

- (BOOL)embeddedCompute:(const G3Draw *)draw error:(NSError **)error {
    if (!draw->shader || !_computeShaders) return NO;
    // CPU-side resource tables must observe all preceding GPU writes.
    if (![self drainFor:G3DispatchInputs error:error] || ![_replay begin:error]) return NO;
    G3ComputeStage stage={0};G3LiveResult live={0};char why[512]={0};
    if (!g3ComputeResolve(_computeShaders,draw->cs,draw->shader,g3LiveRead,NULL,&stage,&live,why,sizeof why)) {
        g3_render_compute_rejection(draw->cs,!strcmp(why,"no compatible offline compute specialization")
                                    ? G3ComputeIncompatible : G3ComputeDescriptor);
        g3RenderLog("gnm-compute-rejected cs=%016llx reason=%s",draw->cs,why);
        return NO;
    }
    id<MTLLibrary> library=g3LiveLibrary(_compiler,_computeLibraries,live,error);
    if (!library) {
        g3_render_compute_rejection(draw->cs,G3ComputeLibrary);
        return NO;
    }
    G3LiveLibrarySlot *slot=&_computeLibraries[live.slot];
    id<MTLComputePipelineState> pipeline=slot->computePipeline;
    if (!pipeline) {
        if (slot->prebaked)
            [_pipelineCache registerPrebakedLibrary:library bytes:live.library length:live.librarySize];
        NSString *key=[NSString stringWithFormat:@"g3_compute_%016llx",draw->cs];
        MTL4ComputePipelineDescriptor *desc=[MTL4ComputePipelineDescriptor new];
        desc.computeFunctionDescriptor=function(library,@"g3_live");
        MTL4PipelineOptions *options=[MTL4PipelineOptions new];
        options.shaderReflection=MTL4ShaderReflectionBindingInfo | MTL4ShaderReflectionBufferTypeInfo;
        desc.options=options;
        pipeline=[_pipelineCache computeForKey:key descriptor:desc error:error];
        int auxLayout=g3LiveAuxLayout(pipeline.reflection.bindings,@"compute",key);
        if (!pipeline || auxLayout==G3AuxInvalid) {
            g3_render_compute_rejection(draw->cs,G3ComputePipeline);
            return NO;
        }
        slot->computeHasPush=auxLayout==G3_AUX_GCN;
        slot->computePipeline=pipeline;
    }
    MTLSize deviceLimit=_device.maxThreadsPerThreadgroup;
    if (!stage.threads[0] || stage.threads[0]>deviceLimit.width ||
        !stage.threads[1] || stage.threads[1]>deviceLimit.height ||
        !stage.threads[2] || stage.threads[2]>deviceLimit.depth) return NO;
    uint64_t threads=(uint64_t)stage.threads[0]*stage.threads[1]*stage.threads[2];
    if (threads>pipeline.maxTotalThreadsPerThreadgroup ||
        __builtin_popcount(stage.writtenBuffers)>1 || __builtin_popcount(stage.writtenImages)>1 ||
        (stage.writtenBuffers && stage.writtenImages)) return NO;

    uint64_t generation=runtime_memory_metal_generation();
    if (generation&1) return NO;
    G3ComputeView view[12]={0};G3ComputeSpan spans[12]={0};G3ComputeAllocation allocation[12]={0};
    for (unsigned i=0;i<stage.buffers;i++) {
        if (stage.flatSlots&(1u<<i)) continue;
        view[i].address=(uintptr_t)stage.bufferAddress[i];
        view[i].bytes=stage.bufferBytes[i];
        if ((stage.writtenBuffers&(1u<<i)) && !view[i].bytes) return NO;
        if (!view[i].bytes) continue;
        uint64_t capacity=0;
        if (!view[i].address || (view[i].address&3) || view[i].bytes>32u*1024*1024 ||
            ![_replay backingCurrent:view[i].address bytes:view[i].bytes]) return NO;
        view[i].fd=runtime_memory_metal_window(view[i].address,view[i].bytes,&view[i].physical,&capacity);
        if (view[i].fd<0 || view[i].physical>capacity || view[i].bytes>capacity-view[i].physical) return NO;
    }
    if (!g3ComputePlan(view,stage.buffers,spans)) return NO;
    for (unsigned i=0;i<stage.buffers;i++) allocation[i].span=spans[i];
    id<MTLResidencySet> residency=_replay.residency;
    id<MTL4CommandBuffer> commands=_replay.commands;
    if (!residency || !commands) return NO;
    NSMutableArray *objects=[NSMutableArray arrayWithObjects:commands,residency,pipeline,library,nil];
    for (unsigned i=0;i<stage.buffers;i++) {
        G3ComputeAllocation *a=&allocation[i];
        if (!a->span.hi) continue;
        a->data=[_device newBufferWithLength:(NSUInteger)(a->span.hi-a->span.lo) options:MTLResourceStorageModeShared];
        if (!a->data.contents) return NO;
        memset(a->data.contents,0,a->data.length);
        [residency addAllocation:a->data];[objects addObject:a->data];
    }
    for (unsigned i=0;i<stage.buffers;i++) {
        if (!view[i].bytes) continue;
        G3ComputeAllocation *a=&allocation[g3ComputeRoot(view,i)];
        if (!g3Read(view[i].address,(uint8_t *)a->data.contents+(view[i].physical-a->span.lo),view[i].bytes)) return NO;
    }
    enum { FlatStart=512, FlatCapacity=4096 };
    _Static_assert(G3_AUX_GCN_SIZE<=FlatStart,"compute AUX overlaps flat buffer");
    if (stage.flatWords>FlatCapacity/sizeof(uint32_t)) return NO;
    id<MTLBuffer> aux=[_device newBufferWithLength:FlatStart+FlatCapacity options:MTLResourceStorageModeShared];
    id<MTLBuffer> dummy=[_device newBufferWithLength:256 options:MTLResourceStorageModeShared];
    MTL4ArgumentTableDescriptor *layout=[MTL4ArgumentTableDescriptor new];
    layout.maxBufferBindCount=stage.buffers+1;
    layout.maxTextureBindCount=stage.images;
    id<MTL4ArgumentTable> table=[_device newArgumentTableWithDescriptor:layout error:error];
    if (!aux.contents || aux.gpuAddress%G3_AUX_ALIGNMENT || !dummy.contents || !table) return NO;
    memset(aux.contents,0,aux.length);memset(dummy.contents,0,dummy.length);
    memcpy((uint8_t *)aux.contents+FlatStart,stage.flat,stage.flatWords*4);
    [table setAddress:aux.gpuAddress atIndex:0];
    G3GcnAux *push=aux.contents;
    for (unsigned i=0;i<stage.buffers;i++) {
        MTLGPUAddress address=dummy.gpuAddress;
        if (stage.flatSlots&(1u<<i)) {
            address=aux.gpuAddress+FlatStart;
            if (slot->computeHasPush && !g3GcnBufferSize(push,i,stage.flatWords*4)) return NO;
        } else if (view[i].bytes) {
            G3ComputeAllocation *a=&allocation[g3ComputeRoot(view,i)];
            address=a->data.gpuAddress+(view[i].physical-a->span.lo);
            if (slot->computeHasPush && !g3GcnBufferSize(push,i,view[i].bytes)) return NO;
        }
        [table setAddress:address atIndex:i+1];
    }
    [residency addAllocation:aux];[residency addAllocation:dummy];
    [objects addObjectsFromArray:@[aux,dummy,table]];

    id<MTLTexture> output=nil;
    uintptr_t outputAddress=0;
    uint64_t outputPhysical=0,outputCapacity=0;
    const size_t outputRow=64*8,outputImage=64*32*8,outputBytes=64*32*16*8;
    if (stage.images) {
        if (draw->cs!=0x40e31a6e952b7ec1ULL || stage.images!=1 || stage.writtenImages!=1 ||
            stage.threads[0]!=8 || stage.threads[1]!=8 || stage.threads[2]!=1 ||
            draw->compute_groups[0]>2 || draw->compute_groups[1]>4 || draw->compute_groups[2]!=1) return NO;
        const uint32_t *t=stage.descriptors+stage.imageAt[0];
        if (((t[1]>>20)&1023)!=0x1cc || t[2]!=0x7c03f || t[3]!=0xa0800977 || t[4]!=0x7e00f) return NO;
        outputAddress=((uintptr_t)t[0] | ((uintptr_t)(t[1]&63)<<32))<<8;
        int fd=runtime_memory_metal_window(outputAddress,outputBytes,&outputPhysical,&outputCapacity);
        if (fd<0 || outputPhysical>outputCapacity || outputBytes>outputCapacity-outputPhysical ||
            ![_replay backingCurrent:outputAddress bytes:outputBytes]) return NO;
        for (unsigned i=0;i<stage.buffers;i++)
            if (view[i].bytes && fd==view[i].fd &&
                g3ComputeOverlap(outputPhysical,outputBytes,view[i].physical,view[i].bytes)) return NO;
        // Earlier compute programs may own an unsynchronized GPU-only volume.
        // Do not guess its contents. Our own volumes were copied back after
        // their last dispatch, so the current guest bytes are authoritative.
        id<MTLTexture> old=G3_SURFACE_GET(outputAddress);
        if (old && old!=_computeSyncedVolumes[@(outputAddress)]) return NO;
        NSMutableData *prior=[NSMutableData dataWithLength:outputBytes];
        if (!g3Read(outputAddress,prior.mutableBytes,outputBytes)) return NO;
        MTLTextureDescriptor *texture=[MTLTextureDescriptor new];
        texture.textureType=MTLTextureType3D;texture.pixelFormat=MTLPixelFormatRGBA16Float;
        texture.width=64;texture.height=32;texture.depth=16;
        texture.storageMode=MTLStorageModeShared;
        texture.usage=MTLTextureUsageShaderRead|MTLTextureUsageShaderWrite|MTLTextureUsagePixelFormatView;
        output=[_device newTextureWithDescriptor:texture];
        if (!output) return NO;
        [output replaceRegion:MTLRegionMake3D(0,0,0,64,32,16) mipmapLevel:0 slice:0
                    withBytes:prior.bytes bytesPerRow:outputRow bytesPerImage:outputImage];
        [residency addAllocation:output];[table setTexture:output.gpuResourceID atIndex:0];
        [objects addObject:output];
    } else if (stage.writtenImages) return NO;
    if (runtime_memory_metal_generation()!=generation) return NO;
    id<MTL4ComputeCommandEncoder> encoder=[commands computeCommandEncoder];
    if (!encoder) return NO;
    orderedCompute(encoder);g3ProfileStart(encoder,'C',nil);
    [encoder setComputePipelineState:pipeline];[encoder setArgumentTable:table];
    G3_GRAPH(g3GraphImage("write",0,output));
    g3ProfileProgram(encoder,"embedded-compute",draw->cs,draw->compute_groups[0],draw->compute_groups[1],draw->compute_groups[2]);
#if defined(G3_HOST_EOP_PROBE)
    if (g3FixedActive()) {
        NSMutableArray *writes=[NSMutableArray array];
        if (output) [writes addObject:output];
        for (unsigned i=0;i<stage.buffers;i++) if ((stage.writtenBuffers&(1u<<i)) && view[i].bytes)
            [writes addObject:allocation[g3ComputeRoot(view,i)].data];
        g3FixedCompute(commands,writes,NULL,0);
    }
#endif
    [encoder dispatchThreadgroups:MTLSizeMake(draw->compute_groups[0],draw->compute_groups[1],draw->compute_groups[2])
           threadsPerThreadgroup:MTLSizeMake(stage.threads[0],stage.threads[1],stage.threads[2])];
    g3ProfileEnd(encoder,0,'C');[encoder endEncoding];[_replay encoded:objects];
    if (![self drainFor:G3DispatchOutputs error:error] || runtime_memory_metal_generation()!=generation) return NO;
    for (unsigned i=0;i<stage.buffers;i++) {
        if (!(stage.writtenBuffers&(1u<<i)) || !view[i].bytes) continue;
        G3ComputeAllocation *a=&allocation[g3ComputeRoot(view,i)];
        const void *data=(const uint8_t *)a->data.contents+(view[i].physical-a->span.lo);
        uint64_t physical=UINT64_MAX;
        if (!runtime_memory_write_backing_if_generation(view[i].address,data,view[i].bytes,generation,&physical) ||
            physical!=view[i].physical) {
            g3_render_compute_rejection(draw->cs,G3ComputeWriteback);
            return NO;
        }
        uint32_t runs[]={0,(uint32_t)view[i].bytes};
        [_replay wroteRuns:runs count:1 physical:&physical];
    }
    if (output) {
        NSMutableData *pixels=[NSMutableData dataWithLength:outputBytes];
        [output getBytes:pixels.mutableBytes bytesPerRow:outputRow bytesPerImage:outputImage
              fromRegion:MTLRegionMake3D(0,0,0,64,32,16) mipmapLevel:0 slice:0];
        uint64_t physical=UINT64_MAX;
        if (!runtime_memory_write_backing_if_generation(outputAddress,pixels.bytes,outputBytes,generation,&physical) ||
            physical!=outputPhysical) {
            g3_render_compute_rejection(draw->cs,G3ComputeWriteback);
            return NO;
        }
        uint32_t runs[]={0,(uint32_t)outputBytes};
        [_replay wroteRuns:runs count:1 physical:&physical];
        [self invalidateColorResolveAt:outputAddress];
        G3_SURFACE_PUT(outputAddress,output);
        if (!_computeSyncedVolumes) _computeSyncedVolumes=[NSMutableDictionary dictionary];
        _computeSyncedVolumes[@(outputAddress)]=output;
    }
    return runtime_memory_metal_generation()==generation;
}
