// SPDX-License-Identifier: GPL-2.0-or-later
#include <metal_stdlib>
using namespace metal;

// Match the guest point fetch in g3_read_depth[_single]. Do not average
// samples or reduce precision when the consumer needs only the Z plane.
kernel void g3_depth_only_msaa(depth2d_ms<float, access::read> z [[texture(0)]],
                               texture2d<float, access::write> depthOut [[texture(1)]],
                               uint2 p [[thread_position_in_grid]]) {
    depthOut.write(float4(z.read(p, 0), 0, 0, 1), p);
}

kernel void g3_depth_only_single(depth2d<float, access::read> z [[texture(0)]],
                                 texture2d<float, access::write> depthOut [[texture(1)]],
                                 uint2 p [[thread_position_in_grid]]) {
    depthOut.write(float4(z.read(p), 0, 0, 1), p);
}

// A visibility slot holds a 64-bit sample count. Keep all indexed draw
// arguments intact except instanceCount for an empty query. The CPU fills
// the batch before this command buffer can be committed.
kernel void g3_predicate_indexed(device uint *batch [[buffer(0)]],
                                 device const uint2 *counts [[buffer(1)]],
                                 uint i [[thread_position_in_grid]]) {
    if (i>=batch[0]) return;
    device uint *row=batch+1+6*i;
    uint2 count=counts[row[5]];
    if ((count.x|count.y)==0) row[1]=0;
}

// Work on display codes after guest gamma. A common RGB gain keeps hue
// and leaves black and any pixel with a channel >= 80% alone. The peak
// response m*(1 + boost*(1 - m/.8)^3) is monotone for all four levels.
static inline float4 g3_display_color(float4 v,float4 settings) {
    float3 rgb=pow(max(v.rgb,0.f),float3(settings.x));
    float peak=max(rgb.r,max(rgb.g,rgb.b));
    float w=max(1.f-1.25f*peak,0.f);
    rgb*=1.f+settings.y*w*w*w;
    if (settings.z!=1.f) rgb=(rgb-.5f)*settings.z+.5f;
    if (settings.w!=1.f) {
        float gray=dot(rgb,float3(.2126f,.7152f,.0722f));
        rgb=mix(float3(gray),rgb,settings.w);
    }
    return float4(saturate(rgb),v.a);
}

// Embedded in Play so existing external graphics images stay usable.
kernel void g3_video_color(texture2d<float,access::read> scene [[texture(0)]],
                           texture2d<float,access::write> output [[texture(1)]],
                           constant float4 &settings [[buffer(0)]],uint2 p [[thread_position_in_grid]]) {
    output.write(g3_display_color(scene.read(p),settings),p);
}

// The scene is the original unorm VideoOut view, before its fixed-size
// resolve. Menus and decoded movie frames without geometry are one plane.
kernel void g3_temporal_inputs(texture2d<float,access::read> scene [[texture(0)]],
                               texture2d<float,access::read> plane [[texture(1)]],
                               texture2d<float,access::write> color [[texture(2)]],
                               texture2d<float,access::write> depth [[texture(3)]],
                               constant float4 *params [[buffer(0)]],uint2 p [[thread_position_in_grid]]) {
    color.write(g3_display_color(scene.read(p),params[0]),p);
    depth.write(params[1].x ? plane.read(p) : float4(1),p);
}

// The matcher measures current-to-previous displacement in quarter-size
// pixels. Remove viewport jitter from motion before passing it to MetalFX.
kernel void g3_temporal_vectors(texture2d<float> field [[texture(0)]],
                                texture2d<float,access::write> motion [[texture(1)]],
                                constant float4 &params [[buffer(0)]],uint2 p [[thread_position_in_grid]]) {
    constexpr sampler s(coord::pixel,filter::linear,address::clamp_to_edge);
    float2 v=0;
    if (params.x) {
        v=field.sample(s,(float2(p)+.5f)*.25f).xy*4.f;
        if (any(v!=0.f)) v-=params.yz;
    }
    motion.write(float4(v,0,0),p);
}
