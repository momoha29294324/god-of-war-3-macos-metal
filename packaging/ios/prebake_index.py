# SPDX-License-Identifier: GPL-2.0-or-later
"""Sorted, seekable Metal/GCN pairs. No guest addresses or CPU executables."""
import hashlib
import os
from pathlib import Path
import struct
import tempfile
import zlib

from concurrent.futures import ThreadPoolExecutor
from metal_exports import _records, inspect_library
import aux_layout

MEMBER = "graphics/prebake.bin"
MAGIC = b"G3PREB01"
HEADER = struct.Struct("<8s32sII")
ROUTE = struct.Struct("<QII")
OBJECT = struct.Struct("<QQQIIII32s32s32s")
MAX_RECORDS = 1 << 20
MAX_PAYLOAD = 16 << 20
# Single-sample variants keep the guest MSAA resource specialization and
# export an ordinary Metal fragment function with a single-sample view.
SINGLE_FRAGMENT = 3
STAGES = ("fragment", "vertex", "compute", "fragment")


def tables(span):
    """Bounded index-only read for paired PSO selection. Never loads library payloads."""
    from graphics_integrity import INDEX_LIMIT
    with span.path.open("rb") as stream:
        stream.seek(span.offset)
        magic, _, nr, no = HEADER.unpack(stream.read(HEADER.size))
        size = nr * ROUTE.size + no * OBJECT.size
        if (magic != MAGIC or not 0 < no <= nr <= MAX_RECORDS or
                HEADER.size + size > min(INDEX_LIMIT, span.size)):
            raise ValueError("Invalid paired PSO index size")
        raw = stream.read(size)
    if len(raw) != size:
        raise ValueError("Truncated paired PSO index")
    return ROUTE.iter_unpack(memoryview(raw)[:nr * ROUTE.size]), list(OBJECT.iter_unpack(raw[nr * ROUTE.size:]))


def library_stages(objects):
    result = {}
    for obj in objects:
        stage, digest = obj[6], obj[-1].hex()
        if stage >= len(STAGES) or result.setdefault(digest, STAGES[stage]) != STAGES[stage]:
            raise ValueError("Invalid or conflicting prebaked Metal stage")
    return result


def pso_exports(entries):
    return library_stages(tables(entries[MEMBER])[1]) if MEMBER in entries else {}


def sha(data):
    return hashlib.sha256(data).digest()


def store_blob(raw):
    # Each GCN serialization is independently seekable. Metal libraries stay
    # directly readable by the device. Shared libraries occupy a single span.
    packed = struct.pack("<4sI", b"G3Z1", len(raw)) + zlib.compress(raw, 1)
    return packed if len(packed) < len(raw) else raw


def unpack_blob(data):
    if len(data) >= 8 and data[:4] == b"G3Z1":
        size, = struct.unpack_from("<I", data, 4)
        if not 0 < size <= MAX_PAYLOAD:
            raise ValueError("Invalid GCN expanded size")
        stream = zlib.decompressobj()
        try:
            data = stream.decompress(data[8:], size+1)
        except zlib.error as exc:
            raise ValueError("Invalid compressed GCN data") from exc
        if not stream.eof or stream.unused_data or len(data) != size:
            raise ValueError("Wrong compressed GCN extent")
    if not data.startswith(b"GCNS"):
        raise ValueError("Invalid GCN serialization")
    return data


def write(path, requirements, objects):
    """Each mapping keeps its logical ID even when code and ABI are shared."""
    objects = sorted(objects, key=lambda x: (x["id"], x["key"]))
    routes = sorted((int(k, 16), i) for i, item in enumerate(objects) for k in item["ids"])
    if not 0 < len(objects) <= len(routes) <= MAX_RECORDS or len(set(routes)) != len(routes):
        raise ValueError("Invalid prebake index cardinality")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / path.name
        with stage.open("wb") as f:
            f.write(HEADER.pack(MAGIC, bytes.fromhex(requirements), len(routes), len(objects)))
            for k, index in routes:
                f.write(ROUTE.pack(k, index, 0))
            table = f.tell()
            f.seek(len(objects) * OBJECT.size, 1)
            entries, libraries = [], {}
            for item in objects:
                blob = item["blob"]
                if not isinstance(blob, bytes):
                    blob = blob.read_bytes()
                lib = item["library"].read_bytes()
                if (sha(blob) != item["blob_sha"] or sha(lib) != item["lib_sha"] or
                        item["id"] not in item["ids"] or max(len(blob), len(lib)) > MAX_PAYLOAD):
                    raise ValueError("Changed or invalid prebake input " + item["id"])
                blob = store_blob(blob)
                offset = f.tell()
                f.write(blob)
                if item["lib_sha"] not in libraries:
                    libraries[item["lib_sha"]] = f.tell()
                    f.write(lib)
                kind = STAGES.index(item["stage"])
                if item.get("single_sample"):
                    if kind != 0:
                        raise ValueError("Single-sample adaptation requires a fragment shader")
                    kind = SINGLE_FRAGMENT
                entries.append(OBJECT.pack(int(item["id"], 16), offset, libraries[item["lib_sha"]],
                    len(blob), len(lib), item["length"], kind,
                    bytes.fromhex(item["code_sha256"]), sha(blob), item["lib_sha"]))
            f.seek(table)
            f.writelines(entries)
        inspect(stage)
        stage.replace(path)


def inspect(path, start=0, size=None, *, reflect=False, air_cache=None):
    """Inspect the delivered ranges including every distinct iPhoneOS AIR export."""
    size = Path(path).stat().st_size-start if size is None else size
    with Path(path).open("rb") as f:
        def read(offset, n):
            if offset < 0 or n < 0 or offset+n > size:
                raise ValueError("Prebake record outside image")
            f.seek(start+offset)
            data = f.read(n)
            if len(data) != n:
                raise ValueError("Truncated prebake record")
            return data

        magic, req, count, n = HEADER.unpack(read(0, HEADER.size))
        if magic != MAGIC or not 0 < n <= count <= MAX_RECORDS:
            raise ValueError("Invalid prebake header")
        ids = [[] for _ in range(n)]
        last = (0, 0)
        for ident, index, reserved in ROUTE.iter_unpack(read(HEADER.size, count*ROUTE.size)):
            if reserved or index >= n or not ident or (ident, index) <= last:
                raise ValueError("Invalid or duplicate prebake route")
            last = ident, index
            ids[index].append(f"{ident:016x}")
        off = HEADER.size + count*ROUTE.size
        table = read(off, n*OBJECT.size)
        cursor = off + len(table)
        objects, libraries = [], {}
        for i, row in enumerate(OBJECT.iter_unpack(table)):
            owner, pos, loc, length, libsize, code, vert, codehash, blobhash, libhash = row
            if (pos != cursor or not 0 < length <= MAX_PAYLOAD or not 0 < libsize <= MAX_PAYLOAD or
                    vert >= len(STAGES) or code < 8 or code > 65536 or code % 4 or f"{owner:016x}" not in ids[i]):
                raise ValueError("Invalid prebake program record")
            stage = STAGES[vert]
            data = read(pos, length)
            if sha(data) != blobhash:
                raise ValueError("Invalid serialized GCN specialization")
            blobhash = sha(unpack_blob(data))
            cursor += length
            if loc not in libraries:
                lib = read(loc, libsize)
                if loc != cursor or sha(lib) != libhash or lib[12:16] != b"\x1a\0\0\0":
                    raise ValueError("Invalid prebake Metal library")
                records = _records(lib)
                if len(records) != 1 or records[0][:2] != ("g3_live", stage):
                    raise ValueError("Wrong precompiled Metal function or stage")
                libraries[loc] = (libsize, libhash, stage)
                cursor += libsize
            if libraries[loc] != (libsize, libhash, stage):
                raise ValueError("Conflicting prebake library reference")
            objects.append(dict(owner=f"{owner:016x}", ids=ids[i], stage=stage, length=code,
                                code_sha256=codehash.hex(), gcn=blobhash.hex(), library=libhash.hex()))
            if vert == SINGLE_FRAGMENT:
                objects[-1]["single_sample"] = True
        if cursor != size:
            raise ValueError("Unclaimed prebake data")
    result = dict(requirements_sha256=req.hex(), routes=count, libraries=len(libraries), objects=objects)
    if reflect:
        # The signing gate verifies the actual AIR resource layout, not just
        # function names. Load one bounded library per worker.
        def bindings(stream, offset):
            nbytes, expected, stage = libraries[offset]
            payload = os.pread(stream.fileno(), nbytes, start+offset)
            if sha(payload) != expected:
                raise ValueError("Prebake library changed during inspection")
            layout = inspect_library(payload)["g3_live"]
            if 0 in layout["buffers"] and layout.get("aux") != aux_layout.schema()[0]["GCN"]:
                raise ValueError(f"{stage}/g3_live {expected.hex()}: incompatible GCN AuxData")
            if (layout["stage"] != stage or any(i >= 16 for i in layout["textures"]) or
                    any(i >= 16 for i in layout["samplers"]) or
                    any(i > 12 and i not in (25, 28) for i in layout["buffers"])):
                raise ValueError("Unsupported prebake argument layout")
            return expected.hex(), layout

        def reflect_all():
            with Path(path).open("rb") as stream, ThreadPoolExecutor(max_workers=6) as pool:
                return dict(pool.map(lambda offset: bindings(stream, offset), libraries))

        # Each digest and its entry stage have just been checked against
        # actual MTLB bytes. Routes and GCN payloads are never cached.
        if air_cache is None:
            result["bindings"] = reflect_all()
        else:
            content = sha(b"".join(h for _, h, _ in libraries.values())).hex()
            result["bindings"] = air_cache.reflect("prebake", content, len(libraries), reflect_all)
    return result
