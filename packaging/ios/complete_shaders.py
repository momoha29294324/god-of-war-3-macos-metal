#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generate checked offline shader inputs from a static, original-game inventory.

The report describes only this batch. It is not a claim of complete shader or
runtime coverage: a static declaration may omit live resource specializations.
No gameplay trace or captured shader is an input to this tool.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import importlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import sys
import tempfile

import shader_inventory as inventory
import shader_requirements as requirements
from shader_layout import describe
from shader_techniques import techniques
from shaders import entry_point

SCHEMA = "g3-static-shader-batch-v1"
ID = re.compile(r"(?:0x)?([0-9a-fA-F]{16})\Z")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def shader_id(value):
    match = ID.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Invalid shader ID: {value!r}")
    return match.group(1).lower()


def compact(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def read_id_selection(groups, paths):
    values = [shader_id(value) for group in groups for value in group]
    for path in paths:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            line = line.strip()
            if line:
                try:
                    values.append(shader_id(line))
                except ValueError as exc:
                    raise ValueError(f"{path}:{n}: {exc}") from exc
    counts = Counter(values)
    return sorted(counts), sorted(key for key, count in counts.items() if count > 1)


def baseline_ids(path, required):
    if not path:
        return set()
    data = json.loads(path.read_bytes())
    if (data.get("schema") != "g3-coverage-v1" or data.get("title") != required["title"] or
            data.get("version") != required["version"] or
            data.get("requirements_sha256") != required["sha256"] or
            not isinstance(data.get("variants"), dict)):
        raise ValueError("Baseline does not match the verified requirements")
    if any(not isinstance(k, str) or not re.fullmatch(r"[0-9a-f]{16}", k) or
           not isinstance(v, dict) for k, v in data["variants"].items()):
        raise ValueError("Invalid baseline variant inventory")
    return {ident for ident, entries in data["variants"].items() if entries}


def available_sources(args):
    if args.rom:
        if not args.touchnx:
            raise ValueError("--rom requires --touchnx")
        rows = inventory.image_entries(args.rom, args.touchnx)
    else:
        rows = inventory.folders(args.game)
    result = {}
    for name, size, chunks in rows:
        # The independently inventoried path is relative, with no traversal.
        path = PurePosixPath(name)
        if (path.is_absolute() or not name or any(p in ("", ".", "..") for p in name.split("/"))
                or "\\" in name or name in result):
            raise ValueError(f"Invalid or duplicate source path: {name!r}")
        result[name] = (size, chunks)
    return result


def verified_file(info, sources):
    name = info["path"]
    if name not in sources:
        raise ValueError(f"Source unavailable: {name}")
    size, chunks = sources[name]
    if size != info["size"] or size > 512 << 20:
        raise ValueError(f"Source size differs or is unsupported: {name}")
    data = b"".join(chunks())
    if len(data) != size or digest(data) != info["sha256"]:
        raise ValueError(f"Source differs from requirements: {name}")
    return data


def linked_header(data, code, stage, expected_abi, expected_usage):
    """Recover the unique header whose validated contents end at this code."""
    if not isinstance(code, int) or code < 40 or code > len(data):
        raise ValueError("Linked code position outside source")
    options = []
    cursor, end = max(12, code-4096+12), code-24
    while cursor < end:
        marker = data.find(b"\xff\xff\xff\xff", cursor, end)
        if marker < 0:
            break
        cursor = marker+1
        start = marker-12
        fixed = 60 if stage == 0 else 40
        if start < 0 or start+fixed > code:
            continue
        if struct.unpack_from("<I", data, start+8)[0] != code-start:
            continue
        count = data[start+3]
        n = fixed+count*4
        n += data[start+56]*2 if stage == 0 else data[start+36]*4+data[start+37]*2
        if ((n+3) & ~3) != code-start:
            continue
        header = data[start:code]
        usage = [list(row) for row in struct.iter_unpack("4B", header[fixed:fixed+count*4])]
        if digest(header[16:]) == expected_abi and usage == expected_usage:
            options.append(header)
    if len(options) != 1:
        raise ValueError(f"Ambiguous or unavailable linked header ({len(options)} candidates)")
    return options[0]


def linked_program(data, path, package, stage, parsed, program):
    """Verify actual header, bytecode, input gap and v7 footer against inventory."""
    code, abi, usage, ident = parsed
    wanted_stage = 1 if stage == "vertex" else 0
    if (program["stage"] != stage or abi != program["abi_sha256"] or
            usage != program["usage"] or not any(s["file"] == path and s["package"] == package and
                                                   s["offset"] == code for s in program["sites"])):
        raise ValueError("Linked stage disagrees with independent inventory")
    header = linked_header(data, code, wanted_stage, abi, usage)
    length = program["length"]
    if not isinstance(length, int) or not 8 <= length <= 65536 or code+length > len(data):
        raise ValueError("Invalid bytecode length")
    instructions = data[code:code+length]
    token, distance = struct.unpack_from("<II", instructions)
    footer = code+(distance+1)*8
    if (token != 0xbeeb03ff or distance >= 8192 or footer < code+length or
            footer+28 > len(data)):
        raise ValueError("Invalid GCN code/footer bounds")
    magic, flags, actual = struct.unpack_from("<8sI4xQ", data, footer)
    if (magic != b"OrbShdr\7" or flags >> 8 != length or (flags >> 2) & 15 != wanted_stage or
            actual != ident or digest(instructions) != program["code_sha256"] or
            digest(data[code+length:footer]) != program["inputs_sha256"]):
        raise ValueError("Original code, input gap or footer does not match inventory")
    return header, instructions


def build_declarations(required, selected):
    """Keep every declaration, without equating material permutation to suffix."""
    programs = required["programs"]
    files = {}
    declarations = defaultdict(list)
    for info in required["files"]:
        name = info["path"]
        if name in files:
            raise ValueError(f"Duplicate required resource path: {name}")
        files[name] = info
        for item in info.get("techniques", []):
            for stage in ("vertex", "fragment"):
                if item.get(stage) in selected:
                    declarations[item[stage]].append((name, item))
    return files, declarations


def prepare(required, selected, sources, *, all_linked=False, on_verified=None):
    """Return fully verified jobs and per-ID failures; never use captures."""
    programs = required["programs"]
    files, declarations = build_declarations(required, set(selected))
    conflicts = {item.get("id") for item in required.get("conflicts", [])}
    failures = {}
    wanted = defaultdict(lambda: defaultdict(set))
    expected = Counter()
    multi = set()
    for ident in selected:
        program = programs[ident]
        stage = program["stage"]
        if stage not in ("vertex", "fragment"):
            failures[ident] = "Unsupported shader stage"
            continue
        if ident in conflicts:
            failures[ident] = "Conflicting duplicate program identity"
            continue
        rows = declarations.get(ident, [])
        if not rows:
            failures[ident] = "No linked static technique is available"
            continue
        signatures = set()
        try:
            for file, item in rows:
                if not isinstance(item.get("package"), str):
                    raise ValueError("Technique has no package")
                vs, ps = (programs[item[stage]] for stage in ("vertex", "fragment"))
                if vs["stage"] != "vertex" or ps["stage"] != "fragment":
                    raise ValueError("Technique has an invalid linked stage")
                if not vs["abi_sha256"] or not ps["abi_sha256"] or vs["usage"] is None or ps["usage"] is None:
                    raise ValueError("A linked stage has no verified ABI")
                # Runtime-relevant declarations and BOTH stage headers must
                # agree. Keys/permutations are not Metal function suffixes.
                signatures.add(compact([item["vertices"], item["textures"],
                                        vs["abi_sha256"], vs["usage"],
                                        ps["abi_sha256"], ps["usage"]]))
            if len(signatures) != 1:
                if not all_linked:
                    raise ValueError("Ambiguous linked technique specialization")
                multi.add(ident)
        except (KeyError, TypeError, ValueError) as exc:
            failures[ident] = str(exc) or "Incomplete linked technique"
            continue
        for file, item in rows:
            key = compact(item)
            wanted[file][key].add(ident)
            expected[(ident, file, key)] += 1

    jobs = {}
    seen = Counter()
    for file in sorted(wanted):
        needed = wanted[file]
        affected = set().union(*needed.values())
        packages = {json.loads(key)["package"] for key in needed}
        try:
            data = verified_file(files[file], sources)
            if on_verified is not None:
                on_verified(data, files[file])
            for start, size, _tag, name in inventory.mc.records(data):
                if name not in packages or not size or struct.unpack_from("<I", data, start-64)[0] != 0x770001:
                    continue
                for tech, stages in techniques(data, start, size):
                    item = dict(package=name, **tech)
                    key = compact(item)
                    for ident in needed.get(key, ()):
                        seen[(ident, file, key)] += 1
                        if ident in failures:
                            continue
                        try:
                            vsid, psid = item["vertex"], item["fragment"]
                            if 1 not in stages or 0 not in stages:
                                raise ValueError("Both linked shader stages are required")
                            vh, vc = linked_program(data, file, name, "vertex", stages[1], programs[vsid])
                            ph, pc = linked_program(data, file, name, "fragment", stages[0], programs[psid])
                            if stages[1][3] != int(vsid, 16) or stages[0][3] != int(psid, 16):
                                raise ValueError("Linked program ID disagrees with technique")
                            stage = programs[ident]["stage"]
                            candidate = dict(id=ident, stage=stage, vs_header=vh, ps_header=ph,
                                             code=vc if stage == "vertex" else pc,
                                             code_sha256=programs[ident]["code_sha256"],
                                             abi_sha256=programs[ident]["abi_sha256"],
                                             technique=item, semantics=required["semantics"])
                            # Distinct material keys and linked program IDs can
                            # share a specialization. Compare the actual ABI and
                            # vectors, not the serialized material permutation.
                            compare = (vh, ph, candidate["code"], compact(item["vertices"]), compact(item["textures"]))
                            # Only an explicitly guarded multi-variant consumer can keep
                            # several proven declarations. Disagreeing bytes for the
                            # same declaration remain a hard failure in either mode.
                            slot = ident
                            if ident in multi:
                                slot = (ident, programs[vsid]["abi_sha256"], programs[psid]["abi_sha256"],
                                        compare[3], compare[4])
                            if slot in jobs and jobs[slot][0] != compare:
                                raise ValueError("Ambiguous linked stage header or bytecode")
                            jobs.setdefault(slot, (compare, candidate))
                        except (KeyError, TypeError, ValueError, struct.error) as exc:
                            failures[ident] = str(exc) or "Invalid linked program"
        except (OSError, KeyError, ValueError, struct.error) as exc:
            for ident in affected:
                failures.setdefault(ident, str(exc) or "Source unavailable")
    for (ident, file, key), count in expected.items():
        if seen[(ident, file, key)] != count:
            failures.setdefault(ident, f"Linked technique occurrence mismatch: {file}")
    return {key: job for key, (_, job) in jobs.items() if job["id"] not in failures}, failures, declarations


def validate_result(job, spv, layout, fetch):
    stage = job["stage"]
    if not isinstance(spv, bytes) or entry_point(spv)[0] != ("vert" if stage == "vertex" else "frag"):
        raise ValueError("Compiler returned an invalid SPIR-V stage")
    if not isinstance(layout, bytes) or layout[:4] != (b"G3L2" if stage == "vertex" else b"G3P2"):
        raise ValueError("Compiler returned an invalid layout format")
    description = describe("g3_"+job["id"]+"_0", stage, layout, fetch)
    count = description["attributes"]
    if description["base"] > 12 or (stage == "fragment" and (description["base"] or count)):
        raise ValueError("Compiler returned an unsupported layout")
    if stage == "vertex" and count and fetch is None:
        raise ValueError("Vertex specialization is unavailable")
    if stage == "fragment" and fetch is not None:
        raise ValueError("Fragment stage has unexpected vertex metadata")
    if fetch:
        classes = layout[-count:] if count else b""
        if any(fetch[5+9*i+4] != classes[i] for i in range(count)):
            raise ValueError("Vertex fetch classes disagree with layout")
    return description


def publish(out, job, spv, layout, fetch):
    """Publish a mutually paired set; never overwrite a different artifact."""
    name = "0x"+job["id"]+"_0"
    if fetch is None and (out/(name+".g3v")).exists():
        raise ValueError(f"Conflicting existing specialization: {name}.g3v")
    files = {name+".g3l": hashlib.sha256(spv).digest()+layout}
    if fetch is not None:
        files[name+".g3v"] = hashlib.sha256(spv).digest()+hashlib.sha256(layout).digest()+fetch
    files[name+".spv"] = spv
    for filename, data in files.items():
        path = out/filename
        if path.exists() and (not path.is_file() or path.read_bytes() != data):
            raise ValueError(f"Conflicting existing artifact: {filename}")
    made = []
    with tempfile.TemporaryDirectory(prefix=".publish-", dir=out) as temp:
        try:
            for filename, data in files.items():
                source, destination = Path(temp)/filename, out/filename
                source.write_bytes(data)
                try:
                    os.link(source, destination)
                    made.append(destination)
                except FileExistsError:
                    if not destination.is_file() or destination.read_bytes() != data:
                        raise ValueError(f"Conflicting existing artifact: {filename}")
        except Exception:
            for path in made:
                path.unlink(missing_ok=True)
            raise


def translate(job, compiler, module, out):
    with tempfile.TemporaryDirectory(prefix=".shader-", dir=out) as temp:
        result = module.translate(compiler, job, Path(temp))
    if job["stage"] == "fragment":
        spv, layout = result
        fetch = None
    else:
        spv, layout, fetch = result
    description = validate_result(job, spv, layout, fetch)
    publish(out, job, spv, layout, fetch)
    return dict(id=job["id"], stage=job["stage"], spv_sha256=digest(spv),
                layout_sha256=digest(layout), fetch_sha256=digest(fetch) if fetch else None,
                attributes=description["attributes"])


def run(args, report):
    required = requirements.load(args.requirements, requirements.SCHEMA)
    report["requirements_sha256"] = required["sha256"]
    eboot = args.eboot.read_bytes()
    if digest(eboot) != required["eboot_sha256"] or requirements.semantics(eboot) != required["semantics"]:
        raise ValueError("Executable or semantics differ from requirements")
    present = baseline_ids(args.baseline, required)
    explicit, duplicate_ids = read_id_selection(args.only, args.ids)
    report["duplicate_requested_ids"] = duplicate_ids
    requested = explicit if args.only or args.ids else sorted(required["programs"])
    selected = []
    for ident in requested:
        program = required["programs"].get(ident)
        if program is None:
            report["failures"].append(dict(id=ident, reason="ID absent from requirements"))
        elif args.stage != "all" and program["stage"] != args.stage:
            if explicit:
                report["skipped"].append(dict(id=ident, reason="stage filter"))
        elif ident in present:
            report["skipped"].append(dict(id=ident, reason="baseline contains this ID"))
        else:
            selected.append(ident)
    report["excluded_by_limit"] = max(0, len(selected)-args.limit) if args.limit is not None else 0
    if args.limit is not None:
        selected = selected[:args.limit]
    report["selected"] = len(selected)
    if not selected:
        return
    jobs, failures, declarations = prepare(required, selected, available_sources(args))
    for ident, reason in sorted(failures.items()):
        report["failures"].append(dict(id=ident, stage=required["programs"][ident]["stage"], reason=reason))
    compilers, modules = {}, {}
    for stage in sorted({job["stage"] for job in jobs.values()}):
        try:
            module = importlib.import_module("static_"+stage)
            compiler_dir = args.out/".compilers"/stage
            compiler_dir.mkdir(parents=True, exist_ok=True)
            modules[stage] = module
            compilers[stage] = module.build(args.ps4_root.resolve(), args.gcn_build.resolve(), compiler_dir.resolve())
        except Exception as exc:
            for ident, job in list(jobs.items()):
                if job["stage"] == stage:
                    report["failures"].append(dict(id=ident, stage=stage, reason="Compiler unavailable: "+str(exc)))
                    del jobs[ident]
    for job in jobs.values():
        job["eboot"] = eboot
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        pending = {pool.submit(translate, job, compilers[job["stage"]], modules[job["stage"]], args.out): ident
                   for ident, job in jobs.items()}
        for future in as_completed(pending):
            ident = pending[future]
            try:
                result = future.result()
                result["linked_declarations"] = len(declarations[ident])
                result["duplicate_declarations"] = max(0, len(declarations[ident])-1)
                report["successes"].append(result)
            except Exception as exc:
                report["failures"].append(dict(id=ident, stage=jobs[ident]["stage"],
                                               reason=str(exc) or type(exc).__name__))
    report["successes"].sort(key=lambda item: item["id"])
    report["failures"].sort(key=lambda item: item["id"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--game", type=Path)
    source.add_argument("--rom", type=Path)
    parser.add_argument("--touchnx", type=Path)
    parser.add_argument("--requirements", "--required", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    for name in ("eboot", "ps4-root", "gcn-build", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--stage", choices=("all", "vertex", "fragment"), default="all")
    parser.add_argument("--only", nargs="+", action="append", default=[], metavar="ID")
    parser.add_argument("--ids", type=Path, action="append", default=[], metavar="FILE")
    args = parser.parse_args(argv)
    if args.jobs < 1 or args.limit is not None and args.limit < 1:
        parser.error("--jobs and --limit must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    report = dict(schema=SCHEMA, status="error", requirements_sha256=None, selected=0,
                  successes=[], failures=[], skipped=[], duplicate_requested_ids=[], excluded_by_limit=0)
    try:
        run(args, report)
        report["status"] = ("partial" if report["successes"] else "blocked") if report["failures"] else "batch-complete"
    except Exception as exc:
        report["error"] = str(exc) or type(exc).__name__
    finally:
        report["counts"] = {key: len(report[key]) for key in ("successes", "failures", "skipped")}
        temp = args.out/"report.json.tmp"
        temp.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n")
        temp.replace(args.out/"report.json")
        print(json.dumps({k: v for k, v in report.items() if k not in ("successes", "failures", "skipped")}, indent=2))
    return 0 if report["status"] == "batch-complete" else 1


if __name__ == "__main__":
    sys.exit(main())
