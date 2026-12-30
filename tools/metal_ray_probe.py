#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the local Metal filter experiment or verify private Mac probe logs."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging/ios"))
sys.path.insert(0, str(ROOT / "tools"))
import shader_tuning
from shader_recipe import TRIPLES
from metal_frame_graph import read_log, require

FILTER = "f69be37a6077859a"
RADIAL = "6bd6064f26080ea8"
CHAIN = ["06a65fa6ddab4a1a", FILTER, FILTER, RADIAL, RADIAL, RADIAL, "2d5c1472b60ec3cc"]


def build(cache, out, sdk, variant):
    out.mkdir(mode=0o700)
    tuning = [variant]
    objects = []
    for shader in (FILTER, RADIAL):
        for index in (0, 1):
            name = f"g3_{shader}_{index}"
            file = name + ".metal"
            source = (cache / file).read_bytes()
            code = shader_tuning.tune(source, name, tuning)
            require(source != code, f"Unchanged {name}")
            (out / file).write_bytes(code)
            objects.append(name + ".air")
            subprocess.run(["xcrun", "-sdk", sdk, "metal", "-target", TRIPLES[sdk], "-std=metal4.0",
                            "-fno-fast-math", "-c", file, "-o", objects[-1]], cwd=out, check=True)
    subprocess.run(["xcrun", "-sdk", sdk, "metallib", *objects, "-o", "rays.metallib"], cwd=out, check=True)


def pixels(lines):
    rows = defaultdict(dict)
    for line in lines:
        if not line.startswith("G3 ray check "):
            continue
        fields = {k: int(v) for k, v in (item.split("=") for item in line.split()[3:])}
        j, step = fields["job"], fields["step"]
        n = 1280*720 if step == 42 else 640*360
        require(j > 0 and step not in rows[j] and fields["pixels"] == n, "Invalid ray sample")
        require(fields["peak"] == fields["changed"] == 0, f"Pixel mismatch F{j} E{step}")
        rows[j][step] = fields
    require(rows and all(set(row) == set(range(37, 43)) for row in rows.values()), "Missing ray comparisons")
    return dict(jobs=sorted(rows), pixels=sum(r["pixels"] for row in rows.values() for r in row.values()),
                changed=0, peak=0,
                black_pixels={i: [v[i]["black"] for v in rows.values()] for i in range(37, 43)})


def timings(lines):
    stamps, totals, labels, _, matches = read_log(lines)
    rows = {}
    writers = {job for job, slot, write in matches}
    for (j, start), lab in labels.items():
        if lab[0]["op"] != "first-ps" or lab[0]["shader"] != CHAIN[0]:
            continue
        chain = [labels.get((j, start+i), []) for i in range(7)]
        require(all(x and x[0]["op"] == "first-ps" for x in chain) and
                [x[0]["shader"] for x in chain] == CHAIN, f"Unexpected sequence F{j}")
        tag = "ray-" + "ABBA"[j % 4]
        require(all(len(x) == 2 and x[1]["op"] == tag and x[1]["shader"] == x[0]["shader"]
                    for x in chain[1:6]), f"Wrong variant F{j}")
        require(j not in rows and j in totals and j in writers, f"Missing or duplicate job F{j}")
        encoders = [e for e in stamps[j] if start <= e.idx <= start+6]
        require([e.idx for e in encoders] == list(range(start, start+7)), f"Missing timestamp F{j}")
        require(all(e.kind == "R" and e.us > 0 and e.draws in ((1, 2) if k == 0 else (1,)) and
                    (e.w, e.h, e.cfmt) == ((1280, 720, 80) if k == 6 else (640, 360, 81))
                    for k, e in enumerate(encoders)), f"Unexpected pass F{j}")
        us = [e.us for e in encoders]
        rows[j] = dict(mask=us[0], filter=sum(us[1:3]), radial=sum(us[3:6]), composite=us[6],
                       total=sum(us[:6]), span=encoders[5].start+us[5]-encoders[0].start,
                       job_span=totals[j]["span_ms"]*1000)
    return paired(rows)


def paired(rows):
    starts = sorted(k for k in rows if k % 4 == 0 and all(k+i in rows for i in range(4)))
    require(starts, "No complete ABBA blocks")
    result = {}
    for metric in rows[starts[0]]:
        a = [rows[k+i][metric] for k in starts for i in (0, 3)]
        b = [rows[k+i][metric] for k in starts for i in (1, 2)]
        diff = [(a[i]+a[i+1]-b[i]-b[i+1])/2 for i in range(0, len(a), 2)]
        result[metric] = dict(A=round(median(a), 3), B=round(median(b), 3),
                              paired_delta=round(median(diff), 3), wins=sum(d > 0 for d in diff))
    return dict(first=min(rows), last=max(rows), matched=len(rows), blocks=len(starts), microseconds=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    compile_cmd = commands.add_parser("build")
    compile_cmd.add_argument("cache", type=Path)
    compile_cmd.add_argument("out", type=Path)
    compile_cmd.add_argument("--sdk", choices=TRIPLES, default="macosx")
    compile_cmd.add_argument("--variant", choices=("rays", "ray_zero"), default="rays")
    for name in ("check", "compare"):
        commands.add_parser(name).add_argument("run", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        build(args.cache, args.out, args.sdk, args.variant)
        return
    require(json.loads((args.run / "summary.json").read_text())["run_ok"], "Incomplete battle")
    with (args.run / "play.log").open() as log:
        if args.action == "compare":
            def clean():
                for line in log:
                    require(not line.startswith("G3 ray check "), "Readback enabled during timing")
                    yield line
            result = timings(clean())
        else:
            result = pixels(log)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
