# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile local Metal 4 utilities and optional offline shader cache additions."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess

import shader_tuning
from aot import HERE
from shaders import cross_args, entry_point, final_msl, shader_toolchain
from shader_recipe import entry_key, linked_key, publish_receipt, receipt_matches
from vertex_fetch import vertex_fetch


def layout(meta, shader):
    """Export locations only. Drop guest addresses, walker code and raw cache entries."""
    offset = meta.find(struct.pack("<Q", shader), 512)
    if (offset < 6480 or len(meta) < offset + 40 or meta[:8] != struct.pack("<II", 0x41520011, 33)
            or meta[332:336] != b"0000"):
        raise ValueError("Unsupported local shader metadata")
    words, = struct.unpack_from("<Q", meta, offset+32)
    # G3L2 encodes source-table length in one byte. The emitted layout
    # packs selected descriptors, bounded separately to 12 of each type.
    if not 16 <= words <= 255:
        raise ValueError("Unexpected descriptor table")
    base, = struct.unpack_from("<I", meta, 28)
    # The arm64 cache stores resource locations in InfoPersistent. Extract
    # just the fixed table offsets. Never package or run a cache walker.
    locations = {i: (255, i) for i in range(16)}
    if words > 16:
        start = offset + 40 + words*4 + 32
        if start > len(meta):
            raise ValueError("Truncated shader table")
        length, = struct.unpack_from("<Q", meta, start-16)
        end = start + length
        if end > len(meta) or length > 65536 or length % 4 or meta[start:start+4] != b"SRTB":
            raise ValueError("Missing shader table mapping")
        table = None
        at = start + 4
        while at + 4 <= end:
            op, = struct.unpack_from("<I", meta, at)
            at += 4
            if op == 0:
                if at != end or table is not None:
                    raise ValueError("Unbalanced shader table")
                break
            if op == 1 and table is None and at + 4 <= end:
                table, = struct.unpack_from("<I", meta, at)
                at += 4
            elif op == 3 and table is not None:
                table = None
            elif op == 4 and table is not None and at + 8 <= end:
                src, dst = struct.unpack_from("<II", meta, at)
                at += 8
                if table > 14 or dst >= words or src > 65535:
                    return None
                if dst in locations:
                    raise ValueError("Ambiguous shader descriptor location")
                locations[dst] = (table, src)
            else:
                return None
        else:
            raise ValueError("Unterminated shader table")
    descriptors = bytearray()
    for tag, index, stride, size_at, width in ((0, 6480, 44, 4736, 4), (1, 4696, 64, 632, 8),
                                              (2, 608, 36, 48, 4)):
        count, = struct.unpack_from("<Q", meta, offset-size_at)
        if count > 12:
            return None
        for i in range(count):
            pos = offset-index+i*stride
            if tag == 0 and meta[pos+16] != 0:
                continue  # Only guest buffers have descriptor locations.
            if tag == 0 and meta[pos+17]:
                return None  # Never map writable guest buffers to read-only snapshots.
            slots = struct.unpack_from("<" + str(width) + "H", meta, pos)
            if slots[0] not in locations or meta[pos+2*width] != (1<<width)-1:
                return None
            table, source = locations[slots[0]]
            if any(locations.get(dw) != (table, source+j) for j, dw in enumerate(slots)):
                return None
            descriptors.extend(struct.pack("<BBH", tag, table, source))
    attr = b""
    classes = b""
    fetch, = struct.unpack_from("<Q", meta, 460)
    if fetch == 40:
        count, = struct.unpack_from("<Q", meta, 474)
        if count > 12:
            raise ValueError("Unsupported fetch count")
        attr = meta[482:482+count*9]
        classes_at = 482 + count*9
        if struct.unpack_from("<Q", meta, classes_at)[0] != count:
            return None
        classes = bytes(meta[classes_at+12+i*12] for i in range(count))
    elif fetch:
        raise ValueError("Unknown fetch layout")
    return (struct.pack("<4sQBBBB", b"G3L2", shader, words, len(descriptors)//4, base, len(attr)//9)
            + descriptors + attr + classes)


def sidecar(path, shader, stage):
    """Read an offline PS4 Native layout paired with its exact SPIR-V."""
    raw = path.with_suffix(".g3l").read_bytes()
    digest, record = raw[:32], raw[32:]
    if len(record) < 16 or digest != hashlib.sha256(path.read_bytes()).digest():
        raise ValueError(f"Stale shader layout for {path.name}")
    magic, program, words, resources, base, attrs = struct.unpack_from("<4sQBBBB", record)
    if (program != shader or words < 16 or len(record) != 16+4*resources+10*attrs
            or attrs > 12 or base > 12 or (stage, magic) not in
            (("vert", b"G3L2"), ("frag", b"G3P2")) or (stage == "frag" and (attrs or base))):
        raise ValueError(f"Invalid shader layout for {path.name}")
    counts = [0, 0, 0]
    for kind, slot, offset in struct.iter_unpack("<BBH", record[16:16+4*resources]):
        if (kind >= 3 or (slot > 14 and slot != 255) or
                (slot == 255 and offset+(8 if kind == 1 else 4) > 16)):
            raise ValueError(f"Invalid descriptor in {path.name}")
        counts[kind] += 1
    if max(counts) > 12:
        raise ValueError(f"Too many descriptors in {path.name}")
    return record


def fetch_sidecar(path, record, stage):
    """A static fetch must belong to this SPIR-V and this exact layout."""
    fetch = path.with_suffix(".g3v")
    if not fetch.exists():
        return None
    from shader_layout import describe
    data = fetch.read_bytes()
    if (stage != "vert" or not record or data[:32] != hashlib.sha256(path.read_bytes()).digest()
            or data[32:64] != hashlib.sha256(record).digest()):
        raise ValueError(f"Stale vertex fetch for {path.name}")
    table = data[64:]
    count = describe("g3_" + path.stem[2:], "vertex", record, table)["attributes"]
    if not count or any(table[5+9*i+4] != record[i-count] for i in range(count)):
        raise ValueError(f"Wrong vertex fetch class for {path.name}")
    return table


def metadata_path(path, shader, permutation):
    key = shader ^ ((permutation + 0x9e3779b9 + (shader << 12) + (shader >> 4)) & 0xffffffffffffffff)
    return path.with_name(f"0x{key:016x}.meta")


def _cache_evidence(path):
    """Return stable ABI fields and whether this is a complete, checked layout."""
    ident = int(path.stem[2:18], 16)
    meta = metadata_path(path, ident, int(path.stem[19:]))
    data = path.read_bytes()
    result = dict(sha256=hashlib.sha256(data).hexdigest())
    complete = False
    try:
        record = table = None
        stage = None
        if path.with_suffix(".g3l").is_file():
            stage = entry_point(data)[0]
            record = sidecar(path, ident, stage)
            table = fetch_sidecar(path, record, stage)
        elif path.with_suffix(".g3v").exists():
            raise ValueError("Orphan static vertex fetch")
        elif meta.is_file():
            stage = entry_point(data)[0]
            blob = meta.read_bytes()
            record = layout(blob, ident)
            if record and stage == "vert":
                table = vertex_fetch(blob, ident, record)
        if record:
            result["layout"] = hashlib.sha256(record).hexdigest()
        if table:
            result["fetch"] = hashlib.sha256(table).hexdigest()
        if record and stage in ("vert", "frag") and (stage != "vert" or not record[15] or table):
            from shader_layout import describe
            describe("g3_" + path.stem[2:], {"vert": "vertex", "frag": "fragment"}[stage], record, table)
            complete = True
    except (ValueError, struct.error, IndexError):
        result["unsupported"] = True
    return result, complete


def cache_identity(path):
    """Compare stable ABI fields only. Raw .meta can include per-run addresses."""
    return _cache_evidence(path)[0]


def programs(cache, duplicates=None):
    """Use one capture per permutation, including its matching metadata."""
    selected = {}
    shadowed = []
    for folder in os.fspath(cache).split(os.pathsep):
        if folder:
            for path in Path(folder).glob("0x????????????????_[0-9]*.spv"):
                first = selected.setdefault(path.name, path)
                if first != path and duplicates is not None:
                    shadowed.append((first, path))
    if duplicates is not None:
        # Permutation numbers are assigned by each capture, and may be swapped
        # between runs. Never drop a distinct specialization: only identify a
        # shadowed entry as already present when its exact SPIR-V, complete
        # layout and vertex fetch (when required) match another selected entry
        # for the same guest program. Keep all original provenance for audit.
        evidence = {}

        def inspect(path):
            if path not in evidence:
                evidence[path] = _cache_evidence(path)
            return evidence[path]

        identities = {}
        for path in selected.values():
            identity, complete = inspect(path)
            if complete:
                key = (path.name[:18], tuple(sorted(identity.items())))
                identities.setdefault(key, path.name)
        for first, path in shadowed:
            chosen, _ = inspect(first)
            alternate, complete = inspect(path)
            pair = dict(name=path.name, selected=chosen, shadowed=alternate)
            if complete and alternate != chosen:
                key = (path.name[:18], tuple(sorted(alternate.items())))
                equivalent = identities.get(key)
                if equivalent is not None and equivalent != path.name:
                    pair["equivalent_selected"] = equivalent
            duplicates.append(pair)
    return [selected[name] for name in sorted(selected)]


def adapt_viewport(source, name):
    # GNM can change clip space and either viewport sign between draws
    # without changing the vertex program.
    begin = (name + "(").encode()
    if source.count(begin) != 1 or b"return out;" not in source or b"out.gl_Position" not in source:
        raise ValueError(f"Unrecognized SPIRV-Cross output for {name}")
    start = source.index(begin) + len(begin)
    delimiter = b"" if source[start:].lstrip().startswith(b")") else b", "
    source = source[:start] + b"constant float4& g3_view [[buffer(28)]]" + delimiter + source[start:]
    return source.replace(b"return out;", b"out.gl_Position.xy *= g3_view.xy; "
                          b"out.gl_Position.z = dot(out.gl_Position.zw, g3_view.zw); return out;")


def compile_extra(work, sdk, jobs, cache=None, known=None):
    out = work / sdk / "metal"
    out.mkdir(parents=True, exist_ok=True)
    cross = shutil.which("spirv-cross") if cache else None
    if cache and not cross:
        raise RuntimeError("Install spirv-cross for offline shader imports")
    metal, linker, flags, build_recipe = shader_toolchain(sdk, "supplement", cross)
    known = known or {}
    variants = {}
    layouts = {}
    fetches, imported, specialized = {}, {}, {}
    extra = []
    positions = []
    generated = {}
    duplicates = []
    if cache:
        for path in programs(cache, duplicates):
            shader = int(path.name[2:18], 16)
            name = "g3_" + path.stem[2:]
            permutation = int(path.stem[19:])
            meta = metadata_path(path, shader, permutation)
            source = path.read_bytes()
            stage = entry_point(source)[0]
            generated[name] = dict(stage=stage, source=path.name, sha256=hashlib.sha256(source).hexdigest())
            if path.with_suffix(".g3l").is_file():
                layouts[name] = sidecar(path, shader, stage)
                table = fetch_sidecar(path, layouts[name], stage)
                if table:
                    fetches[name] = table
            elif path.with_suffix(".g3v").exists():
                raise ValueError(f"Orphan static vertex fetch for {name}")
            elif meta.exists():
                metadata = meta.read_bytes()
                record = layout(metadata, shader)
                if record:
                    layouts[name] = record
                    if stage == "vert":
                        table = vertex_fetch(metadata, shader, record)
                        if record[15] and not table:
                            raise ValueError(f"Unsupported vertex specialization for {name}")
                        if table:
                            fetches[name] = table
            if stage == "vert" and name in layouts and layouts[name][15]:
                # Offline vertex reuses in compile_missing.py copy the exact
                # binary and recipe. Only the guest program id may differ.
                identity = (hashlib.sha256(path.read_bytes()).digest(), layouts[name][12:])
                if name in fetches:
                    if specialized.setdefault(identity, fetches[name]) != fetches[name]:
                        raise ValueError(f"Ambiguous vertex specialization for {name}")
                else:
                    imported[name] = identity
            if stage == "vert":
                positions.append(path)
            selected = known.get(generated[name]["sha256"])
            if selected and selected.rsplit("_", 1)[0] == name.rsplit("_", 1)[0]:
                if name != selected:
                    variants[name] = selected
            else:
                extra.append(path)
        for name, identity in imported.items():
            if identity not in specialized:
                raise ValueError(f"Missing original fetch metadata for imported {name}")
            fetches[name] = specialized[identity]
        if not layouts:
            raise ValueError("Expected a local SPIR-V cache with matching layout metadata")

    def compile_one(path, adapt=False):
        name = "g3_" + path.stem[2:] if path.suffix == ".spv" else path.stem
        if adapt:
            name = "clip_" + name
        source = path.read_bytes()
        is_spv = path.suffix == ".spv"
        original_name = name[5:] if adapt else name
        args = []
        if is_spv:
            stage, orig = entry_point(source)
            args = cross_args(orig, name, stage)
        operands = {"spv" if is_spv else "msl":source}
        if original_name in layouts:
            operands["layout"] = layouts[original_name]
        if original_name in fetches:
            operands["fetch"] = fetches[original_name]
        key = entry_key(build_recipe, name, operands,
                        {"cross":args,"viewport":adapt,"final_msl":is_spv})
        stamp, air, ms = (out / (name + ext) for ext in (".key", ".air", ".metal"))
        if receipt_matches(stamp, key, (ms, air)):
            return (name, key, air)
        if is_spv:
            source = final_msl(subprocess.run([cross, *args], input=source,
                                                stdout=subprocess.PIPE, check=True).stdout)
            if adapt:
                source = adapt_viewport(source, name)
            source = shader_tuning.tune(source, name, build_recipe.get("tuning", ()))
        ms.write_bytes(source)
        subprocess.run([metal, *flags, ms, "-o", air], cwd=out, check=True)
        publish_receipt(stamp, key, (ms, air))
        return (name, key, air)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        objects = list(pool.map(compile_one, [HERE / "Video.metal", *extra]))
        objects += list(pool.map(lambda p: compile_one(p, True), positions))
    lib = out / "mobile.metallib"
    data = out / "native.plist"
    metadata = {"layouts":layouts,"variants":variants,"fetches":fetches}
    # Actual compiler input, separate from the independently derived WAD
    # requirements. The renderer still reads layouts, variants and fetches.
    for name, row in generated.items():
        for field, records in (("layout", layouts), ("fetch", fetches)):
            if name in records:
                row[field] = hashlib.sha256(records[name]).hexdigest()
    metadata["compiled"] = dict(version=1, programs=generated, duplicates=duplicates)
    closure = linked_key(build_recipe, objects, plistlib.dumps(metadata, fmt=plistlib.FMT_BINARY))
    stamp = out / "native.key"
    if not receipt_matches(stamp, closure, (lib, data)):
        subprocess.run([linker, *(p for _,_,p in objects), "-o", lib], cwd=out, check=True)
        data.write_bytes(plistlib.dumps({"library":lib.read_bytes(), **metadata}, fmt=plistlib.FMT_BINARY))
        publish_receipt(stamp, closure, (lib, data))
    print(f"Native Metal 4 supplement: {len(extra)} programs, {len(positions)} viewport variants, {len(variants)} selected variants, {len(layouts)} binding layouts", flush=True)
    return data
