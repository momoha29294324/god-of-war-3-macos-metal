// SPDX-License-Identifier: GPL-2.0-or-later
// The unchanged ps4-native-mac/shadPS4 tiler is included below. This adapter
// keeps validation and the C ABI separate from the upstream source extracts.
#include "TileLayout.h"
#include <dispatch/dispatch.h>
#include <algorithm>
#include <climits>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <type_traits>
#include <vector>

namespace {
namespace ps4gnm {
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wunused-function"
#include "third_party/ps4-native-mac/ps4_gnm_tile_types.inc"
#include "third_party/ps4-native-mac/ps4_gnm_tile_impl.inc"
#pragma clang diagnostic pop
}

static_assert(sizeof(unsigned) == 4, "the tile API requires 32-bit unsigned");

// Validate arithmetic BEFORE entering the upstream layout code: that code's
// single-mip size is stored in uint32_t and its alignment uses uint32_t sums.
static bool prepare(unsigned mode, unsigned width, unsigned height, unsigned pitch, unsigned bpp,
                    ps4gnm::SurfaceDesc *desc, ps4gnm::SurfaceLayout *layout, unsigned *stride) {
    if ((mode != 10 && mode != 14) || !width || !height || pitch < width ||
        (bpp != 8 && bpp != 16 && bpp != 32 && bpp != 64 && bpp != 128)) return false;
    ps4gnm::SurfaceDesc d{};
    d.tile_mode = static_cast<ps4gnm::TileMode>(mode);
    d.width = width; d.height = height; d.pitch = pitch; d.bpp = bpp;
    uint32_t macroWidth = 0, macroHeight = 0;
    ps4gnm::GetMacroTileExtents(d.tile_mode, bpp, 1, false, &macroWidth, &macroHeight);
    if (!ps4gnm::HasSingleBit(macroWidth) || !ps4gnm::HasSingleBit(macroHeight) ||
        pitch > UINT_MAX - (macroWidth - 1) || height > UINT_MAX - (macroHeight - 1)) return false;
    uint64_t paddedPitch = (uint64_t(pitch) + macroWidth - 1) & ~(uint64_t(macroWidth) - 1);
    uint64_t paddedHeight = (uint64_t(height) + macroHeight - 1) & ~(uint64_t(macroHeight) - 1);
    uint64_t row = paddedPitch * (bpp / 8);
    if (!row || row > UINT_MAX || paddedHeight > UINT_MAX / row) return false;
    ps4gnm::SurfaceLayout result{};
    if (!ps4gnm::ComputeSurfaceLayout(d, &result) || result.num_mips != 1 ||
        result.mips[0].pitch != paddedPitch || result.mips[0].height != paddedHeight ||
        result.mips[0].size != row * paddedHeight || result.total_size != row * paddedHeight) return false;
    *desc = d; *layout = result; *stride = static_cast<unsigned>(row);
    return true;
}

static bool separate(const void *a, unsigned aBytes, const void *b, unsigned bBytes) {
    uintptr_t x = reinterpret_cast<uintptr_t>(a), y = reinterpret_cast<uintptr_t>(b);
    if (!a || !b || x > UINTPTR_MAX - (aBytes - 1) || y > UINTPTR_MAX - (bBytes - 1)) return false;
    return x < y ? y - x >= aBytes : x - y >= bBytes;
}
} // namespace

extern "C" unsigned g3_thin_layout(unsigned pitch, unsigned height, unsigned bytes, int bc,
                                   unsigned levels, int pow2pad, G3ThinLayout *levelsOut) {
    // Bound dimensions before entering the upstream 32-bit layout code.
    // Count layers separately, including any padded faces of each mip.
    if (!pitch || pitch>8192 || !height || height>8192 ||
        (bc ? (bytes!=8 && bytes!=16) : (bytes!=1 && bytes!=2 && bytes!=4))) return 0;
    ps4gnm::SurfaceDesc d{};
    d.tile_mode=ps4gnm::TileMode::Thin1DThin;
    d.width=d.pitch=pitch;
    d.height=height;
    d.bpp=bytes*8;
    d.levels=levels;
    d.is_block=bc;
    d.is_pow2=pow2pad;
    ps4gnm::SurfaceLayout layout{};
    if (!ps4gnm::ComputeSurfaceLayout(d,&layout)) return 0;
    if (levelsOut) {
        static_assert(ps4gnm::kMaxMips==sizeof(levelsOut->level)/sizeof(levelsOut->level[0]));
        for (unsigned i=0;i<levels;i++) {
            const auto &mip=layout.mips[i];
            levelsOut->level[i]={mip.pitch/8,mip.size};
        }
    }
    return layout.total_size;
}

extern "C" int g3_tile_layout(unsigned mode, unsigned width, unsigned height, unsigned pitch,
                              unsigned bpp, unsigned *stride, unsigned *size) {
    if (!stride || !size || stride == size) return 0;
    ps4gnm::SurfaceDesc desc;
    ps4gnm::SurfaceLayout layout;
    unsigned row;
    if (!prepare(mode, width, height, pitch, bpp, &desc, &layout, &row)) return 0;
    *stride = row;
    *size = layout.total_size;
    return 1;
}

extern "C" int g3_tile_copy(unsigned mode, unsigned width, unsigned height, unsigned pitch,
                            unsigned bpp, void *linear, void *tiled, unsigned size, int to_tiled) {
    if (to_tiled != 0 && to_tiled != 1) return 0;
    ps4gnm::SurfaceDesc desc;
    ps4gnm::SurfaceLayout layout;
    unsigned row;
    if (!prepare(mode, width, height, pitch, bpp, &desc, &layout, &row) || size < layout.total_size ||
        !separate(linear, layout.total_size, tiled, layout.total_size)) return 0;
    uint8_t *l = static_cast<uint8_t *>(linear), *t = static_cast<uint8_t *>(tiled);
    if (to_tiled) return ps4gnm::TileSurface(desc, layout, l, layout.total_size, t, layout.total_size, 0, 1, false);
    return ps4gnm::DetileSurface(desc, layout, t, layout.total_size, l, layout.total_size, 0, 1, false);
}

extern "C" int g3_tile_offsets(unsigned mode, unsigned width, unsigned height, unsigned pitch,
                               unsigned bpp, unsigned x, unsigned y, unsigned w, unsigned h,
                               unsigned *offsets) {
    if (!offsets || !w || !h || x >= width || y >= height || w > width - x || h > height - y ||
        uint64_t(w) * h > SIZE_MAX / sizeof(*offsets)) return 0;
    size_t outputBytes = size_t(w) * h * sizeof(*offsets);
    if (reinterpret_cast<uintptr_t>(offsets) > UINTPTR_MAX - (outputBytes - 1)) return 0;
    ps4gnm::SurfaceDesc desc;
    ps4gnm::SurfaceLayout layout;
    unsigned row;
    if (!prepare(mode, width, height, pitch, bpp, &desc, &layout, &row)) return 0;
    // Adapt the upstream ProcessSurface<2> macro-tile loop to this rectangle.
    // Tile parameters, geometry and the 8x8 microtile LUT are invariant for
    // all its pixels; the scalar TiledElementOffset recomputes them each time.
    // Keep a validation pass before writing, as this API promises failure does
    // not modify the caller's offsets.  The vendored source remains unchanged.
    ps4gnm::TileParams params;
    if (!ps4gnm::MakeTileParams(desc, &params)) return 0;
    if (params.macro && !(layout.micro_tiled_mips & 1u) && params.thickness == 1 && params.samples == 1) {
        ps4gnm::MacroGeom geom;
        const auto &mip = layout.mips[0];
        ps4gnm::MakeMacroGeom(params, mip.pitch, mip.height, &geom);
        unsigned splits = geom.split ? geom.slices_per_tile : 1;
        if (splits && splits <= 16) {
            uint32_t lut[64];
            for (unsigned iy = 0; iy < 8; ++iy)
                for (unsigned ix = 0; ix < 8; ++ix)
                    lut[iy * 8 + ix] = ps4gnm::MicroElementOffset(params,
                        ps4gnm::PixelIndexWithinMicroTile(params, ix, iy, 0, params.thickness));
            const uint64_t endX = uint64_t(x) + w, endY = uint64_t(y) + h;
            // A 32-bit 8x8 tile occupies exactly one pipe interleave. The
            // low eight bits are entirely local, so validate once per tile
            // and expand the existing PS4 permutation a row at a time.
            const bool whole = bpp == 32 && !geom.split && geom.micro_tile_bytes == 256 &&
                               ps4gnm::kPipeInterleaveBits == 8;
            for (unsigned pass = 0; pass < 2; ++pass) {
                for (uint64_t ty = y & ~7u; ty < endY; ty += 8) {
                    for (uint64_t tx = x & ~7u; tx < endX; tx += 8) {
                        uint64_t bases[16], pipes[16];
                        for (unsigned split = 0; split < splits; ++split)
                            ps4gnm::MacroTileBase(params, geom, (uint32_t)tx, (uint32_t)ty,
                                                  0, split, &bases[split], &pipes[split]);
                        const uint64_t y0 = std::max<uint64_t>(ty, y), y1 = std::min(ty + 8, endY);
                        const uint64_t x0 = std::max<uint64_t>(tx, x), x1 = std::min(tx + 8, endX);
                        if (whole) {
                            const uint64_t base = mip.offset + ps4gnm::MacroCombine(geom,bases[0],pipes[0]);
                            if ((base & 255) || base + 256 > layout.total_size) return 0;
                            if (!pass) continue;
                            for (uint64_t py = y0; py < y1; ++py) {
                                const uint32_t *line = lut + (py & 7u) * 8;
                                unsigned *out = offsets + (py - y) * w + (x0 - x);
                                if (x1 - x0 == 8) {
                                    for (unsigned k = 0; k < 8; ++k) out[k] = unsigned(base) + line[k];
                                } else {
                                    for (uint64_t px = x0; px < x1; ++px)
                                        out[px-x0] = unsigned(base) + line[px & 7u];
                                }
                            }
                            continue;
                        }
                        for (uint64_t py = y0; py < y1; ++py) {
                            const uint32_t *line = &lut[(py & 7u) * 8];
                            for (uint64_t px = x0; px < x1; ++px) {
                                uint32_t element = line[px & 7u], split = 0;
                                if (geom.split) {
                                    split = element / params.tile_split;
                                    element %= params.tile_split;
                                }
                                if (split >= splits) return 0;
                                uint64_t offset = mip.offset + ps4gnm::MacroCombine(
                                    geom, bases[split] + element, pipes[split]);
                                if (offset > layout.total_size || bpp / 8 > layout.total_size - offset) return 0;
                                if (pass) offsets[(py - y) * w + (px - x)] = static_cast<unsigned>(offset);
                            }
                        }
                    }
                }
            }
            return 1;
        }
    }
    // Retain the upstream scalar fallback for any future non-macro geometry.
    for (unsigned pass = 0; pass < 2; ++pass)
        for (unsigned dy = 0; dy < h; ++dy)
            for (unsigned dx = 0; dx < w; ++dx) {
                uint64_t offset = ps4gnm::TiledElementOffset(desc, layout, 0, x + dx, y + dy, 0);
                if (offset > layout.total_size || bpp / 8 > layout.total_size - offset) return 0;
                if (pass) offsets[uint64_t(dy) * w + dx] = static_cast<unsigned>(offset);
            }
    return 1;
}

// Match a resolve into an sRGB attachment. Average RGB in linear light,
// alpha in UNORM. Equal samples (including clears) need no conversion.
namespace {
struct DualResolveTable {
    uint8_t pair[256][256];
    DualResolveTable() {
        double linear[256];
        for (unsigned i=0;i<256;i++) {
            const double s=i/255.0;
            linear[i]=s<=0.04045 ? s/12.92 : std::pow((s+0.055)/1.055,2.4);
        }
        for (unsigned i=0;i<256;i++) for (unsigned j=0;j<=i;j++) {
            const double v=(linear[i]+linear[j])*0.5;
            const double s=v<=0.0031308 ? v*12.92 : 1.055*std::pow(v,1.0/2.4)-0.055;
            pair[i][j]=pair[j][i]=static_cast<uint8_t>(std::lround(s*255.0));
        }
    }
};
static uint32_t resolveDual(uint32_t a,uint32_t b) {
    if (a==b) return a;
    static const DualResolveTable table;
    uint32_t color=(((a>>24)+(b>>24)+1)/2)<<24;
    for (unsigned shift=0;shift<24;shift+=8)
        color|=uint32_t(table.pair[(a>>shift)&255][(b>>shift)&255])<<shift;
    return color;
}
}

extern "C" int g3_dual_color_band(unsigned width,unsigned height,unsigned pitch,unsigned y,
                                  const unsigned *tiled,unsigned tiledBytes,unsigned *pixels,unsigned pixelCount,
                                  G3DualContent *content) {
    if (!width || width>4096 || !height || height>4096 || pitch!=((width+127u)&~127u) ||
        y>=height || y%64 || !content || !tiled || !pixels || tiledBytes!=pitch*64*8) return 0;
    const unsigned rows=std::min(64u,height-y);
    if (pixelCount<width*rows || !separate(tiled,tiledBytes,pixels,width*rows*4)) return 0;
    ps4gnm::SurfaceDesc d{};
    d.tile_mode=ps4gnm::TileMode::Thin2DThin;
    d.width=width; d.height=height; d.pitch=pitch; d.bpp=32; d.num_samples=2;
    ps4gnm::SurfaceLayout layout{};
    ps4gnm::TileParams params;
    if (!ps4gnm::ComputeSurfaceLayout(d,&layout) || layout.micro_tiled_mips ||
        layout.mips[0].pitch!=pitch || layout.total_size!=pitch*((height+63u)&~63u)*8 ||
        !ps4gnm::MakeTileParams(d,&params)) return 0;
    ps4gnm::MacroGeom geom;
    ps4gnm::MakeMacroGeom(params,pitch,layout.mips[0].height,&geom);
    if (geom.split || geom.macro_tile_pitch!=128 || geom.macro_tile_height!=64 ||
        geom.micro_tile_bytes!=512 || ps4gnm::kPipeInterleaveBits!=8) return 0;

    // Color samples occupy separate 256-byte planes within an 8x8 tile.
    // Insert pipe/bank bits AFTER selecting the plane. Absolute Y matters
    // for the bank XOR even when the input is only one macro row.
    unsigned lut[64];
    for (unsigned i=0;i<64;i++)
        lut[i]=ps4gnm::PixelIndexWithinMicroTile(params,i%8,i/8,0,1);
    const uint64_t origin=uint64_t(y)*pitch*8;
    for (unsigned ty=0;ty<rows;ty+=8) for (unsigned tx=0;tx<width;tx+=8) {
        uint64_t base,pb;
        ps4gnm::MacroTileBase(params,geom,tx,y+ty,0,0,&base,&pb);
        const uint64_t a=ps4gnm::MacroCombine(geom,base,pb);
        const uint64_t b=ps4gnm::MacroCombine(geom,base+256,pb);
        if (a<origin || b<origin || a-origin>tiledBytes-256 || b-origin>tiledBytes-256) return 0;
        const unsigned *first=tiled+(a-origin)/4, *second=tiled+(b-origin)/4;
        for (unsigned dy=0;dy<std::min(8u,rows-ty);dy++)
            for (unsigned dx=0;dx<std::min(8u,width-tx);dx++) {
                unsigned i=lut[dy*8+dx];
                const unsigned u=first[i],v=second[i];
                if (!(y|ty|tx|dy|dx)) *content={u,0,0};
                content->varying|=u!=content->first;
                content->mixedSamples|=u!=v;
                pixels[(ty+dy)*width+tx+dx]=resolveDual(u,v);
            }
    }
    return 1;
}
