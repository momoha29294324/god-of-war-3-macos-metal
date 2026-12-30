#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a private Mac replay variant from a paired Play image and a partial SPIR-V cache."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))

import build
import metal_exports
import paired_profiles
import pso_seed
import shader_image
import shader_tuning
import shaders
import supplement


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical_ir(text):
    # A different Metal compiler can record its version, and the linker can
    # uniquify anonymous types differently. Preserve every use and definition.
    text = re.sub(rb'^(!\d+ = !\{)!"Apple metal version [0-9.]+ \(metalfe-[0-9.]+\)"\}$',
                  rb'\1!"Metal"}', text, flags=re.M)
    names = {}

    def local(match):
        return names.setdefault(match[0], b"%local." + str(len(names)).encode())

    return re.sub(rb'%struct\._\d+(?:\.\d+)*\b', local, text)


def verify_module(name, original, rebuilt):
    if original == rebuilt:
        return

    def instructions(module):
        tool = metal_exports._metal_opt()
        return canonical_ir(subprocess.check_output([tool, "-S", "-o", "-"], input=module))

    if instructions(original) != instructions(rebuilt):
        raise ValueError(f"{name}: cannot reproduce original AIR with this compiler and source")


def source_for(name, records, cache):
    # Numeric suffixes are local to each cache. The clipped vertex entry
    # uses native.plist's own provenance even if guest.json has the same name.
    entry = records.get(name.removeprefix("clip_"))
    if not entry or not pso_seed.HEX.fullmatch(entry.get("sha256", "")):
        raise ValueError(f"{name}: missing SPIR-V source identity")
    expected = entry["sha256"]
    path = cache.get(expected)
    if path is None:
        return None
    data = path.read_bytes()
    if digest(data) != expected:
        raise ValueError(f"{name}: SPIR-V changed after indexing")
    return data


def tune_bank(blob, records, cache, work, tools, jobs):
    metal, linker, flags, recipe, cross = tools
    options = recipe.get("tuning", ())
    programs = set().union(*(shader_tuning.PASSES[key] for key in options))
    original = metal_exports._records(blob)
    work.mkdir()
    changes = {}
    missing = []

    def translate(numbered):
        i, (name, stage, module) = numbered
        plain = work / f"{i}.air"
        plain.write_bytes(module)
        match = re.fullmatch(r"(?:clip_)?g3_([0-9a-f]{16})_\d+", name)
        if not match or match[1] not in programs or (stage == "vertex" and not name.startswith("clip_")):
            return plain, plain
        spv = source_for(name, records, cache)
        if spv is None:
            missing.append(name)
            return plain, plain
        kind, entry = shaders.entry_point(spv)
        if (kind, stage) not in (("vert", "vertex"), ("frag", "fragment")):
            raise ValueError(f"{name}: incompatible SPIR-V stage")
        args = shaders.cross_args(entry, name, kind)
        before = shaders.final_msl(subprocess.check_output([cross, *args], input=spv))
        if name.startswith("clip_"):
            before = supplement.adapt_viewport(before, name)
        after = shader_tuning.tune(before, name, options)
        if before == after:
            return plain, plain

        def compile_air(code, folder):
            path = work / folder
            path.mkdir(exist_ok=True)
            source = path / (name + ".metal")
            air = source.with_suffix(".air")
            source.write_bytes(code)
            subprocess.run([metal, *flags, source.name, "-o", air.name], cwd=path, check=True)
            return air

        changes[name] = dict(source=digest(spv), original=digest(before), tuned=digest(after))
        return compile_air(before, "control"), compile_air(after, "variant")

    def link(files, label):
        output = work / (label + ".metallib")
        subprocess.run([linker, *(f.relative_to(work) for f in files), "-o", output.name],
                       cwd=work, check=True)
        data = output.read_bytes()
        rows = metal_exports._records(data)
        if [(n, s) for n, s, _ in rows] != [(n, s) for n, s, _ in original]:
            raise ValueError(f"{label}: changed Metal function order or stage")
        return data, rows

    with ThreadPoolExecutor(jobs) as pool:
        files = list(pool.map(translate, enumerate(original)))
        if changes:
            _, control = link((a for a, _ in files), "control")
            blob, variant = link((b for _, b in files), "variant")

            def check(i):
                name, _, old = original[i]
                # Every modified program must reconstruct its untuned counterpart.
                # The final linked bytes of ALL other programs must retain their IR.
                verify_module(name, old, (control if name in changes else variant)[i][2])

            list(pool.map(check, range(len(original))))
    return blob, dict(total=len(original), changes=changes, missing=sorted(missing))


def compile_variant(args, work, output, old, raw):
    cross = shutil.which("spirv-cross")
    if not cross:
        raise RuntimeError("Install the spirv-cross CLI to compile local SPIR-V")
    native = shader_image.native_payload(raw)
    rf = shader_image.resources(args.touchnx)
    entries = rf.dm_entries(args.image)
    if pso_seed.MEMBER in entries:
        raise ValueError("Use a combined Play image without an embedded pipeline seed")
    guest = json.loads(b"".join(entries["graphics/guest.json"].chunks()))
    library = b"".join(entries["graphics/guest.metallib"].chunks())
    if digest(library) != guest["sha256"] or old["library"].hex() != guest["sha256"]:
        raise ValueError("Invalid source library")
    records = {r["function"]: r for r in guest["programs"]}
    if len(records) != len(guest["programs"]):
        raise ValueError("Repeated guest program name")
    cache = {digest(p.read_bytes()): p for p in args.cache.glob("0x*.spv")}
    tools = (*shaders.shader_toolchain("iphoneos", "supplement", cross), cross)
    base, base_report = tune_bank(library, records, cache, work / "guest", tools, args.jobs)
    extra, extra_report = tune_bank(native["library"], native["compiled"].get("programs", {}), cache,
                                    work / "supplement", tools, args.jobs)
    if not (base_report["changes"] or extra_report["changes"]):
        raise ValueError("No eligible changes for this image, cache and G3_OFFLINE_TUNE")

    def replace(name, data):
        path = work / name
        path.write_bytes(data)
        entries["graphics/" + name] = rf.Span(path)

    if base_report["changes"]:
        guest["sha256"] = digest(base)
        replace("guest.json", (json.dumps(guest, indent=2) + "\n").encode())
        replace("guest.metallib", base)
    if extra_report["changes"]:
        replace("native.plist", plistlib.dumps(dict(native, library=extra), fmt=plistlib.FMT_BINARY))
    sid, number = shader_image.identities(entries)
    replace("fingerprint.txt", (number + "\n").encode("ascii"))
    image = output / "shaders.img"
    rf.pack(image, entries)
    if shader_image.image_pins(args.touchnx, args.image)["shader_image_sha256"] != old["shader_image_sha256"]:
        raise ValueError("Source image changed during offline compilation")

    return image, sid, number, dict(options=tools[3]["tuning"], guest=base_report, supplement=extra_report)


def captured_seed(entries, sid, seed, captures, previous=None):
    # Require first-use captures for this exact output. Never relabel the
    # old seed or import a device's pso_user.tsv as a portable manifest.
    groups = [pso_seed.iter_rows(seed, pso_seed.SEED_MAGIC, sid)]
    if previous is not None:
        groups.append(pso_seed.iter_rows(previous, pso_seed.SEED_MAGIC, sid))
    for path in captures:
        rows = pso_seed.parse(pso_seed.read_bounded(path), pso_seed.CAPTURE_MAGIC, sid)
        if not rows:
            raise ValueError(f"Empty pipeline capture: {path}")
        groups.append(rows)
    merged = pso_seed.encode(pso_seed.merge_rows(groups), sid)
    return shader_image.verify_seed(entries, sid, merged)


def repack(args, work, output):
    paired_profiles.verify_profile(args.profile)
    old = plistlib.loads((args.bundle / "Pair.plist").read_bytes())
    if old.get("play") is not True:
        raise ValueError("Expected a paired Play bundle")
    previous = pso_seed.read_bounded(args.bundle / "pso_manifest.tsv")
    pso_seed.authenticate(previous, old)
    raw = shader_image.read_native(args.touchnx, args.image, old)
    if args.pair_only:
        image, sid, number = args.image, old["shader_id"], old["seed_fingerprint"]
        report = {}
    else:
        image, sid, number, report = compile_variant(args, work, output, old, raw)
    pins, seed = build.bundled_play_pins(args.touchnx, args.profile, image, binding_cache=args.cache)
    if pins["shader_id"] != sid or pins["seed_fingerprint"] != number:
        raise ValueError("Repacked image does not match the verified program set")
    if args.capture or args.pair_only:
        entries = shader_image.resources(args.touchnx).dm_entries(image)
        # Re-pairing keeps prior observations of this exact image, including
        # ones that weren't triggered a second time. Retuning starts fresh.
        seed = captured_seed(entries, sid, seed, args.capture, previous if args.pair_only else None)
        pins["bundled_pso"] = dict(version=1, bytes=len(seed), sha256=hashlib.sha256(seed).digest())
    pipelines = pso_seed.bundled_bytes(seed, pins)["rows"]
    pins["internal_profiles"] = paired_profiles.MANIFEST
    game = output / "Game"
    game.mkdir()
    for name in paired_profiles.NAMES:
        os.link(args.profile / name, game / name)
    (game / "Pair.plist").write_bytes(plistlib.dumps(pins, fmt=plistlib.FMT_BINARY))
    (game / "pso_manifest.tsv").write_bytes(seed)
    report.update(source=old["shader_image_sha256"].hex(), image=pins["shader_image_sha256"].hex(),
                  shader_id=sid, pipelines=pipelines)
    (output / "tuning.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    if not args.pair_only:
        for name in ("guest", "supplement"):
            bank = report[name]
            print(name, len(bank["changes"]), "changed,", len(bank["missing"]), "uncached, kept original")
    print("Verified private replay image", report["image"], "with", pipelines, "warmup rows")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("image", "bundle", "profile", "cache", "touchnx", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--pair-only", action="store_true",
                        help="Keep the existing image and prepare a new Game directory")
    parser.add_argument("--capture", action="append", type=Path, default=[],
                        help="Validated pso_seed_capture.tsv from the output image, repeatable")
    args = parser.parse_args()
    if args.jobs < 1 or args.out.exists() or args.out.is_symlink():
        parser.error("Use a new output directory and a positive job count")
    with tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        work = Path(tmp)
        output = work / "result"
        output.mkdir()
        repack(args, work, output)
        output.rename(args.out)


if __name__ == "__main__":
    main()
