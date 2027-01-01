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

// Per-pixel motion for the frame interpolator, in pixels, pointing at the
// previous picture. The game's half-size velocity plane stores
// 0.5*direction*min(1,10*speed)+0.5 in B (X) and G (Y), in clip units.
// Rebuild the camera part from depth without that limit and 8-bit steps, and
// keep the stored value only where a moving object differs from the camera.
struct GameMotion { float4 c[9]; };
static inline float2 cameraMotion(constant float4 *m,float4 world,float2 clip) {
    float3 to=m[0].xyw*world.x+(m[1].xyw*world.y+(m[2].xyw*world.z+m[3].xyw*world.w));
    return to.z>0.f ? to.xy/to.z-clip : float2(0);
}
template<typename D> static inline void gameMotion(D depth,texture2d<float,access::read> velocity,depth2d<float,access::read> half_,
        texture2d<float,access::write> motionOut,texture2d<float,access::write> depthOut,
        constant GameMotion &m,uint2 p) {
    float2 size(motionOut.get_width(),motionOut.get_height());
    float2 uv=(float2(p)+.5f)/size;
    float z=float4(depth.read(min(uint2(uv*float2(depth.get_width(),depth.get_height())),
                                  uint2(depth.get_width(),depth.get_height())-1))).x;
    float2 clip(2.f*uv.x-1.f,1.f-2.f*uv.y);
    float4 world=m.c[1]*clip.x+(m.c[2]*clip.y+(m.c[3]*(2.f*z-1.f)+m.c[4]));
    world*=1.f/world.w;
    float2 v=cameraMotion(m.c+5,world,clip);
    float speed=length(v);
    float2 expected=speed>1e-4f ? v*(min(1.f,speed*10.f)/speed) : float2(0);
    // Take the half-size sample that lies on this pixel's surface, so that an
    // object's motion does not spill over the background around its outline.
    int2 count(velocity.get_width(),velocity.get_height()),corner=int2(floor(uv*float2(count)-.5f));
    int2 best(0);
    float gap=INFINITY;
    for (int k=0;k<4;++k) {
        int2 at=clamp(corner+int2(k&1,k>>1),int2(0),count-1);
        float d=abs(half_.read(uint2(at))-z);
        if (d<gap) { gap=d; best=at; }
    }
    bool surface=gap<.08f*(1.0004f-z);
    float2 stored=velocity.read(uint2(best)).bg*2.f-1.f;
    // Drawn objects store the opposite direction (previous to current). The
    // game's blur is symmetric and never notices. Drawn scenery that agrees
    // with the camera keeps the precise value too.
    if (surface && min(distance(stored,expected),distance(-stored,expected))>.03f)
        v=stored*-max(.1f,length(stored)>.98f ? speed : 0.f);
    motionOut.write(float4(v*float2(.5f,-.5f)*size,0,0),p);
    depthOut.write(float4(z,0,0,1),p);
}
kernel void g3_game_motion_depth(depth2d<float,access::read> depth [[texture(0)]],
        texture2d<float,access::read> velocity [[texture(1)]],texture2d<float,access::write> motionOut [[texture(2)]],
        texture2d<float,access::write> depthOut [[texture(3)]],depth2d<float,access::read> half_ [[texture(4)]],constant GameMotion &m [[buffer(0)]],
        uint2 p [[thread_position_in_grid]]) { gameMotion(depth,velocity,half_,motionOut,depthOut,m,p); }
kernel void g3_game_motion_color(texture2d<float,access::read> depth [[texture(0)]],
        texture2d<float,access::read> velocity [[texture(1)]],texture2d<float,access::write> motionOut [[texture(2)]],
        texture2d<float,access::write> depthOut [[texture(3)]],depth2d<float,access::read> half_ [[texture(4)]],constant GameMotion &m [[buffer(0)]],
        uint2 p [[thread_position_in_grid]]) { gameMotion(depth,velocity,half_,motionOut,depthOut,m,p); }

// The HUD is already part of both pictures. Pixels that did not change while
// the scene behind them moves stay where they are, in front of everything.
kernel void g3_motion_pin(texture2d<float,access::read> now [[texture(0)]],texture2d<float,access::read> before [[texture(1)]],
        texture2d<float,access::read> motionIn [[texture(2)]],texture2d<float,access::read> depthIn [[texture(3)]],
        texture2d<float,access::write> motionOut [[texture(4)]],texture2d<float,access::write> depthOut [[texture(5)]],
        uint2 p [[thread_position_in_grid]]) {
    float2 v=motionIn.read(p).xy;
    float z=depthIn.read(p).x;
    const int n=now.get_width()/motionOut.get_width();
    if (dot(v,v)*n*n>1.f) {
        uint2 last(now.get_width()-1,now.get_height()-1);
        bool same=true;
        for (int y=-1;y<=n && same;++y) for (int x=-1;x<=n;++x) {
            uint2 q=uint2(clamp(int2(p)*n+int2(x,y),int2(0),int2(last)));
            if (any(abs(now.read(q).rgb-before.read(q).rgb)>1.5f/255.f)) { same=false; break; }
        }
        if (same) { v=0; z=0; }
    }
    motionOut.write(float4(v,0,0),p);
    depthOut.write(float4(z,0,0,1),p);
}

// Picture halfway between two real ones, from the game's own motion and depth.
// 1. Every motion sample marks the cell it crosses at mid-time, nearest surface first.
// 2. Every pixel follows the best mark back to both pictures, and drops the side
//    where that surface is hidden. Far lighter than MetalFX's interpolator.
struct MidParams { float nearPlane, farPlane; };
static inline float midDistance(float z,constant MidParams &m) {
    return m.nearPlane*m.farPlane/max(m.farPlane-z*(m.farPlane-m.nearPlane),1e-6f);
}
kernel void g3_mid_clear(device uint *marks [[buffer(1)]],uint i [[thread_position_in_grid]]) { marks[i]=0xffffffffu; }
kernel void g3_mid_mark(texture2d<float,access::read> motion [[texture(2)]],texture2d<float,access::read> depth [[texture(3)]],
        constant MidParams &m [[buffer(0)]],device atomic_uint *marks [[buffer(1)]],uint2 p [[thread_position_in_grid]]) {
    const int2 size(motion.get_width(),motion.get_height());
    const float2 v=motion.read(p).xy;
    const int2 to=int2(floor(float2(p)+.5f+.5f*v));
    if (any(to<0) || any(to>=size)) return;
    const float z=depth.read(p).x;
    const float far=z<=0.f ? 0.f : saturate(log2(midDistance(z,m)/m.nearPlane)/log2(m.farPlane/m.nearPlane));
    const uint key=min(uint(far*4095.f),4094u)<<20 | (p.y*uint(size.x)+p.x);
    atomic_fetch_min_explicit(&marks[to.y*size.x+to.x],key,memory_order_relaxed);
}
struct MidSide { float3 before, now; float va, vb; };
static inline float midKey(uint key) { return float(key>>20)/4095.f; }
kernel void g3_mid_fill(texture2d<float> now [[texture(0)]],texture2d<float> before [[texture(1)]],
        texture2d<float,access::read> motion [[texture(2)]],texture2d<float,access::read> depth [[texture(3)]],
        texture2d<float,access::read> depthBefore [[texture(4)]],texture2d<float,access::write> out [[texture(5)]],
        constant MidParams &m [[buffer(0)]],const device uint *marks [[buffer(1)]],uint2 p [[thread_position_in_grid]]) {
    constexpr sampler s(coord::pixel,filter::linear,address::clamp_to_edge);
    const int2 size(motion.get_width(),motion.get_height());
    const float2 whole(out.get_width(),out.get_height());
    const float n=whole.x/size.x;
    const float2 at=float2(p)+.5f,cell=at/n-.5f;
    const int2 corner=int2(floor(cell));
    const float2 part=cell-float2(corner);
    // Marks around this pixel, with their weight. Cells crossed by nothing
    // (stretched or uncovered surfaces, picture edges) borrow the motion found there now.
    float2 v[4]; float key[4],z[4],w[4];
    for (int k=0;k<4;++k) {
        const int2 q=clamp(corner+int2(k&1,k>>1),int2(0),size-1);
        const uint mark=marks[q.y*size.x+q.x],id=mark&0xfffffu;
        const bool empty=mark==0xffffffffu;
        const uint2 from=empty ? uint2(q) : uint2(id%uint(size.x),id/uint(size.x));
        v[k]=motion.read(from).xy;
        z[k]=depth.read(from).x;
        key[k]=empty ? 1.f : midKey(mark);
        w[k]=(k&1 ? part.x : 1-part.x)*(k>>1 ? part.y : 1-part.y)+.001f;
    }
    float best=INFINITY; float3 color=0;
    for (int k=0;k<4;++k) {
        bool seen=false;
        for (int j=0;j<k && !seen;++j) seen=all(abs(v[j]-v[k])<.5f);
        if (seen) continue;
        // One smooth motion per surface.
        float2 sum=0; float total=0;
        for (int j=0;j<4;++j) {
            const float2 gap=v[j]-v[k];
            if (dot(gap,gap)<2.f+.01f*dot(v[k],v[k]) && abs(key[j]-key[k])<.03f) { sum+=v[j]*w[j]; total+=w[j]; }
        }
        const float2 move=total>0 ? sum/total : v[k];
        const float2 a=at+.5f*move*n,b=at-.5f*move*n;
        const float3 ca=before.sample(s,a).rgb,cb=now.sample(s,b).rgb;
        float va=all(a>=0) && all(a<=whole),vb=all(b>=0) && all(b<=whole);
        if (z[k]>0.f) {
            const float here=midDistance(z[k],m);
            const float za=midDistance(depthBefore.read(uint2(clamp(int2(a/n),int2(0),size-1))).x,m);
            const float zb=midDistance(depth.read(uint2(clamp(int2(b/n),int2(0),size-1))).x,m);
            va*=1-smoothstep(.1f,.3f,abs(za-here)/here);
            vb*=1-smoothstep(.1f,.3f,abs(zb-here)/here);
        }
        const float3 c=va+vb>.01f ? (ca*va+cb*vb)/(va+vb) : .5f*(ca+cb);
        const float3 gap=abs(ca-cb);
        const float cost=mix(.35f,mix(.1f,max3(gap.x,gap.y,gap.z),min(va,vb)),max(va,vb))+.05f*key[k]-.08f*w[k];
        if (cost<best) { best=cost; color=c; }
    }
    out.write(float4(color,1),p);
}
