// SPDX-License-Identifier: GPL-2.0-or-later
#include <metal_stdlib>
using namespace metal;

// The input is the unswizzled RG16Float allocation (peak, mean).
// Keep each weighted add in float, including the guest row grouping.
static float four(float4 v) {
    return ((v.x+v.y)+v.z)+v.w;
}

// On Apple M2, RG16Float render stores truncate finite luminance toward
// zero. In contrast, the ordinary half conversion can round up. Move back
// one representable value only in that case, including for subnormals.
static half narrow(float x) {
    half h=half(x);
    return float(h)>x ? as_type<half>(ushort(as_type<ushort>(h)-1)) : h;
}

kernel void g3_exposure_tail(texture2d<float,access::read> image [[texture(0)]],
                             texture2d<half,access::write> blocks [[texture(1)]],
                             texture2d<half,access::write> result [[texture(2)]],
                             uint2 pos [[thread_position_in_threadgroup]]) {
    // One 8 x 9 group. Each output pixel reduces one 5 x 5 region.
    // The guest triangle flips Y in each of the two passes.
    threadgroup half2 values[9][8];
    threadgroup float2 rows[9];
    uint2 base=uint2(pos.x,8-pos.y)*5;
    float peak=0, mean=0;
    #pragma unroll
    for (uint y=0; y<5; ++y) {
        float4 row;
        #pragma unroll
        for (uint x=0; x<4; ++x) {
            float2 v=image.read(base+uint2(x,y)).rg;
            peak=max(peak,v.x);
            row[x]=v.y;
        }
        float2 last=image.read(base+uint2(4,y)).rg;
        peak=max(peak,last.x);
        mean=(mean+four(row*(1.f/25.f)))+last.y*(1.f/25.f);
    }
    // Preserve the intermediate texture and its half rounding even when
    // the second reduction consumes it directly from threadgroup memory.
    half2 pixel=half2(peak,narrow(mean));
    blocks.write(half4(pixel,0,1),pos);
    // The 1x1 draw samples at v=0.5 with offsets -4/9 through +4/9.
    // Accumulate in physical block order. The source flip is already in base.
    values[pos.y][pos.x]=pixel;
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (pos.x==0) {
        float4 a,b;
        peak=0;
        #pragma unroll
        for (uint i=0;i<4;++i) {
            float2 l=float2(values[pos.y][i]), r=float2(values[pos.y][i+4]);
            peak=max(peak,max(l.x,r.x));
            a[i]=l.y;
            b[i]=r.y;
        }
        rows[pos.y]=float2(peak,four(a*(1.f/72.f))+four(b*(1.f/72.f)));
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    if (all(pos==uint2(0))) {
        float2 total=rows[0];
        #pragma unroll
        for (uint i=1;i<9;++i)
            total=float2(max(total.x,rows[i].x),total.y+rows[i].y);
        result.write(half4(half2(total.x,narrow(total.y)),0,1),uint2(0));
    }
}
