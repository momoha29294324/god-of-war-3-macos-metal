#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile linked WAD techniques into guarded iPhoneOS Metal 4 candidates.

Like nxnative dmsh_build, enumerate the static map before translation. Separate
the translation key from the final MSL content cache. The native GCN compiler
owns specialization and the renderer must still check it against the draw.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import struct
import tempfile

import complete_shaders as batch
from play_deps import shader_libraries
import prebake_index as index
from prebake_metal import PrebakeMetal
import static_fragment
import static_mesh

HERE = Path(__file__).resolve().parent


def bridge(deps, work):
    host = deps / "shaders-macosx/gcn/gcn_build_id.h"
    target = deps / "shaders-iphoneos/gcn/gcn_build_id.h"
    if host.read_bytes() != target.read_bytes():
        raise ValueError("Different host and iPhone GCN cache IDs")
    path = work / "prebake.dylib"
    subprocess.run(["xcrun", "-sdk", "macosx", "clang++", "-std=c++23", "-O2", "-dynamiclib",
                    "-I", deps/"ps4-native-mac/3rdparty/gcn-recompiler/include",
                    "-I", deps/"spirv-cross", HERE/"PrebakeTool.cpp", *shader_libraries(deps, "macosx"),
                    "-framework", "Foundation", "-framework", "Metal", "-lz", "-o", path], check=True)
    return source_reader(path)


def source_reader(path):
    fn = ctypes.CDLL(str(path)).g3PrebakeSource
    fn.restype = ctypes.c_char_p
    fn.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_bool, ctypes.c_uint64,
                   ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t]

    def source(data, job):
        why = ctypes.create_string_buffer(1024)
        result = fn(data, len(data), job["stage"] == "vertex", int(job["id"], 16),
                    len(job["code"]), why, len(why))
        if not result:
            raise ValueError(why.value.decode(errors="replace") or "Restoring specialization failed")
        return result
    return source


def group_key(job, program):
    # Vertex inputs do not depend on the linked pixel program. PS interpolation
    # uses the linked VS output semantics. Keep every relevant declaration.
    tech = job["technique"]
    values = ([job["vs_header"].hex(), tech["vertices"]] if job["stage"] == "vertex" else
              [job["ps_header"].hex(), job["vs_header"].hex(), tech["textures"]])
    return batch.digest(batch.compact([job["stage"], job["code_sha256"], program["inputs_sha256"],
                                      program["usage"], *values]).encode())


def groups(jobs, required):
    grouped = {}
    for job in sorted(jobs.values(), key=lambda j: j["id"]):
        ident = job["id"]
        key = group_key(job, required["programs"][ident])
        representative, ids = grouped.setdefault(key, (job, set()))
        if representative["code"] != job["code"]:
            raise ValueError("Different programs in a specialization group")
        ids.add(ident)
    return sorted(((k, (j, sorted(ids))) for k, (j, ids) in grouped.items()),
                  key=lambda p: (-len(p[1][1]), p[1][0]["id"], p[0]))


def translated(module, compiler, job, directory, key):
    folder = directory / key[:2]
    folder.mkdir(parents=True, exist_ok=True)
    path, stamp = folder/(key+".gcn"), folder/(key+".sha256")
    if path.is_file() and stamp.is_file():
        blob = path.read_bytes()
        if index.sha(blob) == stamp.read_bytes():
            return path, blob
    with tempfile.TemporaryDirectory(dir=folder) as d:
        tmp = Path(d)
        blob = module.prebake(compiler, job, tmp)
        if not isinstance(blob, bytes) or not blob.startswith(b"GCNS") or len(blob) > index.MAX_PAYLOAD:
            raise ValueError("Invalid serialized GCN output")
        (tmp/"cache.blob").write_bytes(blob)
        (tmp/"cache.sha").write_bytes(index.sha(blob))
        (tmp/"cache.blob").replace(path)
        (tmp/"cache.sha").replace(stamp)
    return path, blob


def modes(job, ids, mesh):
    # OlympusPort contrato.cpp VertexJob, rigid meshes and Targets. Unlike
    # a PSO list these are shader specializations, independent of the draw
    # order, the render pipeline state and any particular save.
    if job["stage"] == "vertex":
        yield "full"
        vertices = tuple(tuple(row) for row in job["technique"]["vertices"])
        if any(row[1] in (8, 10) for row in vertices):
            yield "rigid"
        # Only equivalent program/ABI/vertex declarations share a group.
        # Keep enabled *slots*, not the mesh's source semantic numbers.
        yield from sorted({slots for ident in ids for slots in mesh.get((ident, vertices), ())})
    else:
        yield "unorm"
        if struct.unpack_from("<I", job["ps_header"], 28)[0]:
            yield "srgb"
            if static_fragment.hero_msaa_pair(job):
                yield static_fragment.HERO_MSAA
            if static_fragment.combat_material(job):
                yield static_fragment.COMBAT_SRGB


def combat_groups(jobs, required, selected):
    """Only share translations within one explicitly requested material."""
    by_id = defaultdict(dict)
    for slot, job in jobs.items():
        ident = job["id"]
        if job["stage"] == "fragment" and static_fragment.COMBAT_SRGB in modes(job, [ident], {}):
            by_id[ident][slot] = job
    missing = set(selected) - by_id.keys()
    if missing:
        raise ValueError("No verified sRGB combat technique for " + ", ".join(sorted(missing)))
    return [group for ident in selected for group in groups(by_id[ident], required)]


def run(args):
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    required = batch.requirements.load(args.requirements, batch.requirements.SCHEMA)
    eboot = args.eboot.read_bytes()
    if (batch.digest(eboot) != required["eboot_sha256"] or
            batch.requirements.semantics(eboot) != required["semantics"]):
        raise ValueError("Wrong executable or semantics")
    overlay = getattr(args, "combat_fragment", None)
    if overlay:
        if args.stage == "vertex" or args.limit is not None:
            raise ValueError("--combat-fragment cannot be combined with --stage vertex or --limit")
        selected = sorted(set(overlay))
        for ident in selected:
            if required["programs"].get(ident, {}).get("stage") != "fragment":
                raise ValueError("Unknown fragment program " + ident)
        if (args.out / "prebake.bin").exists():
            raise ValueError("Use a separate output directory for a combat overlay")
    else:
        selected = sorted(k for k, p in required["programs"].items()
                          if args.stage == "all" or p["stage"] == args.stage)
    print(f"Checking {len(selected)} candidates against original files", flush=True)
    requested_stage = "fragment" if overlay else args.stage
    mesh, mesh_issues = defaultdict(set), {}

    def collect_mesh(data, info):
        try:
            for identity, masks in static_mesh.extra_modes(data, info).items():
                mesh[identity].update(masks)
        except (ValueError, struct.error) as exc:
            # A malformed mesh cannot authorize a new variant. The independent
            # WAD program checks still apply to the full and rigid forms.
            mesh_issues[info["path"]] = str(exc)

    jobs, failures, declarations = batch.prepare(required, selected, batch.available_sources(args),
        all_linked=True, on_verified=collect_mesh if requested_stage != "fragment" else None)
    del declarations
    if overlay and failures:
        raise ValueError("Cannot verify combat material " +
                         ", ".join(f"{key} ({why})" for key, why in sorted(failures.items())))
    todo = combat_groups(jobs, required, selected) if overlay else groups(jobs, required)
    del jobs
    if args.limit:
        for _, (_, ids) in todo[args.limit:]:
            failures.update(dict.fromkeys(ids, "outside batch limit"))
        todo = todo[:args.limit]
    print("Static groups", Counter(job["stage"] for _, (job, _) in todo), flush=True)
    if not todo:
        raise ValueError("No verified linked techniques")
    tasks = [(sig, job, ids, mode) for sig, (job, ids) in todo for mode in modes(job, ids, mesh)
             if not overlay or mode == static_fragment.COMBAT_SRGB]
    del mesh
    successes, failed, errors = [], {}, Counter(failures.values())
    metal = PrebakeMetal(args.out/"metal")
    with tempfile.TemporaryDirectory(dir=args.out) as d:
        work = Path(d)
        source = bridge(args.deps, work)
        adapters = {}
        for stage in sorted({job["stage"] for _, (job, _) in todo}):
            mod = importlib.import_module("static_"+stage)
            exe = mod.build(args.deps/"ps4-native-mac", args.deps/"shaders-macosx/gcn", work/stage)
            inputs = [HERE/("static_"+stage+".py"), HERE/("gcn_static_"+stage+".cpp"),
                      HERE/"shader_requirements.py", HERE/"LiveShader.h",
                      args.deps/"shaders-macosx/gcn/libgcn_recompiler.a"]
            chain = batch.digest(b"".join(index.sha(p.read_bytes()) for p in inputs))
            adapters[stage] = mod, exe, chain

        def compile_one(group):
            signature, original, ids, mode = group
            job = dict(original, **{original["stage"] + "_mode": mode})
            mod, exe, chain = adapters[job["stage"]]
            label = "mesh-" + "-".join(map(str, mode)) if isinstance(mode, tuple) else mode
            key = batch.digest((chain + required["eboot_sha256"] + signature + job["id"] + label).encode())
            job["eboot"] = eboot
            path, blob = translated(mod, exe, job, args.out/"gcn", key)
            msl = source(blob, job)
            lib = metal.compile(msl, job["stage"])
            return dict(id=job["id"], stage=job["stage"], ids=ids, key=key,
                        mode="mesh" if isinstance(mode, tuple) else mode, blob=path, library=lib,
                        blob_sha=index.sha(blob), lib_sha=index.sha(lib.read_bytes()),
                        length=len(job["code"]), code_sha256=job["code_sha256"])

        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            pending = {pool.submit(compile_one, group): group for group in tasks}
            for i, completed in enumerate(as_completed(pending), 1):
                try:
                    successes.append(completed.result())
                except (ValueError, subprocess.CalledProcessError) as exc:
                    details = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else None
                    if isinstance(details, bytes):
                        details = details.decode(errors="replace")
                    reason = (details or str(exc))[:500]
                    signature, job, ids, mode = pending[completed]
                    for ident in ids:
                        failed.setdefault(ident, {})[f"{signature}/{mode}"] = reason
                    errors[reason] += len(ids)
                if i in (1, 25) or i % 500 == 0 or i == len(tasks):
                    print(i, "/", len(tasks), "compiled", len(successes), "issues", errors.most_common(4), flush=True)
    covered = {k for obj in successes for k in obj["ids"]}
    for ident in covered:
        failures.pop(ident, None)
    count = Counter(required["programs"][ident]["stage"] for ident in covered)
    failures.update({k: v for k, v in failed.items() if k not in covered})
    if sum(count.values()) + len(failures) != len(selected):
        raise ValueError("Incomplete accounting")
    report = dict(schema="g3-prebake-v1", status="partial" if failures or failed or mesh_issues else "batch-complete",
                  requirements_sha256=required["sha256"], selected=len(selected),
                  groups=len(todo), candidates=len(tasks), objects=len(successes), ids=dict(count),
                  modes=dict(Counter(o["mode"] for o in successes)), unresolved=len(failures),
                  stage=requested_stage, limit=args.limit, mesh_issues=mesh_issues,
                  libraries=len({x["lib_sha"] for x in successes}))
    if overlay:
        report["combat_fragments"] = selected
    publish = bool(successes) and (not overlay or report["status"] == "batch-complete")
    if publish:
        index.write(args.out/"prebake.bin", required["sha256"], successes)
        with (args.out/"prebake.bin").open("rb") as f:
            report["sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
    print(json.dumps(report), flush=True)
    report["failures"] = failures
    report["partial_modes"] = {k: v for k, v in failed.items() if k in covered}
    (args.out/"prebake.json").write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    return 0 if publish else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--game", type=Path)
    source.add_argument("--rom", type=Path)
    parser.add_argument("--touchnx", type=Path)
    for name in ("requirements", "eboot", "deps", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--stage", choices=("all", "vertex", "fragment"), default="all")
    parser.add_argument("--combat-fragment", action="append", metavar="ID",
                        help="Only add the verified combat sRGB variant for this fragment ID (repeatable)")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--limit", type=int)
    opts = parser.parse_args()
    if opts.jobs < 1 or opts.limit is not None and opts.limit < 1:
        parser.error("jobs and limit must be positive")
    raise SystemExit(run(opts))
