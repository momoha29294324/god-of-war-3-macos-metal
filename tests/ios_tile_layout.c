// SPDX-License-Identifier: GPL-2.0-or-later
// Synthetic C-ABI, bounds, swizzle and real-copy-region checks.
#include "TileLayout.h"
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define REQUIRE(x) do { if (!(x)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); return 0; } } while (0)

static uint32_t random32(uint32_t *state) { *state = *state * 1664525u + 1013904223u; return *state; }
static void fill(unsigned char *data, unsigned size, uint32_t seed) {
    for (unsigned i = 0; i < size; i++) data[i] = (unsigned char)(random32(&seed) >> 24);
}

static int known_sizes(void) {
    for (unsigned mode = 10; mode <= 14; mode += 4) {
        unsigned stride = 0, bytes = 0;
        REQUIRE(g3_tile_layout(mode, 1280, 719, 1280, 32, &stride, &bytes));
        REQUIRE(stride == 5120 && bytes == 3932160);
        REQUIRE(g3_tile_layout(mode, 1920, 719, 1920, 32, &stride, &bytes));
        REQUIRE(stride == 7680 && bytes == 5898240);
        REQUIRE(g3_tile_layout(mode, 1280, 719, 1920, 32, &stride, &bytes));
        REQUIRE(stride == 7680 && bytes == 5898240);
    }
    return 1;
}

static int invalid_input(void) {
    unsigned stride = 0x1234, bytes = 0x5678;
    REQUIRE(!g3_tile_layout(9, 16, 16, 16, 32, &stride, &bytes));
    REQUIRE(stride == 0x1234 && bytes == 0x5678);
    REQUIRE(!g3_tile_layout(10, 0, 16, 16, 32, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 16, 0, 16, 32, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 16, 16, 15, 32, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 16, 16, 16, 0, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 16, 16, 16, 24, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 16, 16, 16, 96, &stride, &bytes));
    REQUIRE(!g3_tile_layout(14, 16, 16, 16, 96, &stride, &bytes));
    REQUIRE(!g3_tile_layout(14, 16, 16, 16, 136, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, UINT_MAX, 1, UINT_MAX, 32, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 1, UINT_MAX, 1, 32, &stride, &bytes));
    REQUIRE(!g3_tile_layout(14, 65536, 65536, 65536, 128, &stride, &bytes));
    REQUIRE(!g3_tile_layout(10, 1, 1, 1, 32, NULL, &bytes));
    REQUIRE(!g3_tile_layout(10, 1, 1, 1, 32, &stride, NULL));
    REQUIRE(!g3_tile_layout(10, 1, 1, 1, 32, &stride, &stride));
    REQUIRE(stride == 0x1234 && bytes == 0x5678);
    REQUIRE(g3_tile_layout(10, 16, 16, 16, 32, &stride, &bytes));
    unsigned char *p = malloc((size_t)bytes * 2 + 2), *q = malloc(bytes);
    REQUIRE(p && q);
    memset(p, 0x33, (size_t)bytes * 2 + 2); memset(q, 0x44, bytes);
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, p, q, bytes - 1, 1));
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, NULL, q, bytes, 1));
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, p, NULL, bytes, 1));
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, p, p, bytes, 1));
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, p, p + 1, bytes, 1));
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, p, q, bytes, -1));
    REQUIRE(!g3_tile_copy(10, 16, 16, 16, 32, p, q, bytes, 2));
    for (unsigned i = 0; i < bytes; i++) REQUIRE(p[i] == 0x33 && q[i] == 0x44);
    unsigned map[16]; for (unsigned i = 0; i < 16; i++) map[i] = 0xa5a5a5a5;
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 0, 0, 0, 1, map));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 0, 0, 1, 0, map));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 15, 15, 2, 1, map));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 15, 15, 1, 2, map));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, UINT_MAX, 1, 2, 1, map));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 0, 0, UINT_MAX, 1, map));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 0, 0, 1, 1, NULL));
    REQUIRE(!g3_tile_offsets(10, 16, 16, 16, 32, 0, 0, 1, 1,
                             (unsigned *)(uintptr_t)(UINTPTR_MAX - 1)));
    for (unsigned i = 0; i < 16; i++) REQUIRE(map[i] == 0xa5a5a5a5);
    free(p); free(q);
    return 1;
}

static int padded_roundtrip(unsigned mode, unsigned bpp, unsigned width, unsigned height, unsigned pitch) {
    unsigned stride, bytes;
    REQUIRE(g3_tile_layout(mode, width, height, pitch, bpp, &stride, &bytes));
    REQUIRE(stride >= pitch * (bpp / 8) && bytes >= stride * height);
    unsigned char *src = malloc((size_t)bytes + 32), *tiled = malloc((size_t)bytes + 32),
                  *dst = malloc((size_t)bytes + 32);
    REQUIRE(src && tiled && dst);
    memset(src, 0xa1, (size_t)bytes + 32); memset(tiled, 0xb2, (size_t)bytes + 32);
    memset(dst, 0xc3, (size_t)bytes + 32);
    fill(src + 16, bytes, mode * 1000 + bpp);
    REQUIRE(g3_tile_copy(mode, width, height, pitch, bpp, src + 16, tiled + 16, bytes, 1));
    REQUIRE(g3_tile_copy(mode, width, height, pitch, bpp, dst + 16, tiled + 16, bytes, 0));
    REQUIRE(memcmp(src + 16, dst + 16, bytes) == 0);
    for (unsigned i = 0; i < 16; i++) {
        REQUIRE(src[i] == 0xa1 && src[16 + bytes + i] == 0xa1);
        REQUIRE(tiled[i] == 0xb2 && tiled[16 + bytes + i] == 0xb2);
        REQUIRE(dst[i] == 0xc3 && dst[16 + bytes + i] == 0xc3);
    }
    free(src); free(tiled); free(dst);
    return 1;
}

// Offsets and bulk conversion come from two upstream paths. Check that every
// padded pixel is mapped once, in bounds, and to the bytes bulk tiling wrote.
static int offset_permutation(unsigned mode, unsigned bpp) {
    unsigned stride, bytes;
    REQUIRE(g3_tile_layout(mode, 130, 70, 193, bpp, &stride, &bytes));
    unsigned element = bpp / 8, width = stride / element, height = bytes / stride;
    size_t count = (size_t)width * height;
    unsigned *offsets = malloc(count * sizeof(*offsets));
    unsigned char *seen = calloc(count, 1), *linear = malloc(bytes), *tiled = malloc(bytes);
    REQUIRE(offsets && seen && linear && tiled);
    fill(linear, bytes, bpp * 100 + mode);
    REQUIRE(g3_tile_copy(mode, width, height, width, bpp, linear, tiled, bytes, 1));
    REQUIRE(g3_tile_offsets(mode, width, height, width, bpp, 0, 0, width, height, offsets));
    for (size_t i = 0; i < count; i++) {
        unsigned offset = offsets[i];
        REQUIRE(offset <= bytes - element && offset % element == 0);
        REQUIRE(!seen[offset / element]++);
        REQUIRE(memcmp(linear + i * element, tiled + offset, element) == 0);
    }
    free(offsets); free(seen); free(linear); free(tiled);
    return 1;
}

// Observed PM4 copy: a 22x6 rectangle at (707,713), between 1280x719 and
// 1920x719 images. Golden offsets use the unmodified upstream functions.
static int real_rectangle(unsigned srcMode, unsigned dstMode) {
    unsigned ss, sn, ds, dn, srcMap[22 * 6], dstMap[22 * 6];
    REQUIRE(g3_tile_layout(srcMode, 1280, 719, 1280, 32, &ss, &sn));
    REQUIRE(g3_tile_layout(dstMode, 1920, 719, 1920, 32, &ds, &dn));
    REQUIRE(g3_tile_offsets(srcMode, 1280, 719, 1280, 32, 707, 713, 22, 6, srcMap));
    REQUIRE(g3_tile_offsets(dstMode, 1920, 719, 1920, 32, 707, 713, 22, 6, dstMap));
    REQUIRE(srcMap[0] == 3768604 && dstMap[0] == 5570844);
    REQUIRE(srcMap[1] == (srcMode == 10 ? 3768624u : 3768648u));
    REQUIRE(dstMap[1] == (dstMode == 10 ? 5570864u : 5570888u));
    REQUIRE(srcMap[131] == (srcMode == 10 ? 3769280u : 3769248u));
    REQUIRE(dstMap[131] == (dstMode == 10 ? 5571520u : 5571488u));
    unsigned char *source = malloc(sn), *sourceTiled = malloc(sn), *dest = malloc(dn),
                  *destTiled = malloc(dn), *expect = malloc(dn), *actual = malloc(dn);
    REQUIRE(source && sourceTiled && dest && destTiled && expect && actual);
    fill(source, sn, 0x12345678); fill(dest, dn, 0x87654321);
    memcpy(expect, dest, dn);
    REQUIRE(g3_tile_copy(srcMode, 1280, 719, 1280, 32, source, sourceTiled, sn, 1));
    REQUIRE(g3_tile_copy(dstMode, 1920, 719, 1920, 32, dest, destTiled, dn, 1));
    for (unsigned y = 0; y < 6; y++) for (unsigned x = 0; x < 22; x++) {
        unsigned i = y * 22 + x;
        memcpy(destTiled + dstMap[i], sourceTiled + srcMap[i], 4);
        memcpy(expect + (size_t)(713 + y) * ds + (707 + x) * 4,
               source + (size_t)(713 + y) * ss + (707 + x) * 4, 4);
    }
    REQUIRE(g3_tile_copy(dstMode, 1920, 719, 1920, 32, actual, destTiled, dn, 0));
    REQUIRE(memcmp(expect, actual, dn) == 0);
    free(source); free(sourceTiled); free(dest); free(destTiled); free(expect); free(actual);
    return 1;
}

static int dual_color(void) {
    enum { W=1564,H=720,P=1664,B=P*64*8,N=W*64 };
    unsigned *src=calloc(1,B), *out=malloc((N+1)*4);
    REQUIRE(src && out);
    G3DualContent content={0};
    // Independently pinned sample-zero offsets from the scalar PS4 tiler.
    // One 256-byte plane crosses 8 pipes and 16 banks before sample one.
    src[806484/4]=0x12345678; // (1663,0) outside visible width
    REQUIRE(g3_dual_color_band(W,H,P,0,src,B,out,N,&content));
    REQUIRE(!content.varying && !content.mixedSamples);
    for (unsigned i=0;i<N;i++) REQUIRE(!out[i]);
    src[32768/4]=0xffffffff;
    src[84/4]=src[(84+32768)/4]=0xff123456;
    src[69632/4]=src[(69632+32768)/4]=0xff654321;
    src[803348/4]=src[(803348+32768)/4]=0xff102030;
    REQUIRE(g3_dual_color_band(W,H,P,0,src,B,out,N,&content));
    REQUIRE(content.varying && content.mixedSamples);
    REQUIRE(out[0]==0x80bcbcbc && out[7]==0xff123456 && out[128]==0xff654321 && out[W-1]==0xff102030);
    memset(src,0,B);
    src[(1661460-B)/4]=src[(1661460-B+32768)/4]=0x98765432;
    REQUIRE(g3_dual_color_band(W,H,P,64,src,B,out,N,&content));
    REQUIRE(out[W-1]==0x98765432);
    memset(src,0,B);
    src[(10166780-11*B)/4]=0xdeadbeef; // (1663,767) bottom padding
    src[(10165180-11*B)/4]=0xff0000ff;
    src[(10165180-11*B+32768)/4]=0xff00ff00;
    out[16*W]=0x11223344;
    REQUIRE(g3_dual_color_band(W,H,P,704,src,B,out,N,&content));
    for (unsigned i=0;i<16*W-1;i++) REQUIRE(!out[i]);
    REQUIRE(out[16*W-1]==0xff00bcbc && out[16*W]==0x11223344);
    REQUIRE(!g3_dual_color_band(W,H,P,1,src,B,out,N,&content));
    REQUIRE(!g3_dual_color_band(W,H,P,768,src,B,out,N,&content));
    REQUIRE(!g3_dual_color_band(W,H,P,0,src,B-1,out,N,&content));
    REQUIRE(!g3_dual_color_band(W,H,P,0,src,B,out,N-1,&content));
    REQUIRE(!g3_dual_color_band(W,H,W,0,src,B,out,N,&content));
    REQUIRE(!g3_dual_color_band(W,H,P,0,src,B,src+B/4-1,N,&content));
    free(src); free(out);
    return 1;
}

static int run_tests(void) {
    REQUIRE(known_sizes()); REQUIRE(invalid_input()); REQUIRE(dual_color());
    const unsigned bpps[] = {8, 16, 32, 64, 128};
    for (unsigned mode = 10; mode <= 14; mode += 4) {
        for (unsigned i = 0; i < sizeof(bpps) / sizeof(bpps[0]); i++) {
            unsigned bpp = bpps[i];
            REQUIRE(padded_roundtrip(mode, bpp, 1, 1, 1));
            REQUIRE(padded_roundtrip(mode, bpp, 13, 9, 17));
            REQUIRE(padded_roundtrip(mode, bpp, 130, 70, 193));
            REQUIRE(offset_permutation(mode, bpp));
        }
    }
    REQUIRE(real_rectangle(10, 10)); REQUIRE(real_rectangle(10, 14));
    REQUIRE(real_rectangle(14, 10)); REQUIRE(real_rectangle(14, 14));
    return 1;
}

// Independent integer reference for Thin1DThin material footprints.
// The 256-byte boundary extends the row pitch, not just the slice tail.
static int thin_layouts(void) {
    const unsigned edges[]={1,3,7,8,9,17,31,32,33,64,95,129,544,1025,2048,8192};
    const unsigned n=sizeof(edges)/sizeof(edges[0]);
    for (unsigned i=0;i<n;i++) for (unsigned j=0;j<n;j++)
    for (unsigned bytes=1;bytes<=16;bytes*=2) for (unsigned pad=0;pad<=1;pad++) {
        unsigned pitch=edges[i],height=edges[j],block=bytes>=8 ? 4 : 1;
        unsigned levels=32-__builtin_clz(pitch|height);
        G3ThinLayout layout;
        unsigned total=g3_thin_layout(pitch,height,bytes,block==4,levels,pad,&layout);
        REQUIRE(total && total==g3_thin_layout(pitch,height,bytes,block==4,levels,pad,NULL));
        unsigned sum=0;
        for (unsigned m=0;m<levels;m++) {
            unsigned x=1,y=1,edge=block*8;
            while (x*edge<(pitch>>m)) x=pad ? 2*x : x+1;
            while (y*edge<(height>>m)) y=pad ? 2*y : y+1;
            if (bytes*y%4) {
                unsigned align=(bytes*y%2) ? 4 : 2;
                x=(x+align-1)/align*align;
            }
            REQUIRE(layout.level[m].tileColumns==x);
            REQUIRE(layout.level[m].sliceBytes==x*y*64*bytes);
            sum+=x*y*64*bytes;
        }
        REQUIRE(sum==total);
    }
    REQUIRE(!g3_thin_layout(0,64,4,0,1,0,NULL));
    REQUIRE(!g3_thin_layout(64,8193,4,0,1,0,NULL));
    REQUIRE(!g3_thin_layout(64,64,4,1,1,0,NULL));
    REQUIRE(!g3_thin_layout(64,64,8,0,1,0,NULL));
    REQUIRE(!g3_thin_layout(64,64,4,0,0,0,NULL));
    REQUIRE(!g3_thin_layout(64,64,4,0,17,0,NULL));
    return 1;
}

int main(void) {
    if (!thin_layouts() || !run_tests()) return 1;
    puts("PS4 native tile layout, offsets and bounds passed");
    return 0;
}
