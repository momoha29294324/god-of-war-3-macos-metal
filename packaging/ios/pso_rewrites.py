# SPDX-License-Identifier: GPL-2.0-or-later
"""Predict new Play descriptors from an already validated, image-bound seed."""
from collections import Counter, defaultdict
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile

import prebake_index as index
import pso_seed
from spartan_pso import SLOTS, build_probe, probe_descriptors

EMPTY = [0, 0, 1, 0, 0, 1, 0, 0, 15]
RETAINED = [80, 0, 1, 0, 0, 1, 0, 0, 0]


def multisample_libraries(routes, objects):
    """Relate 1x adaptations to ordinary PS libraries in the very same program route."""
    ordinary = defaultdict(set)
    adapted = defaultdict(set)
    for program, i, reserved in routes:
        if reserved or i >= len(objects):
            raise ValueError("Invalid paired PSO program route")
        obj = objects[i]
        # Same guest program ID, byte length and code digest. Library hashes
        # alone do not identify a route, and several specializations can fit.
        key = program, obj[5], obj[7]
        digest = obj[-1].hex()
        if obj[6] == 0:
            ordinary[key].add(digest)
        elif obj[6] == index.SINGLE_FRAGMENT:
            adapted[digest].add(key)
    result = {}
    for digest, keys in adapted.items():
        alternatives = set()
        for key in keys:
            if len(ordinary[key]) > 2:
                alternatives.clear()
                break
            alternatives.update(ordinary[key])
        # Bound speculation to the small families in the converted bank.
        result[digest] = sorted(alternatives) if len(alternatives) <= 2 else []
    return result


def shared(desc, offsets):
    result = deepcopy(desc)
    for i, offset in offsets.items():
        result[4][i] = [desc[4][i][0], offset, SLOTS[0]]
        result[5][SLOTS[i]] = [0, 1, 1]
    return result


def variants(desc, multisample):
    v, f, state, colors, attrs, layouts = desc
    samples = state[0]
    if samples not in (1, 2) or state[6] or colors[1:] != [EMPTY]*7 or not attrs:
        return
    rt = colors[0]
    if (v == [0, "g3_2bde139b2d7fe5be_0"] and f == [0, "g3_2bde139bde4ef56e_0"]
            and samples == 1 and rt[0] in (80, 81) and rt[1:] == EMPTY[1:]
            and not any(a[0] for a in attrs)):
        mapped = deepcopy(desc)
        mapped[2][6] = 1
        yield "fill-mapping", mapped
        return

    # Only canonical independent fetches. Never clear a slot still used by
    # another attribute, or recursively rewrite a previously packed layout.
    formats = [a[0] for a in attrs if a[0]]
    if not 3 <= len(formats) <= len(SLOTS):
        return
    slots = SLOTS[:len(formats)]
    if (attrs[:len(formats)] != [[fmt, 0, slot] for fmt, slot in zip(formats, slots)]
            or any(layouts[i][1:] != [1, 1] or not layouts[i][0] for i in slots)):
        return
    strides = [layouts[i][0] for i in slots]
    stride = strides[0]
    if rt == EMPTY and v[0] != 3 and f[0] != 3 and formats[0] == 30 and stride in (20, 28, 32, 40):
        # MeshInput.h. Float4 aliases position. Short4Normalized on larger
        # records has two possible offsets not distinguished by a PSO.
        offsets = {31: 0}
        if stride == 20:
            offsets[24] = 12
        if stride in (32, 40):
            offsets.update({9: stride-12, 18: stride-8})
        fields = {i: offsets[fmt] for i, fmt in enumerate(formats)
                  if fmt in offsets and strides[i] == stride}
        if fields:
            yield "mesh-input", shared(desc, fields)
        return

    if samples != 1 or v[0] != 1 or not v[1].startswith("clip_g3_") or rt[-1] != 15:
        return
    # Restrict sample expansion to opaque, sRGB scene geometry. Never
    # promote a single-sample-only library to 2x, even if Metal accepts it.
    if rt == [81, *EMPTY[1:]] and formats[0] == 30:
        names = multisample.get(f[1], [f[1]]) if f[0] == 3 else [f[1]]
        for name in names:
            double = deepcopy(desc)
            double[1][1] = name
            double[2][0] = 2
            yield "sample-count" if name == f[1] else "sample-library", double
    if rt[0] != 80:
        return
    # Geometry.inc can retain RT1 independently of packing the quad.
    quad = (v[1] == "clip_g3_558438755163cc2e_0" and f == [0, "g3_55843875f540132a_0"]
            and formats == [29, 30, 29, 29, 30, 31, 31] and strides == [48]*7)
    prefix = (v[1] == "clip_g3_45ba1f549ca1c413_0" and f == [0, "g3_45ba1f5416e28ec2_0"]
              and len(formats) == 9)
    if quad or prefix or formats[0] == 30:
        retained = deepcopy(desc)
        retained[3][1] = RETAINED.copy()
        yield "overlay-rt1", retained
        if quad:
            offsets = dict(enumerate((8, 20, 28, 36, 0, 0), 1))
            yield "quad-input", shared(desc, offsets)
            yield "quad-input+overlay-rt1", shared(retained, offsets)


def candidates(rows, multisample):
    known = set()
    proposed = {}
    for i, (kind, row) in enumerate(rows, 1):
        if kind != "R":
            continue
        known.add(pso_seed.canonical(kind, row[1]))
        for rule, desc in variants(row[1], multisample):
            key = pso_seed.canonical(kind, desc)
            proposed.setdefault(key, (rule, i, desc))
    return {k: v for k, v in proposed.items() if k not in known}


def expand(seed, image, entries, pins):
    """Append only Metal-tested predictions, keeping all real captures first."""
    if index.MEMBER not in entries:
        raise ValueError("Metal rewrite prediction requires an indexed Play graphics image")
    sid = pins["shader_id"]
    rows = pso_seed.iter_rows(seed, pso_seed.SEED_MAGIC, sid)
    proposed = candidates(rows, multisample_libraries(*index.tables(entries[index.MEMBER])))
    if not proposed:
        return seed, {}
    with tempfile.TemporaryDirectory(prefix="pso-rewrites-") as directory:
        work = Path(directory)
        build_probe(work)
        results = probe_descriptors(work, image, entries, proposed)
    if len(results) != len(proposed) or set(results) - {"ok", "rejected"}:
        raise ValueError("Incomplete Metal rewrite probe")
    with image.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").digest() != pins["shader_image_sha256"]:
            raise ValueError("Paired shaders.img changed during Metal rewrite probe")
    accepted = []
    counts = Counter()
    for (rule, i, desc), status in zip(proposed.values(), results):
        if status == "ok":
            row = [f"rewrite/{rule}/{i}", desc]
            pso_seed.validate("R", row, None)
            accepted.append(pso_seed.canonical("R", row))
            counts[rule] += 1
        else:
            counts["rejected"] += 1
    result = seed + "".join(line+"\n" for line in accepted).encode()
    # The prefix was validated by the caller. Enforce the runtime bounds
    # on the combined seed before signing it.
    if len(result) > pso_seed.LIMIT or result.count(b"\nR\t") + result.count(b"\nC\t") > pso_seed.MAX_ROWS:
        raise ValueError("Predictions exceed the Play pipeline manifest limit")
    return result, dict(counts)
