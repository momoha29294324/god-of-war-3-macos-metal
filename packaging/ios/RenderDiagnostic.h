// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "GnmStop.h"
#include <string.h>

// The first failure of each shader stage is retained for the current boot.
void g3_render_shader_failure(bool fragment,unsigned long long program,const char *reason,const char *detail);
void g3_render_compute_failure(unsigned long long program,bool wrongStage);
typedef enum {
    G3ComputeIncompatible, G3ComputeDescriptor, G3ComputeLibrary,
    G3ComputePipeline, G3ComputeWriteback, G3ComputeDispatch
} G3ComputeRejection;
void g3_render_compute_rejection(unsigned long long program,G3ComputeRejection reason);
void g3_render_indexed_resource_failure(bool fragment,unsigned long long vs,unsigned long long ps,
                                        unsigned variant,unsigned line,unsigned op,unsigned index,int expected,int actual);
typedef enum {
    G3DepthAttachmentOK, G3DepthAttachmentMissing, G3DepthAttachmentFormat,
    G3DepthAttachmentStale, G3DepthAttachmentTooSmall,
    G3DepthAttachmentColorExtent, G3DepthAttachmentSampleCount
} G3DepthAttachmentRejection;
typedef enum {
    G3DepthOwnerUnchecked, G3DepthOwnerValid, G3DepthOwnerUnregistered,
    G3DepthOwnerInvalidated, G3DepthOwnerPendingWrite, G3DepthOwnerMappingUnstable,
    G3DepthOwnerRemapped
} G3DepthOwnerState;
typedef enum {
    G3DualFinish, G3DualSubmit, G3DualBegin, G3DualPrimary, G3DualFormat, G3DualPipeline,
    G3DualParams, G3DualScene, G3DualSecond, G3DualAlias, G3DualOwner, G3DualSamples,
    G3DualView, G3DualResolve, G3DualLayout, G3DualRead, G3DualDetile, G3DualUpload,
    G3DualExtent, G3DualCommands, G3DualFragment, G3DualVertex, G3DualEncoder
} G3DualStage;
const char *g3_render_dual_failure(G3DualStage stage,unsigned width,unsigned height,unsigned pitch,
                                   unsigned samples,G3DepthOwnerState owner);
void g3_render_dual_report(char *out,unsigned capacity);
const char *g3_depth_owner_reason(G3DepthOwnerState owner);
typedef enum {
    G3ColorNoWrite, G3ColorTargetStore, G3ColorWriteback, G3ColorLabel, G3ColorDMA,
    G3ColorExposure, G3ColorFragmented, G3ColorOwnerMismatch
} G3ColorInvalidation;
typedef struct { G3DepthOwnerState owner; G3ColorInvalidation cause; } G3ColorStatus;
typedef enum {
    G3IxNone,
    G3IxVideoInactive, G3IxDrawCallbackMissing, G3IxTargetAddress, G3IxTargetDimensions,
    G3IxVideoExtent, G3IxTargetUnmapped, G3IxDrawCallback, G3IxReplaySubmit,
    G3IxReplayBegin, G3IxVertexLayout, G3IxFragmentLayout, G3IxClipConversion,
    G3IxExposureState, G3IxColorMask, G3IxColorFormat, G3IxVideoTarget,
    G3IxBlendTarget, G3IxSurfaceOwner, G3IxSurfaceUnsupportedSamples,
    G3IxSurfaceSize, G3IxSurfaceAllocation, G3IxSurfaceRegistration, G3IxSurfaceSamples,
    G3IxSurfaceExtent, G3IxExposureFormat, G3IxPrimaryView, G3IxSecondaryMissing,
    G3IxSecondaryExtent, G3IxSecondarySamples, G3IxSecondaryFormat, G3IxSecondaryView,
    G3IxDepthAttachment, G3IxStencilOperations, G3IxDepthState, G3IxNoAttachments,
    G3IxExposureFeedback, G3IxDepthClear, G3IxFinishPass, G3IxSplitPass,
    G3IxGlyphPass, G3IxUniformSnapshot, G3IxVertexTable, G3IxFragmentTable,
    G3IxResidency, G3IxTransformUpload, G3IxIndexBuffer, G3IxIndexBounds,
    G3IxAttributeAddress, G3IxAttributeStride, G3IxAttributeBounds, G3IxAttributeFormat,
    G3IxAttributeMode, G3IxVertexStream, G3IxOverlayUpload, G3IxPrimaryBlend,
    G3IxSecondaryBlend, G3IxPipeline, G3IxAuxiliaryLayout, G3IxReflectionLayout,
    G3IxExposureVertex, G3IxVertexBinding, G3IxFragmentBinding, G3IxCommandBuffer,
    G3IxVisibilityBuffer, G3IxPredicateSetup, G3IxRenderEncoder, G3IxStencilReference,
    G3IxPredicateState, G3IxPredicateArguments, G3IxGlyphFinish, G3IxFeedbackFinish,
    G3IxCount
} G3IndexedStage;
typedef enum { G3IxBootstrap, G3IxScreen, G3IxGeometry } G3IndexedSite;
typedef struct {
    G3IndexedStage stage;
    G3ColorStatus status;
    unsigned count,hostSamples,width,height,textureWidth,textureHeight,samples;
} G3SurfaceFailure;
struct G3Draw;
void g3_render_indexed_scene(unsigned width,unsigned height,unsigned msaa);
const char *g3_indexed_stage_name(G3IndexedStage stage);
void g3_render_indexed_failure(const struct G3Draw *draw,G3IndexedStage stage,G3IndexedSite site,
                               unsigned line,const G3SurfaceFailure *surface);
const char *g3_color_invalidation_reason(G3ColorInvalidation cause);
void g3_render_color_attachment_failure(bool secondary,G3ColorStatus status,unsigned long long vs,
                                        unsigned long long ps,unsigned line,unsigned width,unsigned height,unsigned samples);
typedef enum {
    G3DepthBasesUncaptured, G3DepthBasesSame, G3DepthBasesDifferent,
    G3DepthBaseReadMissing, G3DepthBaseWriteMissing, G3DepthBasesMissing
} G3DepthBaseRelation;
// Liverpool context offsets: DB_Z_READ_BASE, DB_Z_WRITE_BASE, DB_Z_INFO.
static inline G3DepthBaseRelation g3_depth_base_relation(unsigned readBase,unsigned writeBase) {
    if(!readBase) return writeBase ? G3DepthBaseReadMissing : G3DepthBasesMissing;
    if(!writeBase) return G3DepthBaseWriteMissing;
    return readBase==writeBase ? G3DepthBasesSame : G3DepthBasesDifferent;
}
typedef struct {
    G3DepthBaseRelation bases;
    unsigned guestSamples;
    bool testsDepth,writesDepth;
} G3LiverpoolDepthReceipt;
// This reads only the register words already consumed by Geometry. It
// describes the packet; it does not choose or validate either attachment.
static inline G3LiverpoolDepthReceipt g3_liverpool_depth_receipt(const uint32_t *context) {
    return (G3LiverpoolDepthReceipt){
        g3_depth_base_relation(context[0x12],context[0x14]),
        1u<<((context[0x10]>>2)&3),
        (context[0x200]&2)!=0,
        (context[0x200]&6)==6
    };
}
const char *g3_depth_bases_text(G3DepthBaseRelation relation);
static inline const char *g3_depth_access_text(bool tests,bool writes) {
    return !tests ? "disabled" : writes ? "write-enabled" : "read-only";
}
typedef struct { unsigned width,height,samples,format; } G3AttachmentInfo;
typedef struct {
    G3AttachmentInfo depth,color;
    unsigned drawWidth,drawHeight;
    G3DepthOwnerState owner;
    G3AttachmentInfo readSide;
    G3DepthBaseRelation bases;
    unsigned guestDepthSamples;
    bool depthTests,depthWrites;
} G3DepthAttachmentInfo;
static inline G3DepthAttachmentRejection g3_depth_attachment_check(bool present,bool formatOK,bool valid,
                                                                  bool tooSmall,bool colorExtent,bool sampleMismatch) {
    if(!present) return G3DepthAttachmentMissing;
    if(!formatOK) return G3DepthAttachmentFormat;
    if(!valid) return G3DepthAttachmentStale;
    if(tooSmall) return G3DepthAttachmentTooSmall;
    if(colorExtent) return G3DepthAttachmentColorExtent;
    if(sampleMismatch) return G3DepthAttachmentSampleCount;
    return G3DepthAttachmentOK;
}
const char *g3_depth_attachment_reason(G3DepthAttachmentRejection reason);
void g3_render_depth_attachment_failure(G3DepthAttachmentRejection reason,unsigned long long vs,unsigned long long ps,
                                        unsigned line,const G3DepthAttachmentInfo *info);
// Prepare only once per serial submitted job, before the packet walker.
void g3_render_depth_begin_job(uint64_t job);
uint64_t g3_render_depth_commit_stop(const char *reason,uint64_t job,const G3GnmStop *packet);
void g3_render_shader_reset(void);
void g3_render_shader_report(char *out,unsigned capacity);
void g3_render_stop_report(char *out,unsigned capacity,uint64_t depthReceipt);

static inline bool g3_render_readback_enabled(const char *value) { return value && !strcmp(value,"1"); }
