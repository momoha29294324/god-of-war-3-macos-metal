# SPDX-License-Identifier: GPL-2.0-or-later
"""Describe offline shader layouts without reading guest memory or running Metal.

The checks mirror the static parts of Geometry.inc's g3Layout and Screen.m's
G3V1 loader. Passing them does not establish that a draw can be bound: the
guest addresses, descriptors, live specialization and Metal reflection are
only available at runtime. GSR2 counts and image types describe its stored
neutral descriptor template, not the guest's live descriptors.
"""

import hashlib
import re
import struct


_NAME = re.compile(r"g3_([0-9a-f]{16})_(0|[1-9][0-9]*)\Z")
_STAGES = {"vertex", "fragment", "compute"}
_SOFTWARE_STAGE = {"fragment": 0, "vertex": 3, "compute": 5}
_MAX_ATTRIBUTES = 12
_MAX_PER_RESOURCE = 12


def _u64(data, offset):
    if offset < 0 or offset + 8 > len(data):
        raise ValueError("Truncated layout")
    return struct.unpack_from("<Q", data, offset)[0]


def _attributes(data, offset, count):
    if count > _MAX_ATTRIBUTES or offset + count * 9 > len(data):
        raise ValueError("Invalid attribute count or length")
    for index in range(count):
        row = data[offset + index * 9:offset + (index + 1) * 9]
        if row[0] != index or row[3] > 14 or any(row[5:9]):
            raise ValueError("Invalid attribute description")


def _compact(data, program, stage):
    if len(data) < 16:
        raise ValueError("Truncated compact layout")
    magic, actual, words, resources, _base, count = struct.unpack_from("<4sQBBBB", data)
    if actual != program or words < 16 or count > _MAX_ATTRIBUTES:
        raise ValueError("Invalid compact layout header")
    if magic == b"G3P2" and stage != "fragment":
        raise ValueError("G3P2 is a fragment layout")
    if len(data) != 16 + 4 * resources + 10 * count:
        raise ValueError("Invalid compact layout length")

    counts = {"buffers": 0, "images": 0, "samplers": 0}
    names = ("buffers", "images", "samplers")
    image_sources = []
    used_words = 0
    for index in range(resources):
        kind, slot, start = struct.unpack_from("<BBH", data, 16 + 4 * index)
        if kind >= len(names):
            raise ValueError("Unknown resource kind")
        if kind == 1:
            image_sources.append([slot, start])
        width = 8 if kind == 1 else 4
        used_words += width
        if used_words > 192 or (slot == 255 and start + width > 16) or (slot != 255 and slot > 14):
            raise ValueError("Resource descriptor outside layout bounds")
        key = names[kind]
        counts[key] += 1
        if counts[key] > _MAX_PER_RESOURCE:
            raise ValueError("Too many resource descriptors")

    _attributes(data, 16 + 4 * resources, count)
    return count, counts, None, image_sources


def _gsr2(data, program, stage):
    if (len(data) < 48 or data[:8] != b"GSR2\x02\0\0\0" or
            _u64(data, 8) != ((352 << 32) | 288) or _u64(data, 16) != program):
        raise ValueError("Invalid GSR2 header")
    if struct.unpack_from("<I", data, 28)[0] != _SOFTWARE_STAGE[stage]:
        raise ValueError("GSR2 software stage does not match")
    words = _u64(data, 40)
    if words < 16 or words > 128 or words % 4:
        raise ValueError("Invalid GSR2 descriptor length")

    # Reconstruct historical image routing only. The renderer accepts
    # compiler maps and never reads descriptors from a GSR2 snapshot.
    offset = 48 + words * 4 + 16 + 12 + 288
    if len(data) < offset + 8 + 128 + 8 or _u64(data, offset) != 128:
        raise ValueError("Truncated GSR2 specialization")
    offset += 8 + 128
    fetch_size = _u64(data, offset)
    count = 0
    if fetch_size:
        if fetch_size != 40 or len(data) < offset + 22:
            raise ValueError("Invalid GSR2 vertex specialization")
        count = _u64(data, offset + 14)
        if count > _MAX_ATTRIBUTES:
            raise ValueError("Too many GSR2 attributes")
        attr = offset + 22
        end = attr + count * 9
        if len(data) < end + 8 + count * 12 or _u64(data, end) != count:
            raise ValueError("Truncated GSR2 attributes")
        _attributes(data, attr, count)

    # Template types and positions reproduce the image builder's old checks.
    # They cannot prove guest addresses or the compiled argument order.
    counts = [0, 0, 0]  # buffers, images, samplers
    template_types = {}
    image_sources = []
    index = 0
    while index < words:
        row = struct.unpack_from("<4I", data, 48 + index * 4)
        if any(row):
            if row[3] >> 31:
                if index + 8 > words:
                    raise ValueError("Truncated GSR2 image descriptor")
                kind = 1
                template_types[counts[1]] = row[3] >> 28
                image_sources.append([255, index] if index < 16 else [2, index-16])
                index += 4
            elif row[0] == 1 and row[3]:
                kind = 0
            else:
                kind = 2
            counts[kind] += 1
            if counts[kind] > _MAX_PER_RESOURCE:
                raise ValueError("Too many GSR2 resource descriptors")
        index += 4
    return count, dict(zip(("buffers", "images", "samplers"), counts)), template_types, image_sources


def _validate_fetch(fetch, count, stage):
    if stage != "vertex":
        raise ValueError("G3V1 requires a vertex stage")
    if (len(fetch) < 5 or fetch[:4] != b"G3V1" or fetch[4] > _MAX_ATTRIBUTES or
            fetch[4] != count or len(fetch) != 5 + 9 * count):
        raise ValueError("Invalid G3V1 table")
    for index in range(count):
        item = fetch[5 + 9 * index:5 + 9 * (index + 1)]
        if item[4] > 2 or any(selector > 7 for selector in item[5:9]):
            raise ValueError("Invalid G3V1 specialization")


def describe(name: str, stage: str, recipe: bytes, fetch: bytes | None = None) -> dict:
    """Return a static layout summary, raising ValueError for invalid input.

    Hashes cover the exact supplied bytes. GSR2 may have trailing catalogue
    data; this function does not verify its optional trailing digest. G3L2 has
    no encoded stage, so its stage is supplied by the caller. GSR2 counts and
    template_types refer to stored templates, never actual guest textures.
    G3V1 validates structure and attribute count, not a live vertex-input match.
    """
    match = _NAME.fullmatch(name) if isinstance(name, str) else None
    if not match or int(match.group(2)) >= 32:
        raise ValueError("Invalid shader name")
    if not isinstance(stage, str) or stage not in _STAGES:
        raise ValueError("Invalid shader stage")
    if not isinstance(recipe, bytes) or (fetch is not None and not isinstance(fetch, bytes)):
        raise ValueError("Layout and fetch must be bytes")
    program = int(match.group(1), 16)
    if recipe[:4] in (b"G3L2", b"G3P2"):
        count, counts, template_types, image_sources = _compact(recipe, program, stage)
    elif recipe[:4] == b"GSR2":
        count, counts, template_types, image_sources = _gsr2(recipe, program, stage)
    else:
        raise ValueError("Unknown shader layout format")
    base = (struct.unpack_from("<I", recipe, 68 + 4*_u64(recipe, 40))[0]
            if recipe[:4] == b"GSR2" else recipe[14])
    if fetch is not None:
        _validate_fetch(fetch, count, stage)
    return {"name": name, "stage": stage, "format": recipe[:4].decode("ascii"), "base": base,
            "sha256": hashlib.sha256(recipe).hexdigest(), **counts, "attributes": count,
            "template_types": template_types, "image_sources": image_sources,
            "fetch_sha256": hashlib.sha256(fetch).hexdigest() if fetch is not None else None}
