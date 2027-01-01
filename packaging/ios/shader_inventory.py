#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Inventory original game resources without opening any compilation input."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.extend([str(ROOT / "packaging/macos/native"), str(ROOT / "scripts")])
import material_catalog as mc
import shader_catalog as sc
from prepare import parse_self, sfo
from shader_techniques import techniques

SCHEMA = "g3-resource-inventory-v3"
TITLES = ("CUSA01740", "CUSA01623")
STAGES = {0: "fragment", 1: "vertex", 4: "compute"}
BLOCK = 8 << 20
# Without the final 28 bytes we cannot tell a malformed footer from a split one.
OVERLAP = 65536 + 27
PACKAGE = re.compile("[0-9A-Fa-f]{8}_[0-9A-Fa-f]{8}")
# images.game_files excludes these platform files from app0. Keep their
# hashes and raw footer scan, but distinguish them from executable inputs.
# Do not extend this to arbitrary unknown files below sce_sys.
SYSTEM_ONLY = {"sce_sys/" + name for name in (
    "about/right.sprx", "digests", "entry_keys", "entry_names", "general_digests",
    "image_key", "keystone", "license.dat", "license.info", "metas", "npbind.dat",
    "nptitle.dat", "playgo-chunk.dat", "playgo-chunk.sha", "pronunciation.sig",
    "psreserved.dat", "pubtoolinfo.dat", "trophy/trophy00.trp",
)} | {"sce_discmap.plt"}
MODULES = {"sce_module/libc.prx", "sce_module/libSceFios2.prx"}


def canonical(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def folders(root):
    def read(path):
        if path.is_symlink() or not path.is_file():
            raise ValueError("symlink or non-regular resource")
        with path.open("rb") as stream:
            while chunk := stream.read(BLOCK):
                yield chunk

    def abort(error):
        raise error

    root = root.resolve(strict=True)
    for base, dirs, files in os.walk(root, onerror=abort):
        dirs.sort()
        for item in list(dirs):
            if (Path(base) / item).is_symlink():
                dirs.remove(item)
                files.append(item)
        for item in sorted(files):
            path = Path(base) / item
            yield path.relative_to(root).as_posix(), path.lstat().st_size, lambda p=path: read(p)


def image_entries(image, touchnx):
    sys.path.insert(0, str(touchnx.resolve()))
    from tools.resource_files import dm_entries
    entries = dm_entries(image)
    if "g3/lzfse.index" in entries:
        raise ValueError("Scan the original uncompressed dump or full romfs.img, not LZFSE blocks")
    for name, span in sorted(entries.items()):
        yield name.removeprefix("romfs/"), span.size, span.chunks


def debug_companion(data, start, size):
    # The debug vector stores an FX filename followed by fixed 24-byte
    # records. The count determines its size, including the larger R_FX
    # companions. Keep the raw scan and never discard a program-bearing row.
    if size < 72 or start + size > len(data):
        return False
    tag, extent, count = struct.unpack_from("<III", data, start)
    path, zero, padding = data[start+12:start+72].partition(b"\0")
    return (tag == 0x30008 and extent + 12 == size == 72 + count*24 and
            path.lower().endswith(b".fx") and path.isascii() and bool(zero) and
            not any(padding) and data.find(sc.MAGIC, start, start+size) < 0)


def package_index(data, info):
    """WAD boundaries and per-stage ABI are independent of a raw OrbShdr hit."""
    packages = {}
    records = Counter()
    try:
        for start, size, tag, name in mc.records(data):
            records[str(tag)] += 1
            if name.lower().endswith((".wad", ".zip", ".pkg", ".gz")):
                info.setdefault("nested", []).append([name, start, size])
            if struct.unpack_from("<I", data, start-64)[0] == 0x770001:
                # OlympusPort excludes debug companion records from its
                # technique walk. Still scan every byte for extra programs.
                if name.startswith("dbg_") and debug_companion(data, start, size):
                    info["debug_companions"] = info.get("debug_companions", 0)+1
                    continue
                try:
                    found = False
                    for entry, stages in techniques(data, start, size):
                        for code, abi, usage, ident in stages.values():
                            packages[code] = name, abi, usage, ident
                        if stages:
                            found = True
                            info.setdefault("techniques", []).append(dict(package=name, **entry))
                    if not found:
                        raise ValueError("no linked stages")
                except ValueError as exc:
                    info.setdefault("unknown_packages", []).append([name, start, size, str(exc)])
                continue
            if not PACKAGE.fullmatch(name):
                continue
            stages = mc.package_stages(data, start, size, int(name[:8], 16))
            if not stages:
                info.setdefault("unknown_packages", []).append([name, start, size])
                continue
            for ident, code, offset, length, abi in stages:
                # GNM stage header layout, also used by OlympusPort ReadShader.
                # Usage records are (kind, API slot, register, flags). They
                # don't by themselves establish the dimension of an image.
                base = offset - 16
                fixed = 60 if code == stages[1][1] else 40
                count = data[base+3]
                usage = None
                if (base+fixed+count*4 <= code and data[base+12:base+16] == b"\xff"*4):
                    usage = [list(row) for row in struct.iter_unpack("4B", data[base+fixed:base+fixed+count*4])]
                packages[code] = (name, abi, usage, ident)
    except (ValueError, struct.error) as exc:
        info["gaps"].append("invalid-wad")
        info["error"] = str(exc)
    if not records:
        info["gaps"].append("empty-wad")
    if info.get("unknown_packages"):
        info["gaps"].append("unknown-package")
    if info.get("nested"):
        info["gaps"].append("nested-unverified")
    info["record_tags"] = dict(records)
    return packages


def raw(data, start, previous_end, packages, info, result):
    # Re-process only the overlap where a complete footer could not have been
    # read yet. Defer incomplete signatures at the end until the next read.
    hits = set()
    for ident, offset, length, stage, code in sc.programs(data):
        footer = offset + 8*(struct.unpack_from("<I", data, offset+4)[0]+1)
        if start + footer + 28 <= previous_end:
            continue
        hits.add(footer)
        key = f"{ident:016x}"
        name, abi, usage, owner = packages.pop(start+offset, (None, None, None, None))
        site = dict(file=info["path"], offset=start+offset, package=name, scope=info["scope"])
        if owner != ident or usage is None:
            info.setdefault("unresolved_headers", []).append(start+offset)
        record = dict(stage=STAGES.get(stage, f"unsupported-{stage}"), length=length,
                      code_sha256=code, abi_sha256=abi, usage=usage,
                      inputs_sha256=hashlib.sha256(data[offset+length:footer]).hexdigest())
        first = result["programs"].setdefault(key, {**record, "sites": []})
        if any(first[k] != value for k, value in record.items()):
            result["conflicts"].append(dict(id=key, site=site, **record))
        else:
            first["sites"].append(site)
        info["found"] += 1
    cursor = max(0, previous_end-start-27)
    while (at := data.find(sc.MAGIC, cursor)) >= 0:
        if at+28 > len(data):
            break
        if at not in hits:
            info["unparsed"].append(start+at)
        cursor = at + 1


def link_embedded(raw_file, info, result):
    """Resolve a complete independent set before committing any ABI records."""
    import embedded_shaders
    from shader_requirements import semantics
    basis = dict(result, eboot_sha256=info["sha256"], semantics=semantics(raw_file))
    linked = embedded_shaders.summary(embedded_shaders.recover(raw_file, basis))
    rows = {}
    for group in linked["groups"]:
        for row in group["rows"]:
            for stage in row:
                key = stage["id"]
                if rows.setdefault(key, stage) != stage:
                    raise ValueError("Conflicting embedded shader headers")
    sites = {site["offset"] for key in rows for site in result["programs"][key]["sites"]
             if site["file"] == "eboot.bin"}
    if not rows or len(rows) != info["found"] or sites != set(info.get("unresolved_headers", [])):
        raise ValueError("Incomplete embedded shader header assignment")
    for key, stage in rows.items():
        program = result["programs"][key]
        program.update(abi_sha256=stage["abi_sha256"], usage=stage["usage"],
                       embedded_header=stage["header_rva"])
        if "threads" in stage:
            program["threads"] = stage["threads"]
    info["embedded"] = linked
    del info["unresolved_headers"]


def scan(name, size, chunks, info, result):
    path = PurePosixPath(name)
    suffix = path.suffix.lower()
    wad = suffix == ".wad"
    if wad:
        info["format"] = "wad-records"
    elif name == "eboot.bin":
        info["format"] = "self-embedded-orbshdr"
    elif name == "sce_sys/param.sfo":
        info["format"] = "sfo"
    elif name in SYSTEM_ONLY:
        info.update(format="platform-only-raw-scan", scope="system")
    elif name in MODULES:
        info["format"] = "self-module"
    elif name == "EXEC/DEV/LOCALWADS.DCS":
        info["format"] = "wad-level-list"
    elif name == "EXEC/WAD/PS4_LE/DEPENDENCYGRAPH.IFF":
        info["format"] = "wad-dependency-graph"
    elif suffix in {".txt", ".csv", ".log", ".png", ".dds", ".xml", ".json", ".xvag", ".bsf", ".gnf", ".at9"}:
        info["format"] = "raw-search"
    elif path.name == ".DS_Store":
        info["format"] = "host-metadata"
    else:
        info["format"] = "opaque"
        info["gaps"].append("unknown-format")
    digest = hashlib.sha256()
    seen = 0
    tail = b""
    packages = {}
    bounded = info["format"] in {"sfo", "self-module", "self-embedded-orbshdr",
                                 "wad-level-list", "wad-dependency-graph"}
    if wad or bounded:
        if size > (512 << 20 if wad else 32 << 20):
            info["gaps"].append("unsupported-size")
        else:
            chunks = [b"".join(chunks)]
    for block in chunks:
        digest.update(block)
        data = tail + block if tail else block
        if wad and len(data) == size:
            packages = package_index(data, info)
        elif info["format"] == "sfo" and len(data) == size:
            fields = sfo(data)
            result["title"] = fields.get("TITLE_ID")
            result["version"] = fields.get("APP_VER")
        elif info["format"] == "self-module" and len(data) == size:
            elf, _, _, _, _ = parse_self(data)
            if elf.count(sc.MAGIC) != data.count(sc.MAGIC):
                info["gaps"].append("module-footer-mismatch")
        elif info["format"] == "wad-level-list" and len(data) == size:
            lines = [s.strip() for s in data.splitlines() if s.strip()]
            if (not data.isascii() or b"\0" in data or not lines or
                    not all(line.startswith((b"LEVEL(", b"//")) for line in lines)):
                info["gaps"].append("unknown-format")
        elif info["format"] == "wad-dependency-graph" and len(data) == size:
            if size < 64 or struct.unpack_from("<II56s", data) != (
                    0x10017, size-64, b"WadGraph".ljust(56, b"\0")):
                info["gaps"].append("unknown-format")
        raw(data, seen-len(tail), seen, packages, info, result)
        seen += len(block)
        tail = data[-OVERLAP:]
    if seen != size:
        raise ValueError("size changed during scan")
    cursor = max(0, len(tail)-27)
    while (at := tail.find(sc.MAGIC, cursor)) >= 0:
        info["unparsed"].append(seen-len(tail)+at)
        cursor = at+1
    if packages:
        info["unmatched_stages"] = sorted(packages)
        info["gaps"].append("unmatched-stages")
    if info["unparsed"]:
        info["gaps"].append("unknown-footer")
    info["sha256"] = digest.hexdigest()
    if name == "eboot.bin" and size and not info["gaps"]:
        try:
            link_embedded(data, info, result)
        except (ValueError, struct.error) as exc:
            info["embedded_error"] = str(exc)
            info["gaps"].append("unlinked-executable")
    if info.get("unresolved_headers"):
        info["gaps"].append("unresolved-header")


def inventory(entries):
    result = dict(schema=SCHEMA, title=None, version=None, files=[], programs={}, conflicts=[])
    for name, size, stream in entries:
        path = PurePosixPath(name)
        scope = "optional" if "DLC" in name.upper().split("/") or path.name.startswith("BONUS") else "base"
        info = dict(path=name, size=size, scope=scope, found=0, gaps=[], unparsed=[])
        result["files"].append(info)
        try:
            scan(name, size, stream(), info, result)
        except (OSError, ValueError, struct.error) as exc:
            info["gaps"].append("unreadable")
            info["error"] = str(exc)
    return result


def summarize(data):
    files, programs = data["files"], data["programs"]
    return dict(files=len(files), bytes=sum(f["size"] for f in files),
                scopes=dict(Counter(f["scope"] for f in files)),
                gaps=dict(Counter(g for f in files for g in f["gaps"])),
                occurrences=sum(f["found"] for f in files), programs=len(programs),
                unique_code=len({(p["stage"], p["code_sha256"]) for p in programs.values()}),
                stages=dict(Counter(p["stage"] for p in programs.values())),
                duplicates=sum(len(p["sites"])-1 for p in programs.values()),
                conflicts=len(data["conflicts"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--game", type=Path)
    sources.add_argument("--rom", type=Path)
    parser.add_argument("--touchnx", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.rom and not args.touchnx:
        parser.error("--rom requires --touchnx")
    data = inventory(folders(args.game) if args.game else image_entries(args.rom, args.touchnx))
    data["source"] = "dump" if args.game else "romfs"
    summary = summarize(data)
    if data["title"] not in TITLES or not data["version"] or not data["programs"]:
        raise ValueError(f"Invalid, unsupported or empty input: {summary}")
    data["sha256"] = canonical(data)
    with args.output.open("w") as out:
        json.dump(data, out, sort_keys=True, separators=(",", ":"))
    print(json.dumps(dict(summary, sha256=data["sha256"]), indent=2))


if __name__ == "__main__":
    main()
