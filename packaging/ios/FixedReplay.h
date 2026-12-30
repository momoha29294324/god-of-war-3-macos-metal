// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#if defined(G3_HOST_EOP_PROBE)
#include <stdint.h>
void g3FixedBegin(uint64_t job, uint64_t bytes);
#ifdef __OBJC__
#import <Metal/Metal.h>
NSData *g3FixedLibrary(NSURL *url);
BOOL g3FixedActive(void);
BOOL g3FixedCompareDepth(void);
BOOL g3FixedCompareGrade(void);
BOOL g3FixedCompareOutput(void);
BOOL g3FixedCompareFills(void);
BOOL g3FixedCompareParticles(void);
void g3FixedParticles(id<MTLTexture> srgb,id<MTLRenderPipelineState> pipeline);
void g3FixedParticleStep(id<MTL4CommandBuffer> commands,BOOL dual);
BOOL g3FixedCompareOverlay(void);
BOOL g3FixedComparePrefix(void);
BOOL g3FixedCompareMeshes(void);
void g3FixedMesh(id<MTLRenderPipelineState> packed,id<MTLRenderPipelineState> separate,unsigned fields);
BOOL g3FixedCompareQuads(void);
BOOL g3FixedCompareCut(BOOL shadow);
void g3FixedPassCut(id<MTL4CommandBuffer> commands);
void g3FixedQuad(id<MTLRenderPipelineState> packed,id<MTLRenderPipelineState> separate,const uint64_t *addresses);
void g3FixedOverlayPipeline(id<MTLRenderPipelineState> merged,id<MTLRenderPipelineState> split);
void g3FixedOverlayStep(id<MTL4CommandBuffer> commands,BOOL dual);
void g3FixedSplitFill(id<MTLRenderPipelineState> original);
BOOL g3FixedCompareExposure(void);
BOOL g3FixedUsesPostColor(void);
void g3FixedExposure(id<MTL4CommandBuffer> commands,id<MTLComputePipelineState> pipeline,
                     id<MTLTexture> src,id<MTLTexture> blocks,id<MTLTexture> result);
void g3FixedOutput(id<MTL4CommandBuffer> commands,id<MTLTexture> target);
void g3FixedGrade(id<MTL4CommandBuffer> commands,id<MTLTexture> target,id<MTLTexture> copy,
                  id<MTLRenderPipelineState> original,id<MTLRenderPipelineState> fetch);
void g3FixedDepthCompute(id<MTL4CommandBuffer> commands);
void g3FixedDepthPost(id<MTL4CommandBuffer> commands,id<MTLRenderPipelineState> pipeline,
                      id<MTLTexture> source,id<MTLTexture> stencil,id<MTLTexture> plane,id<MTLTexture> mask);
void g3FixedMotionJoin(id<MTL4CommandBuffer> commands,unsigned images);
BOOL g3FixedPostLoad(id<MTL4CommandBuffer> commands,id<MTLTexture> target,unsigned kind);
void g3FixedVariant(id<MTLRenderPipelineState> original,id<MTLRenderPipelineState> grey);
void g3FixedPostColor(id<MTL4CommandBuffer> commands,id<MTLResidencySet> set,unsigned slot,id<MTLTexture> t);
void g3FixedScene(id<MTLTexture> texture);
void g3FixedVideo(id<MTLTexture> target);
void g3FixedCompute(id<MTL4CommandBuffer> commands,NSArray *outputs,void *arguments,size_t length);
#endif
#endif
