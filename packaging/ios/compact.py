#!/usr/bin/env python3
"""Stream the full DMROMFS1 volume into a separate, seekable mobile edition."""
import argparse
import ctypes
import json
from pathlib import Path, PurePosixPath
import struct
import sys
import time
import zlib

BLOCK = 512 * 1024
LZFSE = 0x801
TABLE = "g3/lzfse.index"
MAGIC = b"G3LZFS01"
HEADER = struct.Struct("<8sIIQQ")
FILE = struct.Struct("<QQII")
CHUNK = struct.Struct("<QII")
LITE = "iOS-精简版"
MAX_TABLE = 8 << 20


def optional(name):
    p = PurePosixPath(name)
    if not p.name.startswith("BONUS"):
        return False
    return ((str(p.parent) == "romfs/EXEC/CINEMATICS" and p.suffix in (".BSF", ".TXT")) or
            (str(p.parent) == "romfs/EXEC/SOUNDS/STREAMS_PS4/CINEMATICS" and p.suffix == ".XVAG"))


def compressible(name, size):
    return (name.endswith((".WAD", ".XVAG")) and size >= 128 * 1024 and
            name != "romfs/EXEC/WAD/PS4_LE/SHELL.WAD")


class Codec:
    def __init__(self):
        apple = ctypes.CDLL("/usr/lib/libcompression.dylib")
        self.encode = apple.compression_encode_buffer
        self.decode = apple.compression_decode_buffer
        ptr, size = ctypes.c_void_p, ctypes.c_size_t
        for method in (self.encode, self.decode):
            method.argtypes = [ptr, size, ptr, size, ptr, ctypes.c_int]
            method.restype = size
        for method in (apple.compression_encode_scratch_buffer_size, apple.compression_decode_scratch_buffer_size):
            method.argtypes = [ctypes.c_int]
            method.restype = size
        self.output = ctypes.create_string_buffer(BLOCK)
        self.test = ctypes.create_string_buffer(BLOCK + 1)
        self.scratch = ctypes.create_string_buffer(apple.compression_encode_scratch_buffer_size(LZFSE))
        self.check = ctypes.create_string_buffer(apple.compression_decode_scratch_buffer_size(LZFSE))

    def block(self, raw):
        n = self.encode(self.output, len(raw), raw, len(raw), self.scratch, LZFSE)
        if not n or n >= len(raw):
            return raw
        got = self.decode(self.test, len(raw) + 1, self.output, n, self.check, LZFSE)
        if got != len(raw) or self.test[:got] != raw:
            raise ValueError("LZFSE round trip failed")
        return self.output[:n]

    def unpack(self, data, length, crc):
        if len(data) == length:
            raw = data
        else:
            got = self.decode(self.test, length + 1, data, len(data), self.check, LZFSE)
            if got != length:
                raise ValueError("Incorrect decoded block length")
            raw = self.test[:got]
        if zlib.crc32(raw) != crc:
            raise ValueError("Incorrect block checksum")
        return raw


def checked_table(original, packed):
    """Cross-check every directory entry and extent against the full inventory."""
    keep = {k: v for k, v in original.items() if not optional(k)}
    if TABLE in original or set(packed) != set(keep) | {TABLE}:
        raise ValueError("Compact game inventory mismatch")
    side = packed[TABLE]
    if not HEADER.size <= side.size <= MAX_TABLE:
        raise ValueError("Invalid compact table size")
    raw = b"".join(side.chunks())
    names = sorted((k for k in keep if compressible(k, keep[k].size)), key=lambda k: packed[k].offset)
    magic, block, files, chunks, total = HEADER.unpack_from(raw)
    start = HEADER.size + FILE.size * files
    if (magic != MAGIC or block != BLOCK or not files or files != len(names) or
            start + CHUNK.size * chunks != len(raw) or total != sum(keep[k].size for k in names)):
        raise ValueError("Invalid compact table header")
    pos = 32
    for name, span in sorted(packed.items(), key=lambda pair: (pair[1].offset, pair[1].size)):
        if span.offset != pos:
            raise ValueError("Discontinuous image payload at " + name)
        pos += span.size
        if name != TABLE and not compressible(name, keep[name].size) and span.size != keep[name].size:
            raise ValueError("Uncompressed resource length changed: " + name)
    with side.path.open("rb") as f:
        if struct.unpack("<8sQ", f.read(16)) != (b"DMROMFS1", pos):
            raise ValueError("Compact image payload length mismatch")
    chunk = 0
    for i, name in enumerate(names):
        base, length, first, count = FILE.unpack_from(raw, HEADER.size + i * FILE.size)
        span = packed[name]
        if (base != span.offset or length != keep[name].size or first != chunk or
                count != (length + BLOCK - 1) // BLOCK or first + count > chunks):
            raise ValueError("Invalid compressed file record: " + name)
        pos = 0
        for part in range(count):
            off, size, _ = CHUNK.unpack_from(raw, start + chunk * CHUNK.size)
            if off != pos or not 0 < size <= min(BLOCK, length - part * BLOCK):
                raise ValueError("Invalid block range: " + name)
            pos += size
            chunk += 1
        if pos != span.size:
            raise ValueError("Incorrect encoded length: " + name)
    if chunk != chunks:
        raise ValueError("Unreferenced compact blocks")
    return raw


def check_samples(original, packed, table):
    """Compare up to 18 decoded blocks with their original bytes, including file tails."""
    _, _, files, _, _ = HEADER.unpack_from(table)
    start = HEADER.size + files * FILE.size
    records = {base: (length, first, count) for base, length, first, count in
               FILE.iter_unpack(table[HEADER.size:start])}
    codec = Codec()
    checked = 0
    for ext in (".WAD", ".XVAG"):
        names = sorted((k for k in original if k in packed and k.endswith(ext) and
                        compressible(k, original[k].size)), key=lambda k: (original[k].size, k))
        if not names:
            continue
        for name in sorted({names[0], names[len(names) // 2], names[-1]}):
            a, b = original[name], packed[name]
            length, first, count = records[b.offset]
            with a.path.open("rb") as src, b.path.open("rb") as dst:
                for part in sorted({0, count // 2, count - 1}):
                    off, size, crc = CHUNK.unpack_from(table, start + (first + part) * CHUNK.size)
                    n = min(BLOCK, length - part * BLOCK)
                    src.seek(a.offset + part * BLOCK)
                    dst.seek(b.offset + off)
                    data = dst.read(size)
                    if len(data) != size or codec.unpack(data, n, crc) != src.read(n):
                        raise ValueError(f"Different compact data in {name}, block {part}")
                    checked += 1
    return checked


def rows(names):
    tree = {}
    for path in names:
        parent = tree
        parts = path.split("/")
        for name in parts[:-1]:
            parent = parent.setdefault(name, {})
        parent[parts[-1]] = path
    items = [[b"", tree, True, 0, 0]]
    for row in items:
        if row[2]:
            children = sorted(row[1].items())
            row[3:] = [len(items), len(children)]
            items.extend([key.encode(), child, isinstance(child, dict), 0, 0] for key, child in children)
    return items


def pack(full, output, work, touchnx):
    sys.path.insert(0, str(touchnx))
    from tools import dmromfs, resource_files
    if full.resolve() == output.resolve():
        raise ValueError("Choose a separate output")
    source = dmromfs.file_identity(full)
    work.mkdir(exist_ok=True, parents=True)
    receipt = work / "compact.json"
    if output.exists() and receipt.exists():
        prev = json.loads(receipt.read_text())
        if prev["source"] == source and prev["image"] == dmromfs.file_identity(output):
            print("Reused", output)
            return
    original = resource_files.dm_entries(full)
    keep = {name: span for name, span in original.items() if not optional(name)}
    dropped = {name: span.size for name, span in original.items() if optional(name)}
    if any(not name.startswith("romfs/") or not resource_files.safe(name) for name in keep):
        raise ValueError("Expected the full game image")
    compressed = {k: v.size for k, v in keep.items() if compressible(k, v.size)}
    block_count = sum((n + BLOCK - 1) // BLOCK for n in compressed.values())
    length = HEADER.size + FILE.size * len(compressed) + CHUNK.size * block_count
    if not compressed or length > MAX_TABLE:
        raise ValueError("Expected a nonempty block table within the iOS size limit")
    header = HEADER.pack(MAGIC, BLOCK, len(compressed), block_count, sum(compressed.values()))
    records, blocks = bytearray(), bytearray()
    codec = Codec()
    start, last, total, table_pos = time.monotonic(), 0, 0, None
    print(f"Keep {len(keep)} files, omit {len(dropped)} bonus files, {block_count} blocks", flush=True)

    def copy(name, stream):
        nonlocal last, total, table_pos
        base = stream.tell()
        if name == TABLE:
            table_pos = base
            stream.write(bytes(length))
            return length
        span = keep[name]
        src.seek(span.offset)
        if name in compressed:
            records.extend(FILE.pack(base, span.size, len(blocks) // CHUNK.size, (span.size + BLOCK - 1) // BLOCK))
        for off in range(0, span.size, 16 << 20):
            size = min(16 << 20, span.size - off)
            data = src.read(size)
            if len(data) != size:
                raise ValueError("Truncated input " + name)
            if name not in compressed:
                stream.write(data)
            else:
                batch = bytearray()
                position = stream.tell() - base
                for i in range(0, size, BLOCK):
                    raw = data[i:i+BLOCK]
                    packed = codec.block(raw)
                    blocks.extend(CHUNK.pack(position + len(batch), len(packed), zlib.crc32(raw)))
                    batch.extend(packed)
                stream.write(batch)
            total += len(data)
            if total - last >= 500_000_000:
                print(f"{total/1e9:.2f} GB in, {stream.tell()/1e9:.2f} GB out, {time.monotonic()-start:.0f}s", flush=True)
                last = total
        return stream.tell() - base

    with full.open("rb", buffering=8 << 20) as src:
        part = Path(dmromfs.write(rows([*keep, TABLE]), str(work / "compact.img"), copy))
    index = header + records + blocks
    if len(index) != length or not table_pos or dmromfs.file_identity(full) != source:
        raise ValueError("Inconsistent image or source changed while packing")
    with part.open("r+b") as f:
        f.seek(table_pos)
        f.write(index)
    spans = resource_files.dm_entries(part)
    if checked_table(original, spans) != index:
        raise ValueError("Image inventory or side table mismatch")
    output.parent.mkdir(parents=True, exist_ok=True)
    part.replace(output)
    receipt.write_text(json.dumps(dict(source=source, image=dmromfs.file_identity(output),
                                       logical_bytes=total, blocks=block_count, omitted=dropped), indent=2))
    print("Verified", output, output.stat().st_size, "bytes")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", required=True, type=Path)
    cli.add_argument("--touchnx", required=True, type=Path)
    args = cli.parse_args()
    root = args.root.resolve()
    pack(root / "iOS/romfs.img", root / LITE / "romfs.img", root / "_ios-arm64-build/images", args.touchnx.resolve())
