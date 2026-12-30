// SPDX-License-Identifier: GPL-2.0-or-later
#include <metal_stdlib>
using namespace metal;

// Fetch from the unorm attachment, matching the BGR view of the old copy.
// Keep the guest LUT, sampler, rounding and RGB-only pipeline write mask.
fragment float4 g3_grade_fetch(float4 current [[color(0)]],
                               texture3d<float> lut [[texture(1)]],
                               sampler filter [[sampler(1)]]) {
    float3 uvw=current.bgr*(31.0f/32.0f)+(0.5f/32.0f);
    return lut.sample(filter,uvw).bgra;
}
