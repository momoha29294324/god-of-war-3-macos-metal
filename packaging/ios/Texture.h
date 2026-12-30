// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

/* Thin1DThin stores 8 by 8 blocks in Morton order within each microtile.
 * Decode unsigned BC4 to R8. One block covers 4 by 4 texels, including the
 * partial blocks at the right and bottom of non-aligned textures. */
static inline unsigned g3_spread(unsigned x) {
    return (x&1) | ((x&2)<<1) | ((x&4)<<2);
}

// Thin1DThin elements are texels or entire BC blocks. The four horizontal
// pairs in a tile row start at Morton offsets 0, 4, 16 and 20. Keep the
// pair size constant so the compiler can use fixed-width loads and stores.
static inline __attribute__((always_inline)) void g3UnswizzleRows(
        uint8_t *dst,const uint8_t *src,unsigned cols,unsigned rows,
        unsigned tileColumns,unsigned bytes) {
    const unsigned full=cols&~7u;
    for (unsigned y=0;y<rows;y++) {
        const uint8_t *row=src+((size_t)(y/8)*tileColumns*64+2*g3_spread(y))*bytes;
        uint8_t *linear=dst+(size_t)y*cols*bytes;
        for (unsigned x=0;x<full;x+=8) {
            const uint8_t *in=row+x*8*bytes;
            uint8_t *out=linear+x*bytes;
            memcpy(out,        in,         2*bytes);
            memcpy(out+2*bytes,in+4*bytes, 2*bytes);
            memcpy(out+4*bytes,in+16*bytes,2*bytes);
            memcpy(out+6*bytes,in+20*bytes,2*bytes);
        }
        for (unsigned x=full;x<cols;x++)
            memcpy(linear+x*bytes,row+(full*8+g3_spread(x))*bytes,bytes);
    }
}

static inline int g3UnswizzleMaterial(uint8_t *dst,const uint8_t *src,unsigned cols,
                                      unsigned rows,unsigned tileColumns,unsigned bytes) {
    switch (bytes) {
        case 1: g3UnswizzleRows(dst,src,cols,rows,tileColumns,1); break;
        case 2: g3UnswizzleRows(dst,src,cols,rows,tileColumns,2); break;
        case 4: g3UnswizzleRows(dst,src,cols,rows,tileColumns,4); break;
        case 8: g3UnswizzleRows(dst,src,cols,rows,tileColumns,8); break;
        case 16: g3UnswizzleRows(dst,src,cols,rows,tileColumns,16); break;
        default: return 0;
    }
    return 1;
}

static inline size_t g3_bc_size(unsigned pitch, unsigned height) {
    return (size_t)((pitch+31)/32)*((height+31)/32)*512;
}

static inline void g3_bc4_decode(uint8_t *out, const uint8_t *src,
                                 unsigned w, unsigned h, unsigned pitch) {
    for (unsigned y=0;y<h;y+=4) for (unsigned x=0;x<w;x+=4) {
        unsigned tile=(y/32)*((pitch+31)/32)+x/32;
        unsigned offset=g3_spread(x/4) | (g3_spread(y/4)<<1);
        const uint8_t *block=src+tile*512+offset*8;
        uint8_t values[8]={block[0],block[1],0,0,0,0,0,255};
        unsigned n=values[0]>values[1] ? 7 : 5;
        for (unsigned k=1;k<n;k++) values[k+1]=((n-k)*values[0]+k*values[1]+n/2)/n;
        uint64_t bits=0;
        for (unsigned i=2;i<8;++i) bits|=(uint64_t)block[i]<<(8*(i-2));
        for (unsigned j=0;j<4 && y+j<h;++j) for (unsigned i=0;i<4;++i) {
            if (x+i<w) out[(y+j)*w+x+i]=values[bits&7];
            bits>>=3;
        }
    }
}

static inline void g3_rgb565(uint8_t *rgba, unsigned c) {
    unsigned r=c>>11, g=(c>>5)&63, b=c&31;
    rgba[0]=(r<<3)|(r>>2);
    rgba[1]=(g<<2)|(g>>4);
    rgba[2]=(b<<3)|(b>>2);
    rgba[3]=255;
}

/* The image descriptor for this pass forces alpha to one, including for
 * index 3 in three-color mode. The shader takes alpha from its constant. */
static inline void g3_bc1_decode(uint8_t *out, const uint8_t *src,
                                 unsigned w, unsigned h, unsigned pitch) {
    for (unsigned y=0;y<h;y+=4) for (unsigned x=0;x<w;x+=4) {
        unsigned tile=(y/32)*((pitch+31)/32)+x/32;
        unsigned offset=g3_spread(x/4) | (g3_spread(y/4)<<1);
        const uint8_t *block=src+tile*512+offset*8;
        const unsigned a=block[0]|(block[1]<<8), b=block[2]|(block[3]<<8);
        uint8_t colors[4][4];
        g3_rgb565(colors[0],a);
        g3_rgb565(colors[1],b);
        for (unsigned c=0;c<3;++c) {
            unsigned r=colors[0][c], s=colors[1][c];
            colors[2][c]=a>b ? (2*r+s+1)/3 : (r+s)/2;
            colors[3][c]=a>b ? (r+2*s+1)/3 : 0;
        }
        colors[2][3]=colors[3][3]=255;
        for (unsigned j=0;j<4 && y+j<h;++j) for (unsigned i=0;i<4 && x+i<w;++i) {
            unsigned k=(block[4+j]>>(2*i))&3;
            for (unsigned c=0;c<4;++c) out[((y+j)*w+x+i)*4+c]=colors[k][c];
        }
    }
}
