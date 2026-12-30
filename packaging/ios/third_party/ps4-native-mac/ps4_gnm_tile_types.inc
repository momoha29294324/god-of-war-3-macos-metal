// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * PS4Recomp - GNM resource helpers for the native Metal backend.
 *
 *  - GCN DataFormat/NumberFormat -> MTLPixelFormat / MTLVertexFormat (+ swizzle, block info)
 *  - T# / V# / S# descriptor decoding (Sea Islands ISA tables 8.5 / 8.11 / 8.12)
 *  - CB_* / DB_* / PA_* / VGT_* register decoding into Metal-ready plain structs
 *  - Liverpool (GCN 1.1) surface tiling: size/pitch/padding per mip, CPU detile / retile
 *  - A small Metal texture cache with guest-range invalidation and render-target tracking
 *
 * Large parts are ported from shadPS4 (https://github.com/shadps4-emu/shadPS4):
 *   src/video_core/amdgpu/{pixel_format.h,pixel_format.cpp,resource.h,tiling.h,tiling.cpp,
 *                          regs_color.h,regs_depth.h,regs_primitive.h,regs.h,liverpool.h}
 *   src/video_core/texture_cache/{tile.h,image_info.cpp}
 *   src/video_core/host_shaders/tiling.comp
 *   src/video_core/renderer_vulkan/{liverpool_to_vk.cpp,vk_rasterizer.cpp,vk_graphics_pipeline.cpp}
 * SPDX-FileCopyrightText: Copyright 2024-2026 shadPS4 Emulator Project
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Everything outside the `#ifdef __OBJC__` blocks is plain C++17 and has no Metal dependency
 * (Metal enum values are carried as uint32_t so the decoding structs can be used from C++).
 * Guest GPU addresses are guest virtual addresses: host pointer = mem_base + addr.
 */
// =====================================================================================
// 4. Tiling (declared early, used by the descriptor helpers)
// =====================================================================================

enum class PipeConfig : uint32_t {
    P2 = 0,
    P8_32x32_8x16 = 10,
    P8_32x32_16x16 = 12,
    P16_32x32_8x16 = 16,
};

enum class MicroTileMode : uint32_t { Display = 0, Thin = 1, Depth = 2, Rotated = 3, Thick = 4 };

enum class MacroTileMode : uint32_t {
    Mode_1x4_16 = 0, Mode_1x2_16 = 1, Mode_1x1_16 = 2, Mode_1x1_16_Dup = 3,
    Mode_1x1_8 = 4, Mode_1x1_4 = 5, Mode_1x1_2 = 6, Mode_1x1_2_Dup = 7,
    Mode_1x8_16 = 8, Mode_1x4_16_Dup = 9, Mode_1x2_16_Dup = 10, Mode_1x1_16_Dup2 = 11,
    Mode_1x1_8_Dup = 12, Mode_1x1_4_Dup = 13, Mode_1x1_2_Dup2 = 14, Mode_1x1_2_Dup3 = 15,
};

enum class ArrayMode : uint32_t {
    ArrayLinearGeneral = 0, ArrayLinearAligned = 1, Array1DTiledThin1 = 2, Array1DTiledThick = 3,
    Array2DTiledThin1 = 4, ArrayPrtTiledThin1 = 5, ArrayPrt2DTiledThin1 = 6, Array2DTiledThick = 7,
    Array2DTiledXThick = 8, ArrayPrtTiledThick = 9, ArrayPrt2DTiledThick = 10,
    ArrayPrt3DTiledThin1 = 11, Array3DTiledThin1 = 12, Array3DTiledThick = 13,
    Array3DTiledXThick = 14, ArrayPrt3DTiledThick = 15,
};

// The PS4 GB_TILE_MODEn table: T#.TILING_INDEX / CB_COLORn_ATTRIB.TILE_MODE_INDEX /
// DB_Z_INFO.TILE_MODE_INDEX index this directly (base PS4 table; see shadPS4 tiling.h).
enum class TileMode : uint32_t {
    Depth2DThin64 = 0, Depth2DThin128 = 1, Depth2DThin256 = 2, Depth2DThin512 = 3,
    Depth2DThin1K = 4, Depth1DThin = 5, Depth2DThinPrt256 = 6, Depth2DThinPrt1K = 7,
    DisplayLinearAligned = 8, Display1DThin = 9, Display2DThin = 10, DisplayThinPrt = 11,
    Display2DThinPrt = 12, Thin1DThin = 13, Thin2DThin = 14, Thin3DThin = 15, ThinThinPrt = 16,
    Thin2DThinPrt = 17, Thin3DThinPrt = 18, Thick1DThick = 19, Thick2DThick = 20,
    Thick3DThick = 21, ThickThickPrt = 22, Thick2DThickPrt = 23, Thick3DThickPrt = 24,
    Thick2DXThick = 25, Thick3DXThick = 26, DisplayLinearGeneral = 31,
};

bool IsValidTileMode(uint32_t tile_index);
const char* NameOf(TileMode t);
ArrayMode GetArrayMode(TileMode t);
MicroTileMode GetMicroTileMode(TileMode t);
PipeConfig GetPipeConfig(TileMode t);
PipeConfig GetAltPipeConfig(TileMode t);
uint32_t GetSampleSplit(TileMode t);
uint32_t GetTileSplitHw(TileMode t);
bool IsMacroTiled(ArrayMode a);
bool IsPrt(ArrayMode a);
uint32_t GetMicroTileThickness(ArrayMode a);
uint32_t GetPipeCount(PipeConfig p);
uint32_t GetBankWidth(MacroTileMode m);
uint32_t GetBankHeight(MacroTileMode m);
uint32_t GetNumBanks(MacroTileMode m);
uint32_t GetMacrotileAspect(MacroTileMode m);
uint32_t GetAltBankHeight(MacroTileMode m);
uint32_t GetAltNumBanks(MacroTileMode m);
uint32_t GetAltMacrotileAspect(MacroTileMode m);
uint32_t CalculateTileSplit(TileMode t, ArrayMode a, MicroTileMode mt, uint32_t bpp);
MacroTileMode CalculateMacrotileMode(TileMode t, uint32_t bpp, uint32_t num_samples);
// Macro tile width/height in elements (shadPS4 tile.h macro_tile_extents tables, computed).
void GetMacroTileExtents(TileMode t, uint32_t bpp, uint32_t num_samples, bool alt,
                         uint32_t* width, uint32_t* height);

static const uint32_t kMaxMips = 16;

// Input description of a surface. Dimensions are in texels; BCn surfaces are handled in 4x4
// blocks internally (is_block).
struct SurfaceDesc {
    TileMode tile_mode = TileMode::DisplayLinearAligned;
    uint32_t bpp = 32;          // bits per element (per 4x4 block for BCn): 8,16,32,64,96,128
    uint32_t num_samples = 1;
    uint32_t width = 1;         // texels (informational: the layout uses pitch, as shadPS4 does)
    uint32_t height = 1;        // texels
    uint32_t depth = 1;         // texels (3D only, else 1)
    uint32_t pitch = 1;         // texels (T#.PITCH+1 / CB pitch)
    uint32_t levels = 1;
    uint32_t layers = 1;        // array slices (cube: 6 * cubes)
    bool is_block = false;      // BCn: 4x4 blocks
    bool is_pow2 = false;       // T#.POW2PAD
    bool alt_tile = false;      // Neo alt tile mode (sizes only; see report)
    uint32_t bank_swizzle = 0;  // from T# on Neo alt tile mode, 0 on base PS4
};

struct MipLayout {
    uint32_t offset = 0;  // byte offset from the surface base (tiled and linear layouts agree)
    uint32_t size = 0;    // bytes including all slices
    uint32_t pitch = 0;   // padded row pitch in elements (blocks for BCn)
    uint32_t height = 0;  // padded height in elements (blocks for BCn)
    uint32_t slices = 0;  // number of (padded) slices stored = mip_depth*layers rounded to thickness
    bool micro_tiled = false; // a macro tiled surface's small mip that falls back to 1D tiling
};

struct SurfaceLayout {
    ArrayMode array_mode = ArrayMode::ArrayLinearAligned;
    uint32_t num_mips = 0;
    uint32_t total_size = 0;       // guest bytes of the whole surface
    uint32_t micro_tiled_mips = 0; // bitmask (shadPS4 ImageInfo::micro_tiled_mips)
    MipLayout mips[kMaxMips];
    // Linear layout used by DetileSurface/TileSurface: mip m starts at mips[m].offset, slices are
    // pitch*height*bpe bytes, rows pitch*bpe bytes -> same total_size as the tiled surface.
    uint32_t LinearRowBytes(uint32_t mip, uint32_t bpp) const { return mips[mip].pitch * bpp / 8; }
    uint32_t LinearSliceBytes(uint32_t mip, uint32_t bpp) const {
        return mips[mip].pitch * mips[mip].height * bpp / 8;
    }
};

// Port of shadPS4 ComputeImageSize (tile.h). Returns false on unsupported parameters.
bool ComputeSurfaceLayout(const SurfaceDesc& desc, SurfaceLayout* out);
// Frame capture / replay (ps4_gnm_capture.h): a texture-cache entry's SurfaceDesc and SurfaceLayout
// as kPackedSurfaceWords uint32 values (desc fields in declaration order, then array_mode, num_mips,
// total_size, micro_tiled_mips, then offset/size/pitch/height/slices/micro_tiled of each mip).
constexpr uint32_t kPackedSurfaceWords = 17 + 6 * kMaxMips;
void PackSurface(const SurfaceDesc& s, const SurfaceLayout& l, std::vector<uint32_t>* out);
bool UnpackSurface(const std::vector<uint32_t>& v, SurfaceDesc* s, SurfaceLayout* l);
// Single-level layout from an explicit padded pitch/height/slice size (CB/DB registers).
void MakeSingleLevelLayout(const SurfaceDesc& desc, uint32_t padded_pitch, uint32_t padded_height,
                           uint32_t slice_bytes, SurfaceLayout* out);

// Byte offset (relative to the surface base) of element (x,y,slice) of `mip` in the tiled
// surface. x,y in elements (blocks for BCn), within the padded mip. Sample 0 only.
// Direct port of tiling.comp (ComputeSurfaceAddrFromCoord{Micro,Macro}Tiled).
uint64_t TiledElementOffset(const SurfaceDesc& desc, const SurfaceLayout& layout, uint32_t mip,
                            uint32_t x, uint32_t y, uint32_t slice);

// CPU detile (tiled guest bytes -> linear layout described in SurfaceLayout) and retile.
// `tiled`/`linear` both point at the surface base (mip 0 offset 0); sizes are bounds-checked
// (elements whose tiled address falls outside tiled_size are skipped / zero filled).
// visible_only: only process the visible width x height region (in texels) of each mip
// instead of the full padded mip (faster; padding of the linear buffer is left untouched).
bool DetileSurface(const SurfaceDesc& desc, const SurfaceLayout& layout, const uint8_t* tiled,
                   size_t tiled_size, uint8_t* linear, size_t linear_size,
                   uint32_t first_mip = 0, uint32_t num_mips = ~0u, bool visible_only = false);
bool TileSurface(const SurfaceDesc& desc, const SurfaceLayout& layout, const uint8_t* linear,
                 size_t linear_size, uint8_t* tiled, size_t tiled_size, uint32_t first_mip = 0,
                 uint32_t num_mips = ~0u, bool visible_only = false);
