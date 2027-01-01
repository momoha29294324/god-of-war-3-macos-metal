#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Derive the minimum indexed-draw contracts before invoking any shader compiler."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re

import shader_inventory as inventory
from paired_profiles import version_for_executable
from prepare import parse_self

SCHEMA = "g3-static-contracts-v1"
SHAPES = {2: "texture2d", 3: "texture3d", 4: "texturecube"}


def semantics(eboot):
    """OlympusPort contrato.cpp LoadEboot, validated on the supported regional binary.

    Only read declared texture dimensions. Do not import a foreign edition's
    render-pass overrides, sample count, default images or permutation filters.
    """
    version = version_for_executable(hashlib.sha256(eboot).hexdigest())
    elf, _, segments, _, _ = parse_self(eboot)
    rva, length = version.semantics_rva, 49*0x4e
    offsets = [p["offset"]+rva-p["vaddr"] for p in segments if p["type"] == 1 and
               p["vaddr"] <= rva and rva+length <= p["vaddr"]+p["filesz"]]
    if len(offsets) != 1:
        raise ValueError("Ambiguous or absent texture semantic table")
    table = {}
    for i in range(49):
        at = offsets[0]+i*0x4e
        row = elf[at:at+0x4e]
        name, zero, _ = row[9:].partition(b"\0")
        if not zero or not name or not name.isascii() or row[2] not in SHAPES:
            raise ValueError(f"Unrecognized static texture semantic at row {i}")
        table[str(i)] = dict(name=name.decode(), shape=SHAPES[row[2]])
    if len({row["name"] for row in table.values()}) != len(table):
        raise ValueError("Duplicate texture semantic")
    return table


def obligations(program, declarations, table):
    """Resource positions are guest (table register, word offset), not Metal slots.

    Keep every technique. A material permutation is not a Metal function
    suffix. The indexed renderer always first loads recipe 0 for both stages.
    """
    stage = program["stage"]
    unresolved = set()
    usage = program["usage"]
    if stage == "compute":
        unresolved.add("compute-descriptor-domain")
    elif stage not in ("vertex", "fragment"):
        unresolved.add("unsupported-stage")
    if not program["abi_sha256"] or usage is None or (not declarations and not program.get("embedded_header")):
        unresolved.add("unresolved-abi")
    usage = usage or []
    extended = [reg for kind, _, reg, _ in usage if kind == 0x1b]
    if any(kind not in (0, 1, 2, 0x12, 0x17, 0x1b) for kind, *_ in usage):
        unresolved.add("indirect-or-unsupported-resources")
    if any(kind == 0x12 for kind, *_ in usage):
        unresolved.add("vertex-fetch-domain")
    shapes = {}
    for kind, slot, reg, flags in usage:
        if kind != 0 or not flags & 1:
            continue
        if reg < 16 and reg+8 <= 16:
            address = (255, reg)
        elif reg >= 16 and len(extended) == 1 and extended[0] <= 14:
            address = (extended[0], reg-16)
        else:
            unresolved.add("unknown-descriptor-address")
            continue
        values = {semantic for row in declarations for i, semantic in row["textures"] if i == slot}
        if len(values) != 1 or str(next(iter(values))) not in table:
            unresolved.add("unknown-texture-semantic")
            continue
        semantic = next(iter(values))
        shape = table[str(semantic)]["shape"]
        if address in shapes and shapes[address]["shape"] != shape:
            unresolved.add("conflicting-semantics")
        shapes[address] = dict(slot=slot, source=list(address), semantic=semantic, shape=shape)
    # A semantic dimension is a minimum requirement. It cannot rule out
    # additional array, multisample, depth or render-target view specializations.
    if shapes:
        unresolved.add("additional-view-domain")
    return dict(first_recipe=0, textures=list(shapes.values()), unresolved=sorted(unresolved))


def load(path, schema):
    document = json.loads(path.read_bytes())
    fingerprint = document.pop("sha256")
    if (document.get("schema") != schema or document.get("title") not in inventory.TITLES or
            not document.get("version") or not document["programs"] or not document["files"] or
            inventory.canonical(document) != fingerprint):
        raise ValueError(f"Stale or incomplete {schema} file")
    if schema == SCHEMA:
        # Reconstruct the earlier, compiler-independent inventory. Rehashing
        # only the requirements file after losing a program must not suffice.
        original = {k: v for k, v in document.items()
                    if k not in ("inventory_sha256", "eboot_sha256", "semantics")}
        original["schema"] = inventory.SCHEMA
        original["programs"] = {k: {n: v for n, v in record.items() if n != "contract"}
                                for k, record in document["programs"].items()}
        version = version_for_executable(document["eboot_sha256"])
        version.check(document["title"], document["version"], document["eboot_sha256"])
        if inventory.canonical(original) != document["inventory_sha256"]:
            raise ValueError("Requirements do not match the original inventory")
        validate_contracts(document)
    return dict(document, sha256=fingerprint)


def declarations_for(data):
    declarations = defaultdict(list)
    for f in data["files"]:
        for item in f.get("techniques", []):
            for stage in ("vertex", "fragment"):
                if stage in item:
                    declarations[item[stage]].append(item)
    if declarations.keys()-data["programs"].keys():
        raise ValueError("Linked shader absent from the independent program inventory")
    return declarations


def validate_contracts(data):
    declarations = declarations_for(data)
    for key, record in data["programs"].items():
        if record["contract"] != obligations(record, declarations[key], data["semantics"]):
            raise ValueError(f"Static obligation disagrees with the resource layout for {key}")


def generate(data, eboot):
    digest = hashlib.sha256(eboot).hexdigest()
    files = {f["path"]: f for f in data["files"]}
    if len(files) != len(data["files"]):
        raise ValueError("Duplicate resource path")
    if data["source"] == "dump" and files.get("eboot.bin", {}).get("sha256") != digest:
        raise ValueError("Executable differs from inventory")
    table = semantics(eboot)
    declarations = declarations_for(data)
    for key, entry in data["programs"].items():
        if not re.fullmatch("[0-9a-f]{16}", key) or not entry["sites"]:
            raise ValueError("Invalid raw program identity or missing source site")
        entry["contract"] = obligations(entry, declarations[key], table)
    result = dict(data, inventory_sha256=data["sha256"], schema=SCHEMA,
                  eboot_sha256=digest, semantics=table)
    del result["sha256"]
    result["sha256"] = inventory.canonical(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("inventory", "eboot", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    args = parser.parse_args()
    data = generate(load(args.inventory, inventory.SCHEMA), args.eboot.read_bytes())
    with args.output.open("w") as stream:
        json.dump(data, stream, sort_keys=True, separators=(",", ":"))
    print(len(data["programs"]), "static contracts", data["sha256"])


if __name__ == "__main__":
    main()
