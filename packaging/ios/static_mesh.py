# SPDX-License-Identifier: GPL-2.0-or-later
"""Find checked WAD mesh-stream candidates for offline vertex shaders.

Adapted from OlympusPort tools/aot/contrato.cpp, Scan, Geometry and VertexJob.
The caller must first obtain ``data`` using complete_shaders.verified_file(info,
...) against the validated requirements document. These candidates describe
static material/model links, not the current draw. At use, validate the exact
shader code and GCN specialization against the draw's current bindings.
"""
from collections import defaultdict
import re
import struct

from shader_inventory import mc
from shader_techniques import techniques

_MAX_BYTES = 512 << 20  # matches complete_shaders.verified_file
_MAX_WORK = 2_000_000
_MAX_MASKS = 100_000
_MAX_MASKS_PER_DECLARATION = 256


class _Budget:
    def __init__(self, size):
        self.remaining = min(_MAX_WORK, max(4096, size // 4))

    def take(self, count=1):
        if count < 0 or count > self.remaining:
            raise ValueError("WAD mesh traversal exceeds work limit")
        self.remaining -= count


class _Record:
    def __init__(self, data, start, size):
        self.data, self.start, self.end = data, start, start + size
        if start < 0 or size < 0 or self.end > len(data):
            raise ValueError("WAD record outside source")

    def span(self, at, length):
        if length < 0 or at < self.start or at + length > self.end:
            raise ValueError("WAD mesh reference outside record")
        return at

    def number(self, at, fmt):
        size = struct.calcsize(fmt)
        return struct.unpack_from(fmt, self.data, self.span(at, size))[0]

    def relative(self, at):
        return self.span(at + self.number(at, "<i"), 1)


def _geometry(record, budget):
    """Return (material-order index, source set) for every version-1 mesh."""
    d, base = record.data, record.start
    record.span(base, 0x18)
    groups = record.number(base + 8, "<H")
    budget.take(groups)
    record.span(base + 0x18, groups * 4)
    result = []
    for g in range(groups):
        group = base + record.number(base + 0x18 + g * 4, "<I")
        record.span(group, 4)
        lods = d[group + 2]
        budget.take(lods)
        record.span(group + 4, lods * 4)
        for l in range(lods):
            lod = group + record.number(group + 4 + l * 4, "<I")
            record.span(lod, 0x14)
            parts = record.number(lod + 4, "<H")
            budget.take(parts)
            table = record.relative(lod + 0x10)
            record.span(table, parts * 4)
            for p in range(parts):
                part = record.relative(table + p * 4)
                if record.number(part, "<I") & 0xfff00ff != 0x17:
                    continue
                record.span(part, 0x20)
                material = record.number(part + 8, "<H")
                meshes = record.number(part + 0x10, "<I")
                budget.take(meshes)
                first = part + record.number(part + 0x18, "<Q")
                record.span(first, meshes * 0x24)
                for m in range(meshes):
                    mesh = first + m * 0x24
                    streams = record.number(mesh, "<H")
                    budget.take(streams)
                    if streams:
                        first_stream = record.relative(mesh + 0x14)
                        record.span(first_stream, streams * 12)
                        sources = frozenset(d[first_stream + s * 12 + 5] for s in range(streams))
                    else:
                        sources = frozenset()
                    result.append((material, sources))
    return result


def _material(record, budget):
    base, d = record.start, record.data
    record.span(base, 0x58)
    flags = record.number(base + 0x4c, "<I")
    layers = record.number(base + 0x50, "<H")
    budget.take(layers)
    at, keys = base + 0x58, []
    for _ in range(layers):
        record.span(at, 0x80)
        textures = d[at + 0x18]
        record.span(at + 0x80, textures * 0x68)
        keys.append(f"{record.number(at + 0x24, '<I'):08x}")
        at += 0x80 + textures * 0x68
    return flags, keys


def _declaration(item):
    """Check the fields needed to bind a technique to its own mesh slots."""
    if not isinstance(item, dict):
        raise ValueError("Invalid technique inventory")
    ident, key, package, rows = (item.get(k) for k in ("vertex", "key", "package", "vertices"))
    if (not isinstance(ident, str) or not re.fullmatch(r"[0-9a-f]{16}", ident) or
            not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{8}", key) or
            not isinstance(package, str) or not isinstance(rows, list) or len(rows) > 16):
        raise ValueError("Invalid vertex technique inventory")
    declaration, slots = [], set()
    for row in rows:
        if (not isinstance(row, (list, tuple)) or len(row) != 3 or
                any(not isinstance(x, int) or isinstance(x, bool) for x in row)):
            raise ValueError("Invalid vertex declaration")
        slot, source, encoding = row
        if not 0 <= slot < 16 or not 0 <= source < 2048 or not 0 <= encoding < 512 or slot in slots:
            raise ValueError("Invalid vertex declaration")
        slots.add(slot)
        declaration.append((slot, source, encoding))
    return package, key, ident, tuple(declaration)


def extra_modes(data: bytes, info: dict) -> dict[tuple[str, tuple], set[tuple[int, ...]]]:
    """Map verified (VS id, declaration) to extra enabled-slot tuples.

    Only mesh -> model -> material layer -> same-WAD technique links produce
    candidates. Full and rigid (sources 8 and 10 absent) are omitted. The
    supplied WAD must already have been checked with batch.verified_file;
    ``info`` must be that file's entry in the validated requirements document.
    Missing links are omitted. Ambiguous duplicate names are never resolved by
    picking one arbitrarily. Malformed references and excessive traversal raise
    ValueError, so callers can fall back to the existing full/rigid candidates.
    """
    if (not isinstance(data, bytes) or len(data) > _MAX_BYTES or not isinstance(info, dict) or
            type(info.get("size")) is not int or info["size"] != len(data) or
            not isinstance(info.get("techniques"), list)):
        raise ValueError("Expected an already verified WAD and its inventory entry")
    budget = _Budget(len(data))
    budget.take(len(info["techniques"]))
    expected = set()
    for item in info["techniques"]:
        if isinstance(item, dict) and "vertex" not in item:
            continue
        expected.add(_declaration(item))
    packages = {row[0] for row in expected}
    by_key = defaultdict(set)
    materials, geometry = {}, {}
    ambiguous = set()
    groups, models = [], []

    def save(table, name, value):
        if name in table:
            ambiguous.add(name)
        else:
            table[name] = value

    for start, size, _tag, name in mc.records(data):
        budget.take()
        kind = struct.unpack_from("<I", data, start - 64)[0]
        if kind == 2:
            groups.append([False, []])
        elif kind == 1 and not size and groups:
            groups[-1][1].append(name)
        elif kind == 3 and groups:
            is_model, refs = groups.pop()
            if is_model:
                models.append(refs)
        if kind == 0x520001:
            record = _Record(data, start, size)
            version = (record.number(start, "<I") >> 16) & 0xfff
            if version == 1:
                save(geometry, name, _geometry(record, budget))
            elif version == 2 and groups:
                groups[-1][0] = True
        elif kind == 0x560001:
            save(materials, name, _material(_Record(data, start, size), budget))
        elif kind == 0x770001 and name in packages:
            # Re-read linked declarations from the verified WAD. A material
            # key from one package cannot authorize an invented technique.
            for raw, _stages in techniques(data, start, size):
                budget.take()
                if "vertex" not in raw:
                    continue
                candidate = _declaration(dict(package=name, **raw))
                if candidate in expected:
                    _, key, ident, vertices = candidate
                    by_key[key].add((ident, vertices))
    if groups:
        raise ValueError("Unclosed WAD model group")

    edges = defaultdict(set)
    for refs in models:
        budget.take(len(refs))
        if any(name in ambiguous for name in refs):
            continue
        material_order = [materials[name] for name in refs if name in materials]
        for name in refs:
            for index, sources in geometry.get(name, ()):
                budget.take()
                if index >= len(material_order):
                    continue
                flags, keys = material_order[index]
                if flags & 0x1000:  # pass-shader materials are not mesh-linked jobs
                    continue
                budget.take(len(keys))
                for key in keys:
                    edges[key].add(sources)

    result = {}
    count = 0
    for key, source_sets in edges.items():
        for ident, vertices in by_key.get(key, ()):
            budget.take(len(source_sets) * max(1, len(vertices)))
            full = tuple(sorted(slot for slot, _source, _encoding in vertices))
            rigid = tuple(sorted(slot for slot, source, _encoding in vertices if source not in (8, 10)))
            for sources in source_sets:
                slots = tuple(sorted(slot for slot, source, _encoding in vertices if source in sources))
                if slots == full or slots == rigid:
                    continue
                identity = ident, vertices
                modes = result.setdefault(identity, set())
                if slots not in modes:
                    modes.add(slots)
                    count += 1
                    if count > _MAX_MASKS or len(modes) > _MAX_MASKS_PER_DECLARATION:
                        raise ValueError("Too many WAD mesh candidates")
    return result
