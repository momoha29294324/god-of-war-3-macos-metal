#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Review Play captures or probe Metal rewrite predictions for a portable PSO seed."""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile

from metal_exports import exports
import pso_seed
import shader_image
import prebake_index


def descriptor_changes(kind, desc):
    """Yield comparison keys only. Forward predictions use a separate Metal probe."""
    if kind != "R":
        return
    _, _, state, colors, attrs, layouts = desc
    # Geometry.inc and VertexInput.h reserve slots 25 and 28.
    slots = (16, 17, 18, 19, 20, 21, 22, 23, 24, 26, 27, 29)
    if attrs and attrs[0][1:] == [0, 16]:
        shared = [i for i, (fmt, _, buf) in enumerate(attrs) if i and fmt and buf == 16]
        mesh = (attrs[0][0] == 30 and layouts[16][0] in (20, 28, 32, 40)
                and not any(c[0] for c in colors))
        quad = (attrs[0][0] == 29 and layouts[16][0] == 48 and shared == list(range(1, 7))
                and [a[1] for a in attrs[:7]] == [0, 8, 20, 28, 36, 0, 0])
        if shared and max(shared) < len(slots) and (mesh or quad):
            split = deepcopy(desc)
            for i in shared:
                split[4][i][1:] = [0, slots[i]]
                split[5][slots[i]] = layouts[16]
            yield "mesh-input" if mesh else "quad-input", split
    # Keep RT0, reflection, blend and vertex fetch identical.
    if colors[0][0] == 80 and colors[1] == [80, 0, 1, 0, 0, 1, 0, 0, 0]:
        single = deepcopy(desc)
        single[3][1][0], single[3][1][-1] = 0, 15
        yield "overlay-rt1", single
    if state[6] == 1 and desc[1] == [0, "g3_2bde139bde4ef56e_0"]:
        unmapped = deepcopy(desc)
        unmapped[2][6] = 0
        yield "fill-mapping", unmapped
    if state[0] == 2:
        single = deepcopy(desc)
        single[2][0] = 1
        yield "sample-count", single


def attribution(groups):
    """Index additions by one-based merged record number and descriptor digest."""
    known = {}
    for kind, row in groups[0]:
        known.setdefault(pso_seed.canonical(kind, row[1]), len(known) + 1)
    additions = {}
    for capture, rows in enumerate(groups[1:], 1):
        for kind, row in rows:
            key = pso_seed.canonical(kind, row[1])
            if key in known:
                continue
            if key not in additions:
                matches = []
                for change, candidate in descriptor_changes(kind, row[1]):
                    prior = known.get(pso_seed.canonical(kind, candidate))
                    if prior:
                        matches.append(dict(change=change, base_record=prior))
                label = matches[0]["change"] if len(matches) == 1 else "ambiguous" if matches else "unmatched"
                additions[key] = dict(record=len(known) + len(additions) + 1, kind=kind,
                                      descriptor_sha256=hashlib.sha256(key.encode()).hexdigest(),
                                      label=label, matches=matches, captures=[])
            sources = additions[key]["captures"]
            if not sources or sources[-1] != capture:
                sources.append(capture)
    return dict(counts=dict(Counter(row["label"] for row in additions.values())), records=list(additions.values()))


def coverage(groups):
    """Count distinct portable requests, ignoring caller labels and frequency."""
    def keys(rows):
        return {pso_seed.canonical(kind, row[1]) for kind, row in rows}

    base = keys(groups[0])
    observed = set()
    runs = []
    for rows in groups[1:]:
        requests = keys(rows)
        if not requests:
            raise ValueError("empty pipeline capture")
        missing = requests - base
        runs.append(dict(requested=len(requests), covered=len(requests) - len(missing),
                         missing=len(missing), added=len(missing - observed)))
        observed.update(requests)
    missing = observed - base
    return dict(base=len(base), requested=len(observed), covered=len(observed & base),
                missing=len(missing), added={k: sum(line.startswith(k+"\t") for line in missing)
                                            for k in ("R", "C")}, captures=runs)


def write_pair(directory, pins, seed):
    """Publish both files together, leaving the signed input bundle intact."""
    receipt = dict(pins, bundled_pso=dict(version=1, bytes=len(seed), sha256=hashlib.sha256(seed).digest()))
    pso_seed.authenticate(seed, receipt)
    if directory.exists() or directory.is_symlink():
        raise ValueError("paired output must be a new directory")
    directory.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(dir=directory.parent))
    try:
        (stage / "pso_manifest.tsv").write_bytes(seed)
        (stage / "Pair.plist").write_bytes(plistlib.dumps(receipt, fmt=plistlib.FMT_BINARY))
        stage.rename(directory)
    except BaseException:
        shutil.rmtree(stage)
        raise


def update(touchnx, image, pair, base, captures, output=None, *, paired_output=None, predict_rewrites=False):
    if not captures and not predict_rewrites:
        raise ValueError("expected at least one pipeline capture or --predict-rewrites")
    if pair.stat().st_size > 1 << 20:
        raise ValueError("unexpected size of paired build receipt")
    pins = plistlib.loads(pair.read_bytes())
    if not isinstance(pins, dict) or pins.get("play") is not True:
        raise ValueError("use an actual Play Game/Pair.plist receipt")
    original = pins
    if paired_output is not None and (base is not None or output is not None):
        raise ValueError("paired output takes its base from the supplied Game directory")
    # Converted images can have no repository seed at all. Compare against
    # what actually shipped, including Spartan predictions and prior patches.
    shipped = pair.with_name("pso_manifest.tsv")
    use_bundle = paired_output is not None or (base is None and "bundled_pso" in pins)
    if use_bundle:
        base = shipped
    if "bundled_pso" in pins:
        from shader_package import graphics_pins_for_inspection
        pins=graphics_pins_for_inspection(pins,image)
    native = shader_image.native_payload(shader_image.read_native(touchnx, image, pins))
    sid = pins["shader_id"]
    entries = shader_image.resources(touchnx).dm_entries(image)
    guest = entries["graphics/guest.metallib"]
    if not 0 < guest.size <= 256 << 20:
        raise ValueError("invalid paired guest Metal library")
    banks = (exports(b"".join(guest.chunks())), exports(native["library"]), prebake_index.pso_exports(entries))
    with image.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").digest() != pins["shader_image_sha256"]:
            raise ValueError("shader image changed while deriving export metadata")
    groups, digests = [], []
    for path, magic in [(base, pso_seed.SEED_MAGIC), *((p, pso_seed.CAPTURE_MAGIC) for p in captures)]:
        try:
            data = shader_image.repository_seed(sid) if path is None else pso_seed.read_bounded(path)
            if use_bundle and magic == pso_seed.SEED_MAGIC:
                pso_seed.authenticate(data, original)
            groups.append(pso_seed.parse(data, magic, sid, banks))
            digests.append(hashlib.sha256(data).hexdigest())
        except (UnicodeError, ValueError) as e:
            raise ValueError(f"{path or 'repository seed'}: {e}") from e
    audit = coverage(groups)
    changes = attribution(groups)
    rows = pso_seed.merge_rows(groups)
    result = pso_seed.encode(rows, sid)
    predictions = {}
    if predict_rewrites:
        from pso_rewrites import expand
        result, predictions = expand(result, image, entries, pins)
    if paired_output is not None:
        write_pair(paired_output, original, result)
    if output is not None:
        if output.is_symlink() or output.resolve() in {p.resolve() for p in [image, pair, shipped, *captures]}:
            raise ValueError("output cannot replace a receipt, capture, shader image or symlink")
        output.parent.mkdir(parents=True, exist_ok=True)
        if not output.exists() or output.read_bytes() != result:
            with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
                temporary = Path(stream.name)
                try:
                    stream.write(result)
                    stream.flush()
                    os.fsync(stream.fileno())
                except BaseException:
                    temporary.unlink(missing_ok=True)
                    raise
            try:
                os.replace(temporary, output)
            finally:
                temporary.unlink(missing_ok=True)
    destination = paired_output or output
    return {"shader_id": sid, "counts": {k: result.count(f"\n{k}\t".encode()) for k in ("R", "C")},
            "predictions": predictions,
            "base_sha256": digests[0], "capture_sha256": digests[1:], "attribution": changes,
            "coverage": audit, "sha256": hashlib.sha256(result).hexdigest(),
            "duplicates": sum(map(len, groups))-len(rows), "output": str(destination) if destination else None}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--touchnx", required=True, type=Path)
    p.add_argument("--image", required=True, type=Path, help="matching full paired shaders.img")
    p.add_argument("--pair", required=True, type=Path, help="matching Game/Pair.plist build receipt")
    p.add_argument("--base", type=Path, help="Override the paired app seed (repository seed for legacy images)")
    p.add_argument("--capture", default=[], action="append", type=Path, help="manual or diagnostic capture TSV, repeat in encounter order")
    p.add_argument("--predict-rewrites", action="store_true",
                   help="probe new descriptor variants on Mac Metal 4 after merging any captures")
    dest = p.add_mutually_exclusive_group()
    dest.add_argument("--output", type=Path, help="seed destination; omit both outputs to check only")
    dest.add_argument("--paired-output", type=Path, help="new directory for updated Pair.plist and seed, "
                      "using the authenticated pso_manifest.tsv next to --pair")
    a = p.parse_args()
    try:
        report = update(a.touchnx, a.image, a.pair, a.base, a.capture, a.output,
                        paired_output=a.paired_output, predict_rewrites=a.predict_rewrites)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as e:
        p.error(str(e))
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
