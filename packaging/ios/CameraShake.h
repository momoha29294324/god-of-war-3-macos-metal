// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef G3_CAMERA_SHAKE_H
#define G3_CAMERA_SHAKE_H
#include <simd/simd.h>
#include <string.h>

// Only the four local CameraShake vectors, before composition with CameraSway
// and the base camera. Keep rotation rigid even at intermediate strengths.
static inline void g3ScaleCameraShake(float *x, float *y, float *z, float *position, unsigned percent) {
    if (percent >= 100) return;
    float *columns[] = {x, y, z, position};
    simd_float4x4 result = matrix_identity_float4x4;
    if (percent) {
        simd_float4x4 shake;
        for (unsigned i = 0; i < 4; ++i)
            memcpy(&shake.columns[i], columns[i], sizeof(simd_float4));
        const float scale = percent / 100.0f;
        const simd_quatf identity = simd_quaternion(0.f, 0.f, 0.f, 1.f);
        result = simd_matrix4x4(simd_slerp(identity, simd_quaternion(shake), scale));
        result.columns[3].xyz = shake.columns[3].xyz * scale;
    }
    for (unsigned i = 0; i < 4; ++i)
        memcpy(columns[i], &result.columns[i], sizeof(simd_float4));
}
#endif
