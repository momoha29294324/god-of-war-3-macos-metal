// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

// Wire fields shared by the SPIR-V emitter, Metal host and offline AIR audit.
// X(member index, shader name, scalar/vector type, byte offset, array length
//   or zero, host member). Buffer offsets are bytes packed into Metal vectors.
// Change the version when a layout changes. IDs are local to that version.
#define G3_AUX_VERSION 1
#define G3_AUX_NONE 0
#define G3_AUX_SCENE 1
#define G3_AUX_GCN 2
#define G3_AUX_ALIGNMENT 16
#define G3_AUX_SCENE_SIZE 656
#define G3_AUX_GCN_SIZE 288

#define G3_AUX_SCENE_FIELDS(X) \
    X(XOffsetIndex, xoffset, float, 0, 0, viewport[0]) \
    X(YOffsetIndex, yoffset, float, 4, 0, viewport[1]) \
    X(XScaleIndex, xscale, float, 8, 0, viewport[2]) \
    X(YScaleIndex, yscale, float, 12, 0, viewport[3]) \
    X(UdRegsIndex+0, ud_regs0, uint4, 16, 0, userData[0]) \
    X(UdRegsIndex+1, ud_regs1, uint4, 32, 0, userData[4]) \
    X(UdRegsIndex+2, ud_regs2, uint4, 48, 0, userData[8]) \
    X(UdRegsIndex+3, ud_regs3, uint4, 64, 0, userData[12]) \
    X(BufOffsetIndex+0, buf_offsets0, uint4, 80, 0, bufferOffsets[0]) \
    X(BufOffsetIndex+1, buf_offsets1, uint4, 96, 0, bufferOffsets[4]) \
    X(BufOffsetIndex+2, buf_offsets2, uint2, 112, 0, bufferOffsets[8]) \
    X(MotionParamIndex, motion_param, uint, 120, 0, motionParam) \
    X(SceneSizeIndex, scene_size, uint, 124, 0, sceneSize) \
    X(SceneBaseIndex, logical_scene_size, uint, 128, 0, logicalSceneSize) \
    X(ImageSizesIndex, logical_image_sizes, uint, 132, 128, logicalImageSizes)

#define G3_AUX_GCN_FIELDS(X) \
    X(0, xoffset, float, 0, 0, viewport[0]) \
    X(1, yoffset, float, 4, 0, viewport[1]) \
    X(2, xscale, float, 8, 0, viewport[2]) \
    X(3, yscale, float, 12, 0, viewport[3]) \
    X(4, buf_offsets0, uint4, 16, 0, buf_offsets[0]) \
    X(5, buf_offsets1, uint4, 32, 0, buf_offsets[16]) \
    X(6, buf_offsets2, uint2, 48, 0, buf_offsets[32]) \
    X(7, buf_sizes, uint, 56, 56, buf_sizes)
