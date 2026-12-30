// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef G3_TILE_LAYOUT_H
#define G3_TILE_LAYOUT_H

#ifdef __cplusplus
extern "C" {
#endif

// Physical extent of a bounded GNM descriptor field (at most 16384).
// Only the storage is padded. The visible Metal dimensions stay unchanged.
static inline unsigned g3_padded_extent(unsigned value, unsigned word3) {
    if (value<=1 || !(word3&(1u<<25))) return value;
    return 1u<<(32-__builtin_clz(value-1));
}

// Thin1DThin materials. Each level is stored as consecutive slices, then
// the next level starts. Return the sum of the single-slice sizes, or zero
// on failure. Pass NULL for levelsOut when only the footprint is needed.
// pitch and height are in texels. bytes is per texel or per 4x4 BC block.
typedef struct { unsigned tileColumns, sliceBytes; } G3ThinLevel;
typedef struct { G3ThinLevel level[16]; } G3ThinLayout;
unsigned g3_thin_layout(unsigned pitch, unsigned height, unsigned bytes, int bc,
                        unsigned levels, int pow2pad, G3ThinLayout *levelsOut);

// Single-layer, single-sample base-PS4 2D surfaces. mode is 10 (Display2DThin)
// or 14 (Thin2DThin), pitch is in pixels and bpp is bits per pixel. Supported
// bpp values are 8, 16, 32, 64 and 128. width must not exceed pitch.
// stride is the padded linear row length in bytes and size is the number of
// bytes required for EACH of the linear and tiled buffers, including padding.
// The following functions return 1 on success and 0 for unsupported or invalid input.
int g3_tile_layout(unsigned mode, unsigned width, unsigned height, unsigned pitch,
                   unsigned bpp, unsigned *stride, unsigned *size);

// Copy the entire padded single-level surface in either direction. Both buffers
// must be non-overlapping and have at least size bytes; size must be at least
// the value returned by g3_tile_layout. to_tiled is exactly 0 or 1.
int g3_tile_copy(unsigned mode, unsigned width, unsigned height, unsigned pitch,
                 unsigned bpp, void *linear, void *tiled, unsigned size, int to_tiled);

// Store w*h byte offsets in row-major order for pixels [x,x+w) by [y,y+h).
// The rectangle must be nonempty and inside width by height. offsets must point
// to writable storage for at least w*h unsigned values.
int g3_tile_offsets(unsigned mode, unsigned width, unsigned height, unsigned pitch,
                    unsigned bpp, unsigned x, unsigned y, unsigned w, unsigned h,
                    unsigned *offsets);

// One complete macro-tile row of a base PS4 mode 14, sRGB BGRA8, 2x
// surface. y is an absolute guest row, aligned to 64. Read pitch*64*8
// bytes and return width*min(height-y,64) visible, resolved BGRA words.
// Accumulate across successive bands starting at y=0. Only the two flags
// are for diagnostics; never log the pixel itself.
typedef struct { unsigned first, varying, mixedSamples; } G3DualContent;
int g3_dual_color_band(unsigned width, unsigned height, unsigned pitch, unsigned y,
                       const unsigned *tiled, unsigned tiledBytes, unsigned *pixels, unsigned pixelCount,
                       G3DualContent *content);

#ifdef __cplusplus
}
#endif
#endif
