// SPDX-License-Identifier: GPL-2.0-or-later
#include <metal_stdlib>
using namespace metal;

kernel void g3_video_gamma(texture2d<float,access::read> scene [[texture(0)]],
                           texture2d<float,access::write> output [[texture(1)]],
                           constant float &gamma [[buffer(0)]],
                           uint2 p [[thread_position_in_grid]]) {
    float4 color=scene.read(p);
    output.write(float4(pow(max(color.rgb,0.0f),float3(gamma)),color.a),p);
}

// Single-sample specialization of Display.metal::g3_read_depth.
kernel void g3_read_depth_single(depth2d<float, access::read> z [[texture(0)]],
                                 texture2d<uint, access::read> stencil [[texture(1)]],
                                 texture2d<float, access::write> depthOut [[texture(2)]],
                                 texture2d<float, access::write> maskOut [[texture(3)]],
                                 uint2 p [[thread_position_in_grid]]) {
    float d = z.read(p);
    float mask = float(stencil.read(p).x) / 255.0f;
    depthOut.write(float4(d, 0, 0, 1), p);
    maskOut.write(float4(mask), p);
}

// Experimental host upload helper. Compile this utility offline into the
// normal Metal 4 supplemental library; no runtime source compiler.
static uint g3_ps4_morton_bits(uint x) {
    return (x&1)|((x&2)<<1)|((x&4)<<2);
}
kernel void g3_ps4_material_detile(device const uint *src [[buffer(0)]],
                                   device uint *dst [[buffer(1)]],
                                   constant uint4 &p [[buffer(2)]],
                                   uint2 xy [[thread_position_in_grid]]) {
    if (xy.x>=p.x || xy.y>=p.y) return;
    uint i=64*((xy.y/8)*p.z+xy.x/8)+g3_ps4_morton_bits(xy.x)+(g3_ps4_morton_bits(xy.y)<<1);
    dst[xy.y*p.w+xy.x]=src[i];
}
