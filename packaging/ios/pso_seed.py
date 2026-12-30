# SPDX-License-Identifier: GPL-2.0-or-later
"""Portable GOW3 descriptor manifest grammar (runtime: MetalPipelines.m)."""
import hashlib
import json
import re

LIMIT = 64 << 20
MAX_ROWS = 32768
MEMBER = "graphics/pso_manifest.tsv"
SEED_MAGIC = "# GOW3-PSO-SEED-1"
CAPTURE_MAGIC = "# GOW3-PSO-CAPTURE-1"
HEX = re.compile(r"[0-9a-f]{64}")
FUNCTION = re.compile(r"[0-9a-zA-Z_]{1,128}")
COLORS = {0, 10, 13, 25, 30, 55, 65, 70, 71, 80, 81, 90, 105, 115, 125}


def read_bounded(path):
    with path.open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError(f"{path}: exceeds runtime byte limit")
    return data


def integers(values, limits):
    return (type(values) is list and len(values) == len(limits)
            and all(type(n) is int and 0 <= n <= cap for n, cap in zip(values, limits)))


def function(value, stage, exports):
    if not (type(value) is list and len(value) == 2 and type(value[0]) is int
            and value[0] in (0, 1, 3) and isinstance(value[1], str)
            and (HEX if value[0] == 3 else FUNCTION).fullmatch(value[1])):
        raise ValueError("function must be from one of the immutable package shader banks")
    # 2 is process-local. The third authenticated catalogue holds bank 3.
    index = 2 if value[0] == 3 else value[0]
    if exports is not None and (index >= len(exports) or exports[index].get(value[1]) != stage):
        raise ValueError(f"unknown or wrong-stage {stage} shader {value[0]}:{value[1]}")


def validate(kind, row, exports):
    count = 2 if kind == "R" else 3
    if (type(row) is not list or len(row) != count or not isinstance(row[0], str)
            or not 1 <= len(row[0].encode("utf-8")) <= 256
            or any(ord(c) < 32 or 127 <= ord(c) < 160 for c in row[0])):
        raise ValueError("invalid pipeline record or key")
    d = row[1]
    if kind == "C":
        if not (row[2] == "C" and type(d) is list and len(d) == 2 and d[0] == "C"):
            raise ValueError("invalid compute descriptor")
        function(d[1], "compute", exports)
        return
    if type(d) is not list or len(d) != 6:
        raise ValueError("invalid render descriptor")
    v, f, m, colors, attrs, layouts = d
    function(v, "vertex", exports)
    function(f, "fragment", exports)
    if (not integers(m, (16, 1, 1, 1, 16, 3, 1, 1, 1, 3, 2, 1))
            or m[0] not in {1, 2, 4, 8, 16} or (not m[8] and any(m[9:11]))):
        raise ValueError("invalid fixed render settings")
    if (type(colors) is not list or len(colors) != 8
            or not all(integers(c, (1024, 2, 19, 19, 5, 19, 19, 5, 15))
                       and c[0] in COLORS for c in colors)):
        raise ValueError("invalid color attachment")
    n = 31 if m[11] else 0
    if (type(attrs) is not list or type(layouts) is not list or len(attrs) != n or len(layouts) != n
            or not all(integers(a, (55, 2048, 30)) and a[0] not in {43, 44} for a in attrs)
            or not all(integers(l, (2048, 4, 65535)) for l in layouts)):
        raise ValueError("invalid vertex descriptor")


def parse(data, magic, expected, exports=None):
    return list(iter_rows(data, magic, expected, exports))


def iter_rows(data, magic, expected, exports=None):
    """Yield validated rows without retaining every vertex array during signing."""
    if len(data) > LIMIT or not HEX.fullmatch(expected):
        raise ValueError("invalid manifest size or shader id")
    if not data.endswith(b"\n") or b"\r" in data:
        raise ValueError("expected UTF-8 TSV with LF line endings")
    lines = data.decode("utf-8").split("\n")
    head = lines.pop(0)
    unbound = magic == SEED_MAGIC and head == magic + "\t-"
    if head != magic + "\t" + expected and not unbound:
        raise ValueError("manifest has no exact matching shader-image identity")
    count = 0
    for lineno, line in enumerate(lines, 2):
        if not line or line.startswith("#"):
            continue
        try:
            kind, value = line.split("\t", 1)
            if unbound or kind not in ("R", "C") or count >= MAX_ROWS:
                raise ValueError("unsupported row, too many rows, or unbound nonempty seed")
            row = json.loads(value)
            validate(kind, row, exports)
            count += 1
            yield kind, row
        except (ValueError, RecursionError) as e:
            raise ValueError(f"line {lineno}: {e}") from e


def skip_unrelated_default(data, expected):
    """Use no rows from a well-formed seed bound to a different image.

    This applies only to the repository default; explicitly supplied inputs
    still go through strict identity checks. Do not hide malformed defaults.
    """
    header = data.partition(b"\n")[0].split(b"\t")
    if len(header) != 2 or header[0] != SEED_MAGIC.encode("ascii"):
        return data
    try:
        carried = header[1].decode("ascii")
    except UnicodeDecodeError:
        return data
    if HEX.fullmatch(carried) and carried != expected:
        parse(data, SEED_MAGIC, carried)
        return encode([], expected)
    return data


def canonical(kind, row):
    return kind + "\t" + json.dumps(row, ensure_ascii=False, separators=(",", ":"))


def merge_rows(groups):
    seen, merged = set(), []
    for rows in groups:
        for kind, row in rows:
            # MetalPipelines.m keys the descriptor independently of the caller label.
            key = canonical(kind, row[1])
            if key not in seen:
                seen.add(key)
                merged.append(canonical(kind, row))
    return merged


def encode(lines, shader_id):
    if len(lines) > MAX_ROWS:
        raise ValueError("merged manifest exceeds runtime row limit")
    data = ("\n".join([SEED_MAGIC + "\t" + (shader_id if lines else "-"),
                      "# CUSA01740 / portable immutable-bank Metal 4 descriptors."] + lines) + "\n").encode()
    if len(data) > LIMIT:
        raise ValueError("merged manifest exceeds runtime byte limit")
    return data


def authenticate(value, pins):
    """Verify the entire resource against Pair before checking its descriptors."""
    spec=pins.get("bundled_pso")
    if (not isinstance(spec,dict) or set(spec)!={"version","bytes","sha256"} or
        type(spec["version"]) is not int or spec["version"]!=1 or type(spec["bytes"]) is not int or
        not 0<spec["bytes"]<=LIMIT or len(value)!=spec["bytes"]):
        raise ValueError("Invalid signed bundled PSO seed metadata")
    actual=hashlib.sha256(value)
    if actual.digest()!=spec["sha256"]:
        raise ValueError("Bundled PSO seed differs from Pair.plist")
    shader_id=pins.get("shader_id")
    if (not isinstance(shader_id,str) or not HEX.fullmatch(shader_id) or
        value.partition(b"\n")[0]!=(SEED_MAGIC+"\t"+shader_id).encode("ascii")):
        raise ValueError("Bundled PSO seed lacks the exact paired shader ID")
    return actual.hexdigest()


def bundled_bytes(value,pins,exports=None):
    digest = authenticate(value, pins)
    count = sum(1 for _ in iter_rows(value, SEED_MAGIC, pins["shader_id"], exports))
    return {"sha256":digest,"rows":count,"bytes":len(value)}


def bundled_archive(z,prefix,pins):
    name=prefix+"Game/pso_manifest.tsv"
    others=[n for n in z.namelist() if n.rsplit("/",1)[-1]=="pso_manifest.tsv" and n!=name]
    if others:
        raise ValueError("Unexpected bundled PSO seed path")
    if "bundled_pso" not in pins:
        if name in z.namelist() or "legacy_graphics" in pins:
            raise ValueError("Missing signed bundled PSO seed pins")
        return None
    if name not in z.namelist() or not 0<z.getinfo(name).file_size<=LIMIT:
        raise ValueError("Invalid bundled PSO seed member")
    return bundled_bytes(z.read(name),pins)
