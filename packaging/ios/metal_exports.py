# SPDX-License-Identifier: GPL-2.0-or-later
"""Inspect the final iPhoneOS Metal library, not source names or cache receipts.

This deliberately supports only the executable MTLB 1.2.9 / AIR layout emitted
by the Apple toolchain used by this project. Unknown layouts and resource kinds
fail closed. Apple ``metal-opt`` disassembles each embedded AIR module; the
function-table name and stage must agree with its actual entry-point metadata.
No Metal device, shader source or game assets are needed.
"""
from concurrent.futures import ThreadPoolExecutor
import aux_layout
from functools import lru_cache
import hashlib
import os
import re
import struct
import subprocess


_STAGES = {0: "vertex", 1: "fragment", 2: "compute"}
_AIR_STAGES = {"vertex": "vertex", "fragment": "fragment", "kernel": "compute"}
# The first air.* token of an AIR argument describes its category. These are
# shader inputs, not separate resource bindings. Other categories are rejected
# until their binding semantics can be verified.
_INPUTS = {
    "vertex_input", "fragment_input", "position", "barycentric_coord",
    "front_facing", "vertex_id", "instance_id", "base_vertex", "base_instance",
    "primitive_id", "sample_id", "sample_mask", "point_coord",
    "thread_position_in_grid", "thread_position_in_threadgroup",
    "threadgroup_position_in_grid", "thread_index_in_threadgroup",
    "threads_per_threadgroup", "threadgroups_per_grid",
    "thread_index_in_quadgroup", "thread_index_in_simdgroup",
    "simdgroup_index_in_threadgroup", "simdgroups_per_threadgroup",
}
_IDENTIFIER = re.compile(r'^!([0-9]+) = (?:distinct )?!\{(.*)\}$')
_STAGE = re.compile(r'^!air\.(vertex|fragment|kernel) = !\{(.*)\}$')
_ENTRY = re.compile(r'@("(?:[^"\\]|\\[0-9A-Fa-f]{2})+"|[-a-zA-Z$._0-9]+)\s*,\s*!(\d+)\s*,\s*!(\d+)(?:\s*,\s*!"[^"\\]*")*\s*$')
_ARG_KIND = re.compile(r'^i32\s+\d+,\s*!"air\.([A-Za-z0-9_]+)"')
_LOCATION = re.compile(r'!"air\.location_index",\s*i32\s+(\d+),\s*i32\s+(\d+)')
_ARG_TYPE = re.compile(r'!"air\.arg_type_name",\s*!"([^"\\]*)"')
_TEXTURE = re.compile(r'((?:texture|depth)[A-Za-z0-9_]+)<.+>')
_TEXTURE_ARRAY = re.compile(r'array<((?:texture|depth)[A-Za-z0-9_]+)<.+>,\s*(\d+)>')
_TRIPLE = re.compile(r'^target triple = "air64(?:_v\d+)?-apple-ios\d+\.\d+(?:\.\d+)?"$', re.MULTILINE)


def _fail(reason):
    raise ValueError("Unsupported or malformed iPhoneOS Metal library: " + reason)


def _u32(blob, offset):
    if offset < 0 or offset + 4 > len(blob):
        _fail("truncated 32-bit field")
    return struct.unpack_from("<I", blob, offset)[0]


def _metadata_offsets(blob, start, size):
    """Validate one metadata section and return its record-start offsets."""
    end = start + size
    pos = start
    offsets = set()
    while pos < end:
        offsets.add(pos - start)
        length = _u32(blob, pos)
        stop = pos + 4 + length
        if length < 4 or stop > end:
            _fail("invalid metadata record length")
        p = pos + 4
        while p < stop and blob[p:p + 4] != b"ENDT":
            if p + 6 > stop:
                _fail("truncated metadata tag")
            length = struct.unpack_from("<H", blob, p + 4)[0]
            p += 6 + length
        if p + 4 != stop or blob[p:p + 4] != b"ENDT":
            _fail("invalid metadata terminator or tag length")
        pos = stop
    if pos != end:
        _fail("invalid metadata section")
    return offsets


def _records(blob):
    if not isinstance(blob, bytes) or len(blob) < 88:
        _fail("missing header")
    # Header format version, executable file type, 64-bit AIR, iOS device.
    # The macOS flag and iOS Simulator platform both differ here.
    if blob[:12] != b"MTLB\x01\x00\x02\x00\x09\x00\x00\x82":
        _fail("expected MTLB 1.2.9 executable for iPhoneOS air64")
    if struct.unpack_from("<Q", blob, 16)[0] != len(blob):
        _fail("file length mismatch")
    foff, fsize, public, public_size, private, private_size, modules, modules_size = struct.unpack_from("<8Q", blob, 24)
    if not (foff == 88 and public == foff + 4 + fsize + 4 and
            private == public + public_size and modules == private + private_size and
            modules + modules_size == len(blob)):
        _fail("invalid section layout")
    table_end = foff + 4 + fsize
    if blob[table_end:table_end + 4] != b"ENDT":
        _fail("missing function-list terminator")
    public_records = _metadata_offsets(blob, public, public_size)
    private_records = _metadata_offsets(blob, private, private_size)
    count = _u32(blob, foff)
    if not count or count > fsize // 4:
        _fail("invalid function count")
    pos = foff + 4
    names = set()
    entries = []
    pub_used, priv_used = set(), set()
    intervals = []
    for _ in range(count):
        size = _u32(blob, pos)
        end = pos + size
        if size < 8 or end > table_end:
            _fail("invalid function record length")
        p = pos + 4
        fields = {}
        while p < end and blob[p:p + 4] != b"ENDT":
            if p + 6 > end:
                _fail("truncated function tag")
            tag = blob[p:p + 4]
            length = struct.unpack_from("<H", blob, p + 4)[0]
            stop = p + 6 + length
            if tag in fields or stop > end:
                _fail("duplicate or truncated function tag")
            fields[tag] = blob[p + 6:stop]
            p = stop
        if p + 4 != end or blob[p:p + 4] != b"ENDT":
            _fail("invalid function record terminator")
        if set(fields) != {b"NAME", b"TYPE", b"HASH", b"MDSZ", b"OFFT", b"VERS"}:
            _fail("unsupported function record tags")
        name_bytes = fields[b"NAME"]
        if len(name_bytes) < 2 or name_bytes[-1:] != b"\0" or b"\0" in name_bytes[:-1]:
            _fail("invalid function name")
        try:
            name = name_bytes[:-1].decode("utf-8")
        except UnicodeDecodeError:
            _fail("non-UTF-8 function name")
        if not name.isprintable() or name in names:
            _fail("duplicate or unprintable function name")
        names.add(name)
        if len(fields[b"TYPE"]) != 1 or fields[b"TYPE"][0] not in _STAGES:
            _fail("unsupported shader stage")
        if (len(fields[b"HASH"]) != 32 or len(fields[b"MDSZ"]) != 8 or
                len(fields[b"OFFT"]) != 24 or len(fields[b"VERS"]) != 8):
            _fail("invalid function field length")
        stage = _STAGES[fields[b"TYPE"][0]]
        module_size = struct.unpack("<Q", fields[b"MDSZ"])[0]
        pub_offset, priv_offset, module_offset = struct.unpack("<3Q", fields[b"OFFT"])
        if (pub_offset not in public_records or priv_offset not in private_records or
                pub_offset in pub_used or priv_offset in priv_used):
            _fail("invalid or shared metadata offset")
        pub_used.add(pub_offset)
        priv_used.add(priv_offset)
        if module_size < 24 or module_offset + module_size > modules_size:
            _fail("invalid AIR module range")
        module = blob[modules + module_offset:modules + module_offset + module_size]
        if hashlib.sha256(module).digest() != fields[b"HASH"]:
            _fail("AIR module hash mismatch")
        signature, version, bitcode_offset, bitcode_size, cpu = struct.unpack_from("<4s4I", module)
        bitcode_end = bitcode_offset + bitcode_size
        if (signature != b"\xde\xc0\x17\x0b" or version != 0 or bitcode_offset != 20 or
                cpu != 0xffffffff or bitcode_size < 4 or bitcode_end > len(module) or
                module[bitcode_offset:bitcode_offset + 4] != b"BC\xc0\xde" or
                len(module) - bitcode_end >= 16 or any(module[bitcode_end:])):
            _fail("invalid AIR bitcode wrapper")
        intervals.append((module_offset, module_offset + module_size))
        entries.append((name, stage, module))
        pos = end
    if pos != table_end or pub_used != public_records or priv_used != private_records:
        _fail("function count or metadata record count mismatch")
    expected = 0
    for start, end in sorted(intervals):
        if start != expected:
            _fail("overlapping or unreferenced AIR modules")
        expected = end
    if expected != modules_size:
        _fail("unreferenced AIR module bytes")
    return entries


@lru_cache(maxsize=1)
def _metal_opt():
    try:
        result = subprocess.run(["xcrun", "--sdk", "iphoneos", "--find", "metal-opt"],
                                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True)
    except (OSError, subprocess.SubprocessError) as exc:
        _fail("Apple offline metal-opt is unavailable: " + str(exc))
    path = result.stdout.strip()
    if not path:
        _fail("Apple offline metal-opt is unavailable")
    return path


def _symbol(token):
    if not token.startswith('"'):
        return token
    token = token[1:-1]
    out = bytearray()
    i = 0
    while i < len(token):
        if token[i] == "\\":
            out.append(int(token[i + 1:i + 3], 16))
            i += 3
        else:
            out.extend(token[i].encode("utf-8"))
            i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        _fail("invalid AIR entry name")


def _references(value):
    if not value.strip():
        return []
    pieces = value.split(",")
    if any(not re.fullmatch(r'\s*!\d+\s*', p) for p in pieces):
        _fail("unsupported AIR metadata reference list")
    return [int(p.strip()[1:]) for p in pieces]


def _reflect(ir, name, stage, with_bindings, with_access=False):
    if not _TRIPLE.search(ir):
        _fail("AIR module target is not iPhoneOS device")
    nodes, stages = {}, []
    for line in ir.splitlines():
        m = _IDENTIFIER.fullmatch(line)
        if m:
            ident = int(m.group(1))
            if ident in nodes:
                _fail("duplicate AIR metadata node")
            nodes[ident] = m.group(2)
        m = _STAGE.fullmatch(line)
        if m:
            stages.append((m.group(1), _references(m.group(2))))
    if len(stages) != 1 or len(stages[0][1]) != 1 or _AIR_STAGES[stages[0][0]] != stage:
        _fail("function-table stage disagrees with AIR entry")
    root = nodes.get(stages[0][1][0])
    match = _ENTRY.search(root or "")
    if not match or _symbol(match.group(1)) != name:
        _fail("function-table name disagrees with AIR entry")
    if not re.search(r'^define\b[^\n]* @' + re.escape(match.group(1)) + r'\(', ir, re.MULTILINE):
        _fail("AIR entry has no function definition")
    if int(match.group(2)) not in nodes or int(match.group(3)) not in nodes:
        _fail("missing AIR entry metadata")
    result = {"stage": stage, "textures": {}, "buffers": [], "samplers": []}
    if not with_bindings:
        return result
    resources = {"texture": {}, "buffer": set(), "sampler": set()}
    for ref in _references(nodes[int(match.group(3))]):
        arg = nodes.get(ref)
        kind_match = _ARG_KIND.match(arg or "")
        if not kind_match:
            _fail("unsupported AIR argument record")
        kind = kind_match.group(1)
        if kind in _INPUTS:
            continue
        if kind not in resources:
            _fail("unsupported AIR resource category " + kind)
        loc = _LOCATION.findall(arg)
        if len(loc) != 1:
            _fail("missing or ambiguous AIR resource location")
        slot, count = map(int, loc[0])
        if count < 1 or count > 1024 or slot + count > 65536:
            _fail("invalid AIR resource array range")
        if '!"air.arg_unused"' in arg:
            result.setdefault("unused", {}).setdefault(kind, []).extend(range(slot, slot+count))
        if kind == "buffer":
            names = re.findall(r'!"air\.arg_name", !"([^"]*)"', arg)
            if len(names) == 1:
                result.setdefault("buffer_names", {})[slot] = names[0]
            if "AuxData" in _ARG_TYPE.findall(arg) or "push_data" in names:
                if _ARG_TYPE.findall(arg) != ["AuxData"]:
                    _fail(f"{stage}/{name}: missing AuxData type")
                try:
                    result["aux"] = aux_layout.match_air(arg, nodes, slot, count)
                except ValueError as exc:
                    _fail(f"{stage}/{name}: {exc}")
        if kind == "texture":
            types = _ARG_TYPE.findall(arg)
            if len(types) != 1:
                _fail("missing or ambiguous AIR texture type")
            typ = types[0]
            direct, array = _TEXTURE.fullmatch(typ), _TEXTURE_ARRAY.fullmatch(typ)
            if array:
                if int(array.group(2)) != count:
                    _fail("texture array count disagrees with AIR location")
                shape = array.group(1)
            elif direct and count == 1:
                shape = direct.group(1)
            else:
                _fail("unsupported AIR texture type " + typ)
            for index in range(slot, slot + count):
                if index in resources[kind]:
                    _fail("overlapping AIR texture locations")
                resources[kind][index] = shape
        else:
            for index in range(slot, slot + count):
                if index in resources[kind]:
                    _fail("overlapping AIR resource locations")
                resources[kind].add(index)
        if with_access and kind in ("buffer", "texture"):
            access = re.findall(r'!"air\.(read_write|read|write|sample)"', arg)
            if len(access) != 1:
                _fail("missing or ambiguous AIR resource access")
            for index in range(slot, slot + count):
                result.setdefault("access", {}).setdefault(kind, {})[index] = access[0]
    result["textures"] = dict(sorted(resources["texture"].items()))
    result["buffers"] = sorted(resources["buffer"])
    result["samplers"] = sorted(resources["sampler"])
    return result


def _inspect(blob, with_bindings, with_access=False):
    entries = _records(blob)
    tool = _metal_opt()

    def disassemble(entry):
        name, stage, module = entry
        try:
            result = subprocess.run([tool, "-S", "-o", "-"], input=module,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    check=True)
            ir = result.stdout.decode("utf-8")
        except (OSError, subprocess.SubprocessError, UnicodeDecodeError) as exc:
            _fail("Apple AIR disassembly failed for " + name + ": " + str(exc))
        return name, _reflect(ir, name, stage, with_bindings, with_access is True or with_access == stage)

    # metal-opt processes independent modules concurrently and no device is used.
    if len(entries) == 1:
        return dict([disassemble(entries[0])])
    workers = min(8, os.cpu_count() or 1, len(entries))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(disassemble, entries))


def inspect_library(blob: bytes, *, with_access=False) -> dict:
    """Return exported stages and declared direct bindings from an iPhoneOS library.

    Pass True or a stage name for read/write access on all or selected entries.
    For each name, ``textures`` maps each texture index to the AIR texture shape;
    ``buffers`` and ``samplers`` contain sorted binding indices. Indirect argument
    buffers and unknown argument/resource forms raise ValueError. AIR's declared
    resources can include arguments marked unused and do not prove runtime use.
    """
    return _inspect(blob, True, with_access)


def exports(blob: bytes) -> dict[str, str]:
    """Return exported function name -> vertex/fragment/compute, or raise ValueError."""
    return {name: entry["stage"] for name, entry in _inspect(blob, False).items()}
