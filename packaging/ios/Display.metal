#include <metal_stdlib>
using namespace metal;

struct Vertex {
    float4 position [[position]];
    float2 uv;
};

vertex Vertex g3_screen_vertex(uint i [[vertex_id]],
                               constant float2 &crop [[buffer(0)]]) {
    const float2 st = float2((i << 1) & 2, i & 2);
    return {float4(st * float2(2, -2) + float2(-1, 1), 0, 1),
            (st - 0.5) * crop + 0.5};
}

fragment half4 g3_screen_fragment(Vertex in [[stage_in]],
                                   texture2d<half> source [[texture(0)]]) {
    constexpr sampler s(filter::linear, address::clamp_to_edge);
    return half4(source.sample(s, in.uv).rgb, 1);
}

// The translated depth prepass samples two ordinary texture2d<float>
// arguments. Resolve sample zero from the guest's two-plane MSAA surface,
// matching the console's point fetch. Preserve stencil as a normalized mask.
kernel void g3_read_depth(depth2d_ms<float, access::read> z [[texture(0)]],
                          texture2d_ms<uint, access::read> stencil [[texture(1)]],
                          texture2d<float, access::write> depthOut [[texture(2)]],
                          texture2d<float, access::write> maskOut [[texture(3)]],
                          uint2 p [[thread_position_in_grid]]) {
    float d = z.read(p, 0);
    float mask = float(stencil.read(p, 0).x) / 255.0f;
    depthOut.write(float4(d, 0, 0, 1), p);
    maskOut.write(float4(mask), p);
}
