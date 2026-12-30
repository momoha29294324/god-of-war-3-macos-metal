# SPDX-License-Identifier: GPL-2.0-or-later
"""Preserve compiler resource order independently of the neutral GSR2 description."""
import hashlib
import json
import re
import struct

from shader_layout import describe
from vertex_fetch import vertex_fetch

NAME = re.compile(r"g3_[0-9a-f]{16}_(0|[1-9][0-9]?)")
STAGES = {"vert": "vertex", "frag": "fragment", "comp": "compute"}


def fingerprint(walker):
    # Shader::SrtLayoutFingerprint. Compare only, never execute the walker.
    value = 14695981039346656037
    for byte in walker:
        value = ((value ^ byte) * 1099511628211) & 0xffffffffffffffff
    return value


def capture(path, row):
    """Extract one v33 compiler record beside the exact SPIR-V input."""
    from supplement import layout, metadata_path

    name = row["function"]
    if not NAME.fullmatch(name) or path.name != "0x"+name[3:]+".spv":
        raise ValueError("Invalid compiler input name "+name)
    shader, variant = int(name[3:19], 16), int(name[20:])
    source = metadata_path(path, shader, variant)
    if not source.is_file():
        return None
    meta = source.read_bytes()
    marker = meta.find(struct.pack("<Q", shader), 512)
    if (marker < 6496+24 or marker+40 > len(meta) or
            struct.unpack_from("<QQ", meta, 8) != (int(source.stem, 16), variant) or
            struct.unpack_from("<I", meta, 36)[0] != {"vert": 3, "frag": 0, "comp": 5}[row["stage"]]):
        raise ValueError("Wrong compiler metadata for "+name)
    # v33 serializes StageSpecialization after the 24-byte header.
    # InfoPersistent begins 6496 bytes before its pgm_hash field.
    plan = layout(meta, shader)
    if plan is None:
        return None
    # G3L2 cannot encode non-default vertex/instance offset SGPRs.
    if plan[15] and meta[472:474] != b"\xff\xff":
        return None
    fetch = vertex_fetch(meta, shader, plan) if plan[15] else None
    if plan[15] and not fetch:
        raise ValueError("Missing vertex specialization for "+name)
    describe(name, STAGES[row["stage"]], plan, fetch)
    start = marker+40+plan[12]*4+32
    length, = struct.unpack_from("<Q", meta, start-16)
    if start+length > len(meta) or length > 65536:
        raise ValueError("Truncated compiler table for "+name)
    return dict(layout=plan.hex(), fetch=fetch.hex() if fetch else "", source=row["sha256"],
                walker=struct.pack("<QQ", length, fingerprint(meta[start:start+length])).hex(),
                specialization=hashlib.sha256(meta[24:marker-6496]).hexdigest())


def resolve(row, recipe, record):
    """Require the same variant, specialization and table walk as the catalog."""
    name = row["function"]
    plan = bytes.fromhex(record["layout"])
    fetch = bytes.fromhex(record["fetch"]) or None
    stage = STAGES[row["stage"]]
    describe(name, stage, plan, fetch)
    at = 48+4*plan[12]
    if (plan[:4] != b"G3L2" or bool(plan[15]) != bool(fetch) or
            record["source"] != row["sha256"] or len(recipe) < at+16+32 or
            recipe[:16] != struct.pack("<4sIII", b"GSR2", 2, 288, 352) or recipe[16:24] != plan[4:12] or
            struct.unpack_from("<I", recipe, 28)[0] != {"vert": 3, "frag": 0}[row["stage"]] or
            struct.unpack_from("<QQ", recipe, 32) != (int(name[20:]), plan[12]) or
            recipe[at:at+16].hex() != record["walker"] or
            hashlib.sha256(recipe[at+16:-32]).hexdigest() != record["specialization"] or
            hashlib.sha256(recipe[:-32]).digest() != recipe[-32:]):
        raise ValueError("Compiler/catalog binding mismatch for "+name)
    return plan, fetch


def from_entries(entries, pins, extra, cache=None):
    """Sign only indexed guest layouts. Supplement and clip functions own their maps."""
    raw = b"".join(entries["graphics/guest.json"].chunks())
    if hashlib.sha256(raw).digest() != pins["meta"]:
        raise ValueError("Guest manifest changed during binding extraction")
    layouts, fetches, live = {}, {}, []
    for row in json.loads(raw)["programs"]:
        name = row["function"]
        if not NAME.fullmatch(name):
            raise ValueError("Invalid guest function "+name)
        key = "graphics/ShaderCatalog/"+name[3:]+".recipe"
        if key not in entries or name in extra["layouts"]:
            continue
        if not 0 < entries[key].size <= 16384:
            raise ValueError("Invalid recipe length for "+name)
        record = row.get("bindings")
        if record is None and cache is not None:
            path = cache / ("0x"+name[3:]+".spv")
            if path.is_file():
                if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
                    raise ValueError("Compiler input differs from guest.json for "+name)
                record = capture(path, row)
        if record is None:
            live.append(name)
            continue
        recipe = b"".join(entries[key].chunks())
        layouts[name], fetch = resolve(row, recipe, record)
        if fetch:
            fetches[name] = fetch
    print(f"Guest bindings: {len(layouts)} compiler maps, {len(live)} require GCN resolution", flush=True)
    return dict(version=1, meta=pins["meta"], library=pins["library"], native=pins["native"],
                layouts=layouts, fetches=fetches, live=sorted(live))


def validate(pins, programs, recipes, supplement):
    """Check ownership before applying the signed overlay to the indexed adapter."""
    expected = {n for n, data in recipes.items() if data[:4] == b"GSR2" and n not in supplement}
    table = pins.get("resource_bindings")
    if table is None and not expected:
        return {}
    if (not isinstance(table, dict) or table.get("version") != 1 or
            any(table.get(k) != pins[k] for k in ("meta", "library", "native")) or
            not isinstance(table.get("layouts"), dict) or not isinstance(table.get("fetches"), dict) or
            not isinstance(table.get("live"), list)):
        raise ValueError("Missing or stale guest binding table")
    plans, fetches, live = table["layouts"], table["fetches"], table["live"]
    if (not plans.keys() <= expected or not fetches.keys() <= plans.keys() or
            live != sorted(expected - plans.keys())):
        raise ValueError("Guest binding coverage differs from the indexed catalog")
    for name, plan in plans.items():
        row, fetch = programs[name], fetches.get(name)
        layout = describe(name, STAGES[row["stage"]], plan, fetch)
        if layout["format"] != "G3L2" or bool(layout["attributes"]) != bool(fetch):
            raise ValueError("Invalid indexed binding plan "+name)
        if "bindings" in row and (plan, fetch) != resolve(row, recipes[name], row["bindings"]):
            raise ValueError("Signed plan differs from compiler order for "+name)
    return table
