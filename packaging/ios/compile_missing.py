#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fill an offline Metal shader cache from one failing Mac replay draw."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

from shaders import entry_point
from supplement import layout, programs, sidecar


def source(index, game, ident, expected_stage):
    offset, length, stage, sha, name = index[ident]
    path = (game / name).resolve()
    if stage != expected_stage or not path.is_relative_to(game.resolve()) or not 0 < length <= 65536:
        raise ValueError("Invalid shader stage, path or length")
    with path.open('rb') as stream:
        stream.seek(offset)
        code = stream.read(length)
        if len(code) != length or hashlib.sha256(code).hexdigest() != sha:
            raise ValueError(f"Stale WAD program index for {ident:016x}")
        # Validate the OrbShdr link independently of the index.
        token, distance = struct.unpack_from('<II', code)
        if token != 0xbeeb03ff or distance >= 8192 or (distance+1)*8 < length:
            raise ValueError("Invalid GCN header")
        stream.seek(offset+(distance+1)*8)
        magic, flags, value = struct.unpack('<8sI4xQ', stream.read(24))
        if magic != b'OrbShdr\x07' or flags >> 8 != length or (flags >> 2) & 15 != stage or value != ident:
            raise ValueError("Invalid GCN footer")
    return code


def vertices(index, game, ident, cache):
    # Different IDs can name identical code. Keep *all* fetch classes and
    # require the same layout to produce the same MSL, including bindings.
    target = source(index, game, ident, 1)
    selected = {}
    existing = {}
    for path in programs(cache):
        other = int(path.name[2:18], 16)
        if other not in index or index[other][1:4] != index[ident][1:4]:
            continue
        if source(index, game, other, 1) != target:
            raise ValueError("Inconsistent vertex bytecode")
        permutation = int(path.stem[19:])
        key = other ^ ((permutation+0x9e3779b9+(other << 12)+(other >> 4)) & 0xffffffffffffffff)
        meta = path.with_name(f"0x{key:016x}.meta")
        if not meta.is_file():
            continue
        row = layout(meta.read_bytes(), other)
        if not row:
            continue
        data = path.read_bytes()
        stage, name = entry_point(data)
        if stage != "vert":
            raise ValueError("Expected a vertex program")
        msl = subprocess.check_output(["spirv-cross", "--msl", "--msl-ios", "--msl-version", "40000",
                                      "--rename-entry-point", name, "g3_compare", stage, "-"], input=data)
        record = row[:4] + struct.pack("<Q", ident) + row[12:]
        if record in selected and selected[record][0] != msl:
            raise ValueError(f"Ambiguous vertex specialization for {ident:016x}")
        selected.setdefault(record, (msl, data))
        if ident == other:
            existing[permutation] = record
    if not 1 <= len(selected) <= 32:
        raise ValueError(f"Unsupported vertex specializations for {ident:016x}")
    # Geometry.inc selects by the classes of the actual vertex descriptors.
    if len({r[-r[15]:] if r[15] else b'' for r in selected}) != len(selected):
        raise ValueError("Indistinguishable vertex input classes")
    used = set(existing.values())
    free = iter(i for i in range(32) if i not in existing)
    return {next(free): (data, record) for record, (_, data) in selected.items() if record not in used}


def fragment(compiler, capture, index, game, ident, work):
    code = work / "fragment.bin"
    code.write_bytes(source(index, game, ident, 0))
    out = work / "fragment.spv"
    locations = subprocess.check_output([compiler, capture, code, f"{ident:016x}", out], text=True)
    rows = [struct.pack("<BBH", *map(int, line.split())) for line in locations.splitlines()]
    return out.read_bytes(), struct.pack("<4sQBBBB", b"G3P2", ident, 16, len(rows), 0, 0) + b''.join(rows)


def build(args):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "macos/native"))
    import shader_catalog
    ids = {int(name, 16) for name in args.vertex}
    if args.capture:
        match = re.fullmatch(r"missing-([0-9a-f]{16})-([0-9a-f]{16})\.regs", args.capture.name)
        if not match or not args.compiler:
            raise ValueError("Expected --compiler and missing-VS-PS.regs from G3_CAPTURE_MISSING")
        vs, ps = (int(value, 16) for value in match.groups())
        ids.add(vs)
    if not ids:
        raise ValueError("Specify a failing capture or at least one vertex program to extend")
    shader_catalog.build(args.game, args.index)
    index = {}
    for line in (args.index / 'programs.tsv').read_text().splitlines():
        ident, offset, length, stage, digest, name = line.split('\t')
        index[int(ident, 16)] = (int(offset), int(length), int(stage), digest, name)
    args.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        work = Path(tmp)
        programs_out = {vs: vertices(index, args.game, vs, args.cache) for vs in ids}
        count = sum(map(len, programs_out.values()))
        if args.capture:
            programs_out[ps] = {0: fragment(args.compiler, args.capture, index, args.game, ps, work)}
        for shader, variants in programs_out.items():
            for i, (data, record) in variants.items():
                path = work / f"0x{shader:016x}_{i}.spv"
                path.write_bytes(data)
                path.with_suffix(".g3l").write_bytes(hashlib.sha256(data).digest()+record)
                sidecar(path, shader, entry_point(data)[0])
                for item in (path.with_suffix(".g3l"), path):
                    dest = args.out / item.name
                    if dest.exists() and item.read_bytes() != dest.read_bytes():
                        raise ValueError(f"Conflicting specialization of {item.name}")
        for item in sorted(work.glob('0x*')):
            item.replace(args.out / item.name)
        print(f"Compiled {count} vertex variants, {int(bool(args.capture))} fragment")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--compiler", type=Path)
    parser.add_argument("--vertex", action="append", default=[])
    for option in ("game", "index", "out"):
        parser.add_argument("--" + option, type=Path, required=True)
    parser.add_argument("--cache", default=os.environ.get("GOW3_IOS_SHADER_CACHE"))
    options = parser.parse_args()
    if not options.cache:
        parser.error("set --cache to the original SPIR-V capture directories")
    build(options)
