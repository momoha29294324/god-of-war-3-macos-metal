# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional, compact vertex-specialization metadata for an existing G3L2 layout.

Integration contract: ``vertex_fetch(meta, shader, recipe)`` returns ``bytes``
or ``None``. ``meta`` is the legacy v33 .meta paired with the same SPIR-V as
``recipe``; ``shader`` is its 64-bit program hash. The G3L2 recipe is unchanged.
The side table is exactly ``b'G3V1'``, one unsigned attribute-count byte, then
that many records, each ``<IBBBBB`` (little-endian uint32 divisor, uint8 number
class, and four uint8 dst_select components in r/g/b/a order). Total length is
5 + 9*count. Number classes are float=0, sint=1, uint=2; selectors are
zero=0, one=1, red=4, green=5, blue=6, alpha=7. Values 2 and 3 occur in local
cache entries: preserve them exactly for specialization equality. The legacy
compiler's vector shuffle supplies zero for them. The selectors are already
remapped by the compiler's GCN DstSelect rules, not raw descriptor bits.

``None`` means unavailable or invalid, including metadata with no fetch
attributes. A G3L2 recipe with count 0 needs no vertex side table; otherwise
``None`` is unknown, not a positive compatibility match. If no known variant
matches a draw, preserve the existing explicit error/capture path instead of
silently choosing variant 0. Caller must supply the .meta paired to the same
SPIR-V, not an arbitrary similarly named or stale file. In particular, a .g3l
sidecar does not by itself attest a separate .meta file. Legacy v33 has no
``fetchable`` field; its struct padding is not a fetchability flag. This table
does not represent the other upstream runtime or buffer specializations, so a
match on it alone is not a proof of full shader compatibility.

Source: gpu/shadps4/shader_recompiler/specialization.h (VsAttribSpecialization),
gpu/shadps4/video_core/renderer_vulkan/vk_pipeline_serialization.cpp
(StageSpecialization::Serialize), and gpu/shadps4/video_core/amdgpu/{resource,
pixel_format}.h. This module extracts data; it does not ship a shader cache.
"""

import struct


_META_HEADER = struct.pack("<II", 0x41520011, 33)
_VALID_SELECTORS = frozenset(range(8))
_MAX_ATTRIBUTES = 12


def vertex_fetch(meta, shader, recipe):
    """Extract one checked G3V1 table, or return None for unsupported metadata.

    The recipe cross-check catches accidentally mixed shader hashes, attribute
    layouts and number classes. It cannot prove a .meta belongs to a SPIR-V:
    that pairing must be established by the caller, as documented above.
    """
    if not isinstance(shader, int) or isinstance(shader, bool) or not 0 <= shader < 1 << 64:
        return None
    if not isinstance(meta, (bytes, bytearray)) or not isinstance(recipe, (bytes, bytearray)):
        return None
    if len(meta) < 482 or meta[:8] != _META_HEADER or meta[332:336] != b"0000":
        return None
    if len(recipe) < 16:
        return None

    try:
        magic, program, words, resources, base, count = struct.unpack_from("<4sQBBBB", recipe)
        if (magic != b"G3L2" or program != shader or words < 16 or base > 12 or
                count == 0 or count > _MAX_ATTRIBUTES or
                len(recipe) != 16 + 4 * resources + 10 * count):
            return None

        # This is the same cache program marker and table-length check used by
        # supplement.layout(), plus enough room for the v33 fixed sections.
        marker = meta.find(struct.pack("<Q", shader), 512)
        if marker < 6480 or marker + 40 > len(meta):
            return None
        if struct.unpack_from("<Q", meta, marker + 32)[0] != words:
            return None
        if struct.unpack_from("<Q", meta, 460)[0] != 40:
            return None
        if struct.unpack_from("<Q", meta, 474)[0] != count:
            return None
        attr_start = 482
        attr_end = attr_start + 9 * count
        if attr_end + 8 + 12 * count > len(meta) or attr_end + 8 + 12 * count > marker:
            return None
        if struct.unpack_from("<Q", meta, attr_end)[0] != count:
            return None

        recipe_attr = 16 + 4 * resources
        if recipe[recipe_attr:recipe_attr + 9 * count] != meta[attr_start:attr_end]:
            return None
        class_start = recipe_attr + 9 * count
        result = bytearray(b"G3V1")
        result.append(count)
        for i in range(count):
            pos = attr_end + 8 + 12 * i
            item = meta[pos:pos + 9]  # divisor, number class, four component selectors
            if item[4] > 2 or item[4] != recipe[class_start + i]:
                return None
            if any(selector not in _VALID_SELECTORS for selector in item[5:9]):
                return None
            result.extend(item)
        return bytes(result)
    except (OverflowError, struct.error):
        return None


def descriptor_specialization(word3):
    """Return the v33 class and remapped selectors for one GCN V# dword 3.

    This follows Buffer::GetNumberFmt(), GetNumberClass(), and DstSelect().
    It assumes no fetch-instruction format override; callers must first reject
    such recipes. A non-u32 input returns None. Divisor depends on the fetch
    instruction and runtime state and is not derived here. Preserve selector
    values 2 and 3 for comparison even though the v33 shader maps both to zero.
    """
    if not isinstance(word3, int) or isinstance(word3, bool) or not 0 <= word3 < 1 << 32:
        return None
    selectors = tuple((word3 >> (3 * i)) & 7 for i in range(4))
    if any(selector not in _VALID_SELECTORS for selector in selectors):
        return None
    data_format = (word3 >> 15) & 15
    number_format = (word3 >> 12) & 7

    # RemapNumberFormat followed by GetNumberClass.
    if (number_format in (2, 4) or (number_format == 0 and data_format in (4, 11, 13, 14)) or
            (number_format == 7 and data_format == 1)):
        number_class = 2
    elif number_format in (3, 5, 6):
        number_class = 1
    else:
        number_class = 0

    # Buffer descriptors have a 4-bit data format, so only these cases from
    # RemapSwizzle are reachable without an instruction format override.
    if data_format == 7:  # Format11_11_10
        selectors = (selectors[2], selectors[1], selectors[0], selectors[3])
    elif data_format == 8:  # Format10_10_10_2
        selectors = selectors[::-1]
    elif data_format in (1, 2, 4):  # single-channel formats
        selectors = tuple(4 if selector == 7 else selector for selector in selectors)
    return number_class, selectors
