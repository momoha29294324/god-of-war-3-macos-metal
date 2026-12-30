// SPDX-License-Identifier: GPL-2.0-or-later
#include <metal_stdlib>
using namespace metal;

// The fullscreen vertex stage still uses the original three clip positions.
// The 36 motion constants are UV scale/offset and two column-major matrices.
struct DepthPost {
    float4 color [[color(0)]];
    float depth [[depth(any)]];
};

struct MotionScene {
    uint prefix[31];
    uint physical, logical;
};

static float2 extent(uint size) {
    return float2(size & 65535u, size >> 16);
}

fragment DepthPost g3_motion_from_depth(float4 position [[position]],
                                        constant MotionScene &scene [[buffer(0)]],
                                        constant float4 *c [[buffer(2)]],
                                        depth2d<float> depth [[texture(0)]],
                                        texture2d<uint> stencil [[texture(1)]],
                                        sampler pointZ [[sampler(0)]],
                                        sampler pointS [[sampler(1)]]) {
    float2 pixel = position.xy * (extent(scene.logical) / extent(scene.physical));
    float2 uv = c[0].xy * pixel + c[0].zw;
    // Only the point fetch is biased. Reconstruct the position with the
    // original UV, including the guest Y flip and [-1,1] depth convention.
    float2 tap = uv - 0.0001f;
    float z = depth.sample(pointZ, tap);
    bool visible = stencil.sample(pointS, tap).x >= 128u;
    float2 clip = float2(2.f * uv.x - 1.f, 1.f - 2.f * uv.y);
    // Keep the guest addition order and both perspective divides. Even
    // world.w after the first divide can differ from 1 by one ULP.
    float4 world = c[1] * clip.x + (c[2] * clip.y + (c[3] * (2.f*z - 1.f) + c[4]));
    world *= 1.f / world.w;
    float3 prev = c[5].xyw * world.x + (c[6].xyw * world.y +
                 (c[7].xyw * world.z + c[8].xyw * world.w));
    float2 v = prev.xy * (1.f / prev.z) - clip;
    float speed = precise::sqrt(v.y*v.y + v.x*v.x);
    if (speed > 0.0001f) v = (v * min(1.f, speed * 10.f)) * (1.f / speed);
    return {float4(1.f, 0.5f * v.yx + 0.5f, 1.f), visible ? z : 1.f};
}

fragment DepthPost g3_linear_from_depth(float4 position [[position]],
                                        constant float4 &c [[buffer(2)]],
                                        depth2d<float, access::read> depth [[texture(0)]]) {
    // g3PostDepthCoordinates has established a shared physical pixel grid.
    float z = depth.read(uint2(position.xy));
    float linear = -c.w * (1.f / ((2.f*z - c.z) - 1.f));
    return {float4(linear), z};
}
