#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Join independently built WAD and executable candidates without relinking Metal."""
import argparse
from collections import Counter
import hashlib
from pathlib import Path
import shutil
import tempfile

import prebake_index as index
import shader_requirements as requirements


def verified_inputs(old, new):
    """Permit additional evidence on the SAME dump, never a title-only relabel."""
    if any(old[k] != new[k] for k in ("title", "version", "source", "eboot_sha256", "semantics")):
        raise ValueError("Prebake executable, version or semantic tables changed")
    def resources(doc):
        return {f["path"]: (f["size"], f["sha256"], f.get("techniques")) for f in doc["files"]}
    if (old["source"] != "dump" or resources(old) != resources(new) or
            old["programs"].keys() != new["programs"].keys() or old["conflicts"] or new["conflicts"]):
        raise ValueError("Prebake input inventory changed or conflicts")
    for key, a in old["programs"].items():
        b = new["programs"][key]
        # Only the previously detached executable headers can gain an ABI.
        if a == b:
            continue
        if (a.get("abi_sha256") or a.get("usage") is not None or not b.get("embedded_header") or
                not a["sites"] or any(s["file"] != "eboot.bin" for s in a["sites"]) or
                any(a[k] != b[k] for k in ("sites", "stage", "length", "code_sha256", "inputs_sha256"))):
            raise ValueError("Prebake input or ABI changed for " + key)


def join(paths, output, required, previous=None):
    paths = list(map(Path, paths))
    output = Path(output)
    if not paths or output.is_symlink() or any(p.resolve() == output.resolve() for p in paths):
        raise ValueError("Use distinct input and output banks")
    stamps = {required["sha256"]}
    if previous is not None:
        verified_inputs(previous, required)
        stamps.add(previous["sha256"])
    routes, parts, used = [], [], Counter()
    n = 0
    for path in paths:
        report = index.inspect(path)
        if report["requirements_sha256"] not in stamps:
            raise ValueError("Prebake bank belongs to a different manifest")
        # Distinct specializations in one bank can optimize to identical
        # bytes. Preserve their multiplicity, reject adding a bank twice.
        first_object = n
        added = Counter()
        for j, obj in enumerate(report["objects"]):
            owner = required["programs"].get(obj["owner"])
            for key in obj["ids"]:
                program = required["programs"].get(key)
                if (not program or not owner or not program["abi_sha256"] or
                        any(program[k] != obj[k] for k in ("length", "code_sha256", "stage")) or
                        any(program[k] != owner[k] for k in ("inputs_sha256", "abi_sha256", "usage")) or
                        (program.get("embedded_header") and key != obj["owner"])):
                    raise ValueError("Unverified specialization for " + key)
                identity = (key, obj["gcn"], obj["library"])
                if identity in used:
                    raise ValueError("Repeated specialization for " + key)
                added[identity] += 1
                routes.append((int(key, 16), first_object+j))
        used.update(added)
        total = len(report["objects"])
        offset = index.HEADER.size + index.ROUTE.size*report["routes"]
        with path.open("rb") as bank:
            digest = hashlib.file_digest(bank, "sha256").digest()
        parts.append((path, offset, total, digest))
        n += total
        del report
    if not 0 < n <= len(routes) <= index.MAX_RECORDS:
        raise ValueError("Combined index exceeds route limit")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        dest = Path(tmp)/"combined.bin"
        with dest.open("w+b") as out:
            out.write(index.HEADER.pack(index.MAGIC, bytes.fromhex(required["sha256"]), len(routes), n))
            for key, j in sorted(routes):
                out.write(index.ROUTE.pack(key, j, 0))
            table = out.tell()
            cursor = table + n*index.OBJECT.size
            # Keep each bank's compressed GCN and shared libraries intact.
            # Only the two absolute offsets per object need relocation.
            for path, off, count, digest in parts:
                with path.open("rb") as bank:
                    bank.seek(off)
                    data = bank.read(count*index.OBJECT.size)
                    delta = cursor-bank.tell()
                    out.seek(table)
                    for owner, blob, lib, *fields in index.OBJECT.iter_unpack(data):
                        out.write(index.OBJECT.pack(owner, blob+delta, lib+delta, *fields))
                    table = out.tell()
                    out.seek(cursor)
                    shutil.copyfileobj(bank, out, 1 << 20)
                    cursor = out.tell()
                    bank.seek(0)
                    if hashlib.file_digest(bank, "sha256").digest() != digest:
                        raise ValueError("Prebake bank changed during assembly")
        check = index.inspect(dest)
        if (check["requirements_sha256"] != required["sha256"] or
                Counter((key, row["gcn"], row["library"]) for row in check["objects"]
                        for key in row["ids"]) != used):
            raise ValueError("Lost or changed a shader specialization during assembly")
        dest.replace(output)
    return dict(programs=len({r[0] for r in routes}), routes=len(routes), objects=n,
                libraries=check["libraries"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--previous-requirements", type=Path)
    parser.add_argument("--bank", type=Path, action="append", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    current = requirements.load(args.requirements, requirements.SCHEMA)
    previous = (requirements.load(args.previous_requirements, requirements.SCHEMA)
                if args.previous_requirements else None)
    print(join(args.bank, args.output, current, previous))


if __name__ == "__main__":
    main()
