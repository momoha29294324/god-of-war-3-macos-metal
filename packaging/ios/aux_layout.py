# SPDX-License-Identifier: GPL-2.0-or-later
"""Match final AIR constant blocks to the host writers. Never infer a layout from a shader ID."""
from functools import lru_cache
from pathlib import Path
import re

HEADER = Path(__file__).resolve().parents[2] / "gpu/shadps4/shader_recompiler/aux_layout.h"
WIDTH = {"uint": 4, "float": 4, "uint2": 8, "uint4": 16}
FIELD = re.compile(r'X\(\w+(?:\+\d+)?, (\w+), (\w+), (\d+), (\d+), \w+(?:\[\d+\])?\)')
AIR_FIELD = re.compile(r'i32 (\d+), i32 (\d+), i32 (\d+), !"(\w+)", !"(\w+)"')


def parse_schema(text):
    values, layouts = {}, {}
    for line in text.replace("\\\n", "").splitlines():
        if not line.strip() or line.startswith(("//", "#pragma once")):
            continue
        const = re.fullmatch(r"#define G3_AUX_(\w+) (\d+)", line)
        if const and const[1] not in values:
            values[const[1]] = int(const[2])
            continue
        macro = re.fullmatch(r"#define G3_AUX_(\w+)_FIELDS\(X\) (.*)", line)
        if not macro or macro[1] in layouts:
            raise ValueError("Unsupported AUX definition: " + line)
        fields, end = [], 0
        for spec in re.split(r'\s+(?=X\()', macro[2].strip()):
            match = FIELD.fullmatch(spec)
            if not match or match[2] not in WIDTH:
                raise ValueError("Invalid AUX field: " + spec)
            name, typ, offset, count = match.groups()
            width, offset, count = WIDTH[typ], int(offset), int(count)
            if offset < end or offset % width or any(f[-1] == name for f in fields):
                raise ValueError("Overlapping, misaligned or duplicate AUX field: " + name)
            end = offset + width * max(1, count)
            fields.append((offset, width, count, typ, name))
        align = values["ALIGNMENT"]
        if not align or (end + align - 1) // align * align != values[macro[1]+"_SIZE"]:
            raise ValueError("Wrong AUX structure size: " + macro[1])
        layouts[macro[1]] = fields
    if (set(layouts) != {"SCENE", "GCN"} or values["NONE"] != 0 or
            len({values["NONE"], values["SCENE"], values["GCN"]}) != 3):
        raise ValueError("Missing or ambiguous AUX writers")
    return values, layouts


@lru_cache(maxsize=1)
def schema():
    return parse_schema(HEADER.read_text())


def match_air(arg, nodes, slot, count):
    def one(pattern, label):
        item = re.findall(pattern, arg)
        if len(item) != 1:
            raise ValueError("Missing or ambiguous AuxData " + label)
        return int(item[0])

    def number(key):
        return one(r'!"air\.' + key + r'", i32 (\d+)', key)

    if (slot, count) != (0, 1) or '!"air.read"' not in arg or number("address_space") != 2:
        raise ValueError(f"Expected one constant AuxData at buffer 0, got {arg}")
    ref = one(r'!"air\.struct_type_info", !(\d+)', "member table")
    size, align = number("arg_type_size"), number("arg_type_align_size")
    constants, layouts = schema()
    candidates = [key for key in layouts if constants[key+"_SIZE"] == size]
    if not candidates or number("buffer_size") != size or align != constants["ALIGNMENT"]:
        raise ValueError(f"Unsupported AuxData size/alignment {size}/{align}")
    body = nodes.get(ref, "")
    actual = []
    for record in re.split(r', (?=i32 \d+, i32 \d+, i32 \d+, !")', body):
        match = AIR_FIELD.fullmatch(record)
        if not match:
            raise ValueError("Malformed AuxData member: " + record)
        offset, stride, length, typ, name = match.groups()
        actual.append((int(offset), int(stride), int(length), typ, name))
    for key in candidates:
        if actual == layouts[key]:
            return constants[key]
    expected = layouts[candidates[0]]
    i = next((i for i, pair in enumerate(zip(expected, actual)) if pair[0] != pair[1]),
             min(len(expected), len(actual)))
    raise ValueError(f"AuxData member {i}: expected {expected[i:i+1]}, got {actual[i:i+1]}")


def catalog(banks, pins):
    """The signed Pair pins cover the exact guest library and native.plist bytes."""
    constants, _ = schema()
    result = {"version": constants["VERSION"], "library": pins["library"]}
    if "supplement" in banks:
        result["native"] = pins["native"]
    for bank in ("guest", "supplement"):
        if bank not in banks:
            continue
        stages = {}
        for name, record in banks[bank].items():
            stage = record["stage"]
            if stage != "compute" and 0 in record["buffers"] and "aux" not in record:
                raise ValueError(f"{bank}/{stage}/{name}: unknown constant block at buffer 0")
            stages.setdefault(stage, {})[name] = record.get("aux", constants["NONE"])
        result[bank] = stages
    return result


def from_entries(entries, pins, *, air_cache=None):
    from metal_exports import inspect_library
    from shader_image import native_payload
    import hashlib

    def read(name, key, limit):
        span = entries["graphics/"+name]
        if not 0 < span.size <= limit:
            raise ValueError("Invalid AUX library size: " + name)
        blob = b"".join(span.chunks())
        if hashlib.sha256(blob).digest() != pins[key]:
            raise ValueError("Changed AUX library: " + name)
        return blob

    blobs = {"guest": read("guest.metallib", "library", 256 << 20)}
    if pins.get("play"):
        blobs["supplement"] = native_payload(read("native.plist", "native", 512 << 20))["library"]
    banks = {}
    for key, blob in blobs.items():
        try:
            banks[key] = inspect_library(blob) if air_cache is None else air_cache.library(key, blob)
        except ValueError as exc:
            raise ValueError(f"{key}: {exc}") from exc
    return catalog(banks, pins)
