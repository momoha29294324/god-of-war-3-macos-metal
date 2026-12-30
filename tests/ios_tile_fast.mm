// SPDX-License-Identifier: GPL-2.0-or-later
// Compare the rectangle adapter with the unmodified scalar PS4 reference.
#include "TileLayout.h"
#include <dispatch/dispatch.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <type_traits>
#include <vector>

namespace reference {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "third_party/ps4-native-mac/ps4_gnm_tile_types.inc"
#include "third_party/ps4-native-mac/ps4_gnm_tile_impl.inc"
#pragma clang diagnostic pop
}

#define CHECK(v) do { if (!(v)) { std::fprintf(stderr,"FAIL %s:%d: %s\n",__FILE__,__LINE__,#v); return false; } } while (0)

static uint32_t random32(uint32_t &value) { return value = value * 1664525u + 1013904223u; }

static bool scalar(unsigned mode, unsigned width, unsigned height, unsigned pitch, unsigned bpp,
                   unsigned x, unsigned y, unsigned w, unsigned h, unsigned *out) {
    reference::SurfaceDesc d{};
    d.tile_mode=static_cast<reference::TileMode>(mode);
    d.width=width; d.height=height; d.pitch=pitch; d.bpp=bpp;
    reference::SurfaceLayout l{};
    if (!reference::ComputeSurfaceLayout(d,&l)) return false;
    for (unsigned pass=0;pass<2;pass++)
        for (unsigned dy=0;dy<h;dy++) for (unsigned dx=0;dx<w;dx++) {
            uint64_t at=reference::TiledElementOffset(d,l,0,x+dx,y+dy,0);
            if (at>l.total_size || bpp/8>l.total_size-at) return false;
            if (pass) out[size_t(dy)*w+dx]=static_cast<unsigned>(at);
        }
    return true;
}

static bool compare(unsigned mode,unsigned width,unsigned height,unsigned pitch,unsigned bpp,
                    unsigned x,unsigned y,unsigned w,unsigned h,bool checkBytes) {
    const size_t n=size_t(w)*h;
    std::vector<unsigned> actual(n+2,0xfeedbeef),expected(n+2,0xfeedbeef);
    CHECK(scalar(mode,width,height,pitch,bpp,x,y,w,h,expected.data()+1));
    CHECK(g3_tile_offsets(mode,width,height,pitch,bpp,x,y,w,h,actual.data()+1));
    CHECK(actual==expected);
    if (checkBytes) {
        unsigned stride=0,size=0;
        CHECK(g3_tile_layout(mode,width,height,pitch,bpp,&stride,&size));
        const unsigned element=bpp/8;
        std::vector<uint8_t> baseline(size),fast(size),input(n*element);
        for (size_t i=0;i<size;i++) baseline[i]=fast[i]=uint8_t((i*31u+17u)&255u);
        for (size_t i=0;i<input.size();i++) input[i]=uint8_t((i*47u+3u)&255u);
        for (size_t i=0;i<n;i++) {
            std::memcpy(baseline.data()+expected[i+1],input.data()+i*element,element);
            std::memcpy(fast.data()+actual[i+1],input.data()+i*element,element);
        }
        CHECK(baseline==fast); // Includes all untouched/padded surface bytes.
    }
    return true;
}

static bool compareTransfer(unsigned sourceMode,unsigned destMode,unsigned bpp,
                            unsigned sw,unsigned sh,unsigned sp,unsigned sx,unsigned sy,
                            unsigned dw,unsigned dh,unsigned dp,unsigned dx,unsigned dy,
                            unsigned w,unsigned h) {
    const size_t n=size_t(w)*h;
    const unsigned element=bpp/8;
    unsigned ss=0,sn=0,ds=0,dn=0;
    CHECK(g3_tile_layout(sourceMode,sw,sh,sp,bpp,&ss,&sn));
    CHECK(g3_tile_layout(destMode,dw,dh,dp,bpp,&ds,&dn));
    std::vector<unsigned> so(n),doff(n),sr(n),dr(n);
    CHECK(g3_tile_offsets(sourceMode,sw,sh,sp,bpp,sx,sy,w,h,so.data()));
    CHECK(g3_tile_offsets(destMode,dw,dh,dp,bpp,dx,dy,w,h,doff.data()));
    CHECK(scalar(sourceMode,sw,sh,sp,bpp,sx,sy,w,h,sr.data()));
    CHECK(scalar(destMode,dw,dh,dp,bpp,dx,dy,w,h,dr.data()));
    std::vector<uint8_t> src(sn),expected(dn),actual(dn);
    for (size_t i=0;i<src.size();i++) src[i]=uint8_t((i*13u+7u)&255u);
    for (size_t i=0;i<actual.size();i++) expected[i]=actual[i]=uint8_t((i*29u+11u)&255u);
    for (size_t i=0;i<n;i++) {
        std::memcpy(expected.data()+dr[i],src.data()+sr[i],element);
        std::memcpy(actual.data()+doff[i],src.data()+so[i],element);
    }
    CHECK(expected==actual);
    return true;
}

// Populate both planes using the scalar sample-zero address. Each 8x8
// sample spans one 256-byte interleave across 8 pipes and 16 banks.
static bool compareDual(unsigned w,unsigned h,unsigned pitch) {
    reference::SurfaceDesc d{};
    d.tile_mode=reference::TileMode::Thin2DThin;
    d.width=w; d.height=h; d.pitch=pitch; d.bpp=32; d.num_samples=2;
    reference::SurfaceLayout layout{};
    CHECK(reference::ComputeSurfaceLayout(d,&layout));
    const unsigned bytes=pitch*64*8;
    std::vector<unsigned> tiled(bytes/4),pixels(w*64);
    G3DualContent content{};
    for (unsigned y=0;y<h;y+=64) {
        std::fill(tiled.begin(),tiled.end(),0xdeadbeef);
        const unsigned rows=std::min(h-y,64u);
        for (unsigned dy=0;dy<rows;dy++) for (unsigned x=0;x<w;x++) {
            uint64_t at=reference::TiledElementOffset(d,layout,0,x,y+dy,0)-uint64_t(y)*pitch*8;
            CHECK(at<bytes-32768 && !(at%4));
            tiled[at/4]=tiled[(at+32768)/4]=0xff000000u+((y+dy)*w+x);
        }
        CHECK(g3_dual_color_band(w,h,pitch,y,tiled.data(),bytes,pixels.data(),w*64,&content));
        CHECK(content.varying && !content.mixedSamples);
        for (unsigned i=0;i<w*rows;i++) CHECK(pixels[i]==0xff000000u+y*w+i);
    }
    return true;
}

static bool runTests() {
    CHECK(compareDual(1564,720,1664));
    CHECK(compareDual(1280,720,1280));
    const unsigned modes[]={10,14}, bits[]={8,16,32,64,128};
    uint32_t rng=0xa10203f9;
    for (unsigned mode:modes) for (unsigned bpp:bits) {
        CHECK(compare(mode,1280,719,1280,bpp,707,713,22,6,true));
        CHECK(compare(mode,1920,719,1920,bpp,707,713,22,6,true));
        CHECK(compare(mode,1920,22,1920,bpp,459,0,80,22,true));
        CHECK(compare(mode,1920,30,1920,bpp,425,0,119,30,true));
        CHECK(compare(mode,257,129,300,bpp,0,0,257,129,true));
        CHECK(compare(mode,257,129,300,bpp,249,121,8,8,true));
        for (unsigned i=0;i<180;i++) {
            unsigned width=1+random32(rng)%256,height=1+random32(rng)%136;
            unsigned pitch=width+random32(rng)%64;
            unsigned x=random32(rng)%width,y=random32(rng)%height;
            unsigned w=1+random32(rng)%(width-x),h=1+random32(rng)%(height-y);
            CHECK(compare(mode,width,height,pitch,bpp,x,y,w,h,false));
        }
    }
    for (unsigned sm:modes) for (unsigned dm:modes) for (unsigned bpp:bits) {
        CHECK(compareTransfer(sm,dm,bpp,257,130,300,240,120,65,80,96,48,70,17,10));
        CHECK(compareTransfer(sm,dm,bpp,65,80,96,48,70,257,130,300,240,120,17,10));
    }
    CHECK(compareTransfer(14,14,32,1280,719,1280,707,713,1920,719,1920,707,713,22,6));
    CHECK(compareTransfer(14,14,32,1920,719,1920,707,713,1280,719,1280,707,713,22,6));
    // Exact indoor copies, including partial microtiles at all four edges.
    CHECK(compareTransfer(10,14,32,1664,543,1664,601,176,1664,543,1664,601,176,367,367));
    CHECK(compareTransfer(10,14,32,1280,600,1280,401,455,1280,600,1280,401,455,145,145));
    CHECK(compareTransfer(10,14,32,1564,720,1664,0,0,1564,720,1664,0,0,1564,720));
    unsigned canary[4]={3,4,5,6};
    CHECK(!g3_tile_offsets(14,1920,719,1920,32,1919,718,2,1,canary));
    CHECK(canary[0]==3 && canary[1]==4 && canary[2]==5 && canary[3]==6);
    return true;
}

static void benchmarkCase(unsigned width,unsigned height,unsigned x,unsigned y,unsigned w,unsigned h,int iterations) {
    std::vector<unsigned> map(w*h);
    volatile unsigned checksum=0;
    using clock=std::chrono::steady_clock;
    auto t0=clock::now();
    for (int i=0;i<iterations;i++) {
        if (!scalar(14,width,height,width,32,x,y,w,h,map.data())) std::abort();
        checksum ^= map[i % map.size()];
    }
    auto t1=clock::now();
    for (int i=0;i<iterations;i++) {
        if (!g3_tile_offsets(14,width,height,width,32,x,y,w,h,map.data())) std::abort();
        checksum ^= map[i % map.size()];
    }
    auto t2=clock::now();
    const double oldMs=std::chrono::duration<double,std::milli>(t1-t0).count();
    const double newMs=std::chrono::duration<double,std::milli>(t2-t1).count();
    std::printf("offsets %d x %ux%u: scalar %.2f ms, adapted %.2f ms, %.2fx\n",iterations,w,h,oldMs,newMs,oldMs/newMs);
    if (checksum) std::abort();
}

static void benchmark() {
    benchmarkCase(1920,719,712,715,18,4,10000);
    benchmarkCase(1920,30,425,0,119,30,300);
    benchmarkCase(1920,719,261,120,800,599,10);
}

int main(int argc,char **argv) {
    if (!runTests()) return 1;
    std::puts("PS4 scalar and fast rectangle offsets match");
    if (argc==2 && !std::strcmp(argv[1],"--bench")) benchmark();
    return 0;
}
