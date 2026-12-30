# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent same-binary synthetic 720p/2x Metal 4 workload.

Retain a single binary and offline metallib to compare both block orders:
    python3.12 -B tests/test_mac_texture_usage_workload.py build --out /local/dir
    python3.12 -B tests/test_mac_texture_usage_workload.py check --out /local/dir
    python3.12 -B tests/test_mac_texture_usage_workload.py bench --out /local/dir
"""
import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
METAL = r"""
#include <metal_stdlib>
using namespace metal;

struct Vertex {
    float4 point [[position]];
    uint tile [[flat]];
};
struct Color {
    float4 main [[color(0)]];
    float4 aux [[color(1)]];
};
vertex Vertex mesh(uint v [[vertex_id]], uint i [[instance_id]]) {
    const float2 points[] = {float2(-0.26, -0.20),float2(0.25, -0.17),float2(-0.05, 0.35)};
    const uint lane = i % 24u;
    const float2 center=float2(-0.72+float(lane%6u)*0.29,-0.65+float(lane/6u)*0.43);
    const float thetaShift=float(((i/24u)%7u))*0.006f;
    float2 p=points[v]+center+float2(thetaShift,-thetaShift);
    return {float4(p,0.2f,1.0f), i};
}
static Color shade(Vertex v,uint sample) {
    const float2 uv=v.point.xy/float2(1280,720);
    const float layer=float(v.tile%13u)*0.015f;
    const float ms=float(sample)*0.13f;
    return {float4(0.09f+uv.x*0.55f+layer, 0.16f+uv.y*0.32f+ms,
                   0.62f-uv.x*0.28f-ms,0.38f+uv.y*0.21f),
            float4(0.14f+uv.y*0.48f+ms, 0.31f+uv.x*0.29f-layer,
                   0.09f+uv.x*0.55f+ms,0.44f+uv.x*0.31f)};
}
fragment Color raster1(Vertex v [[stage_in]]) { return shade(v,0); }
fragment Color rasterMS(Vertex v [[stage_in]], uint sample [[sample_id]]) { return shade(v,sample); }

static uint rgba(float4 value) {
    const uint4 b=uint4(round(clamp(value,0.0f,1.0f)*255.0f));
    return b.x|(b.y<<8)|(b.z<<16)|(b.w<<24);
}
kernel void postRead(texture2d<float,access::read> a [[texture(0)]],
                     texture2d<float,access::read> b [[texture(1)]],
                     device uint2 *out [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    out[p.y*640u+p.x]=uint2(rgba(a.read(p*2u)),rgba(b.read(p*2u)));
}
kernel void verify1(texture2d<float,access::read> a [[texture(0)]],
                    texture2d<float,access::read> b [[texture(1)]],
                    texture2d<float,access::read> aPost [[texture(2)]],
                    texture2d<float,access::read> bPost [[texture(3)]],
                    device uint *out [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    device uint *dst=out+4u*(p.y*1280u+p.x);
    dst[0]=rgba(a.read(p)); dst[1]=rgba(b.read(p)); dst[2]=rgba(aPost.read(p)); dst[3]=rgba(bPost.read(p));
}
kernel void verifyMS(texture2d_ms<float,access::read> a [[texture(0)]],
                     texture2d_ms<float,access::read> b [[texture(1)]],
                     texture2d<float,access::read> aPost [[texture(2)]],
                     texture2d<float,access::read> bPost [[texture(3)]],
                     device uint *out [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    device uint *dst=out+6u*(p.y*1280u+p.x);
    dst[0]=rgba(a.read(p,0)); dst[1]=rgba(b.read(p,0)); dst[2]=rgba(a.read(p,1)); dst[3]=rgba(b.read(p,1));
    dst[4]=rgba(aPost.read(p)); dst[5]=rgba(bPost.read(p));
}
"""
CONFIG = {"workload": "mrt-load-store-swizzle-v1", "width": 1280, "height": 720,
          "passes": 4, "draws": 32, "instances": 24, "slots": 3}
APPLE_SILICON = sys.platform == "darwin" and platform.machine() == "arm64"


def build(out):
    out.mkdir(parents=True, exist_ok=True)
    shader = out / "workload.metal"
    if (out / "fixture").exists() or shader.exists():
        raise ValueError("build output exists; use a fresh evidence directory")
    shader.write_text(METAL)
    for args in (
        ["metal", "-c", "workload.metal", "-o", "workload.air"],
        ["metallib", "workload.air", "-o", "workload.metallib"],
        ["clang", "-arch", "arm64", "-mmacosx-version-min=26.0", "-O2", "-fobjc-arc", "-fblocks",
         "-Wall", "-Wextra", "-Werror", "-I", ROOT / "packaging/ios",
         ROOT / "tests/mac_texture_usage_workload.m", "-framework", "Foundation", "-framework", "Metal",
         "-o", "fixture"],
    ):
        subprocess.run(["xcrun", "--sdk", "macosx", *args], cwd=out, check=True, timeout=30)
    provenance = {f: sha256((out / f).read_bytes()).hexdigest() for f in ("fixture", "workload.metallib", "workload.metal")}
    (out / "sha256.json").write_text(json.dumps(provenance, indent=2) + "\n")
    return provenance


def read_trace(stdout, require_production=False):
    records = [json.loads(line) for line in stdout.splitlines()]
    if not records or any(records[0].get(k) != v for k, v in CONFIG.items()):
        raise ValueError("missing or changed workload header")
    if type(records[0].get("production_policy")) is not bool:
        raise ValueError("missing production policy provenance")
    if require_production and not records[0]["production_policy"]:
        raise ValueError("fixture not linked to the production TextureUsage.h policy")
    return records[0], records[1:]


def check_pixels(stdout, require_production=False):
    info, rows = read_trace(stdout, require_production)
    if len(rows) != 2:
        raise ValueError("missing correctness results")
    for samples, r in enumerate(rows, 1):
        if (r.get("check") != "pixels" or r.get("samples") != samples or r.get("pixels") != 921600
                or r.get("compared_words") != 921600 * (2 * samples + 2) or r.get("negative_words", 0) <= 1024):
            raise ValueError("missing sample/negative coverage")
        distinct = r.get("distinct_samples", [])
        if len(distinct) != 2 or (samples == 1 and distinct != [0, 0]) or (samples == 2 and min(distinct) <= 1024):
            raise ValueError("multisample content not independently verified")
    return {"workload": info, "pixels": rows}


def benchmark_results(stdout, pattern, warm, count, require_production=False):
    info, rows = read_trace(stdout, require_production)
    if len(rows) != len(pattern) * (count + 1):
        raise ValueError("incomplete measured block(s)")
    blocks = []
    for i, mode in enumerate(pattern):
        selected = rows[i * (count + 1):(i + 1) * (count + 1)]
        measured = []
        for j, r in enumerate(selected[:-1]):
            value = r.get("gpu_ms", 0)
            if r.get("block") != i or r.get("mode") != mode or r.get("sample") != j or not math.isfinite(value) or value <= 0:
                raise ValueError("missing, reordered or invalid GPU feedback")
            measured.append(value)
        expected_usage = 21 if mode == "A" else 5  # ShaderRead | RenderTarget | optional PixelFormatView
        done = selected[-1]
        if any(done.get(k) != v for k, v in {"complete": i, "mode": mode, "warm": warm, "measured": count,
                                            "post_words": 460800, "root_usage": expected_usage,
                                            "resolve_usage": expected_usage}.items()):
            raise ValueError("block didn't verify expected resources or output")
        blocks.append({**done, "mean_gpu_ms": statistics.fmean(measured), "median_gpu_ms": statistics.median(measured),
                       "p95_gpu_ms": sorted(measured)[math.ceil(.95 * len(measured)) - 1],
                       "min_gpu_ms": min(measured), "max_gpu_ms": max(measured)})
    a, b = [[row["median_gpu_ms"] for row in blocks if row["mode"] == mode] for mode in "AB"]
    return {"workload": info, "pattern": pattern, "blocks": blocks, "samples": 2,
            "a_normalized_drift": abs(a[1] - a[0]) / statistics.fmean(a),
            "b_normalized_drift": abs(b[1] - b[0]) / statistics.fmean(b),
            "b_over_a_block_median_ratio": statistics.fmean(b) / statistics.fmean(a),
            "note": "GPU start-to-end spans from native Metal 4 feedback; no hardware bandwidth/compression counters."}


def run(out, args, stem, validate=False, timeout=120):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MTL_", "METAL_", "DYLD_"))}
    if validate:
        env["MTL_DEBUG_LAYER"] = "1"
    command = [str(out / "fixture"), str(out / "workload.metallib"), *args]
    # Never overwrite previously collected evidence.
    with (out / (stem + ".jsonl")).open("x") as log, (out / (stem + ".stderr")).open("x") as err:
        proc = subprocess.run(command, cwd=out, env=env, stdout=log, stderr=err, timeout=timeout)
    output = (out / (stem + ".jsonl")).read_text()
    warning = (out / (stem + ".stderr")).read_text()
    if proc.returncode == 77:
        raise unittest.SkipTest(warning.strip())
    # This is the one standard Apple informational banner, not a warning.
    # Preserve the full stderr artifact; anything else still fails validation.
    banner = re.compile(r"(?:\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d+ fixture\[\d+:\d+\] )?Metal API Validation Enabled")
    unexpected = [line for line in warning.splitlines()
                  if line.strip() and not (validate and banner.fullmatch(line.strip()))]
    if proc.returncode or unexpected:
        raise ValueError(f"{stem}: exit {proc.returncode}\n{warning}")
    return output


def cli():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("operation", choices=("build", "check", "bench"))
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--warm", default=8, type=int)
    parser.add_argument("--measure", default=32, type=int)
    parser.add_argument("--require-production-policy", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    if not APPLE_SILICON:
        parser.exit(77, "Apple Silicon required; no GPU verification performed\n")
    try:
        if args.operation == "build":
            print(json.dumps(build(out), indent=2))
            return
        recorded = json.loads((out / "sha256.json").read_text())
        if any(sha256((out / f).read_bytes()).hexdigest() != sig for f, sig in recorded.items()):
            raise ValueError("fixture binary or metallib changed after build")
        if args.operation == "check":
            report = check_pixels(run(out, ["check"], "validation", validate=True), args.require_production_policy)
            name = "validation-summary.json"
        else:
            if not 1 <= args.warm <= 120 or not 1 <= args.measure <= 240:
                raise ValueError("invalid warm/measure counts")
            # Require separate correctness validation before interpreting timings.
            proof = check_pixels((out / "validation.jsonl").read_text(), args.require_production_policy)
            if json.loads((out / "validation-summary.json").read_text()) != proof:
                raise ValueError("missing successful correctness receipt for this binary")
            perf = []
            for pattern in ("ABBA", "BAAB"):
                trace = run(out, ["bench", str(args.warm), str(args.measure), pattern], "bench-" + pattern)
                perf.append(benchmark_results(trace, pattern, args.warm, args.measure, args.require_production_policy))
            report = {"device_environment": platform.platform(), "orders": perf, "artifacts": recorded}
            name = "benchmark-summary.json"
        with (out / name).open("x") as f:
            json.dump(report, f, indent=2)
            f.write("\n")
        print(json.dumps(report, indent=2))
    except unittest.SkipTest as error:
        parser.exit(77, f"{error}; no GPU verification performed\n")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"{error}\n")


class UsageTrace(unittest.TestCase):
    def fixture(self, pattern="ABBA"):
        rows = [{**CONFIG, "production_policy": True}]
        for i, mode in enumerate(pattern):
            rows += [{"block": i, "mode": mode, "sample": j, "gpu_ms": 1.0 + i / 10} for j in range(3)]
            usage = 21 if mode == "A" else 5
            rows += [{"complete": i, "mode": mode, "warm": 2, "measured": 3,
                      "post_words": 460800, "root_usage": usage, "resolve_usage": usage}]
        return [json.dumps(x) for x in rows]

    def test_exact_sequence_and_warm_not_counted(self):
        for order in ("ABBA", "BAAB"):
            result = benchmark_results("\n".join(self.fixture(order)), order, 2, 3, True)
            self.assertEqual(result["b_over_a_block_median_ratio"], 1)
            self.assertEqual(result["blocks"][0]["median_gpu_ms"], 1)
            self.assertEqual(result["samples"], 2)

    def test_missing_wrong_usage_or_feedback_rejected(self):
        rows = self.fixture()
        for mutation in (
            rows[:-1], [rows[0], rows[2], rows[1], *rows[3:]],
            [*rows[:-1], rows[-1].replace('"resolve_usage": 21', '"resolve_usage": 5')],
            [rows[0], rows[1].replace('"gpu_ms": 1.0', '"gpu_ms": 0'), *rows[2:]],
        ):
            with self.assertRaises(ValueError):
                benchmark_results("\n".join(mutation), "ABBA", 2, 3, True)
        with self.assertRaises(ValueError):
            benchmark_results("\n".join(rows).replace('"production_policy": true', '"production_policy": false'),
                              "ABBA", 2, 3, True)

    def test_check_must_see_true_multisample_variation(self):
        rows = [{**CONFIG, "production_policy": False}]
        rows += [{"check": "pixels", "samples": s, "pixels": 921600, "compared_words": 921600*(2*s+2),
                  "distinct_samples": [40000, 40000] if s == 2 else [0, 0], "negative_words": 20000} for s in (1, 2)]
        self.assertEqual(len(check_pixels("\n".join(map(json.dumps, rows)))["pixels"]), 2)
        rows[-1]["distinct_samples"][0] = 0
        with self.assertRaises(ValueError):
            check_pixels("\n".join(map(json.dumps, rows)))


@unittest.skipUnless(APPLE_SILICON, "Apple Silicon")
class NativeTextureWorkload(unittest.TestCase):
    def test_whole_output_and_negative_control(self):
        with tempfile.TemporaryDirectory(prefix="g3-texture-workload-") as temp:
            out = Path(temp)
            build(out)
            report = check_pixels(run(out, ["check"], "validation", validate=True))
            self.assertEqual(len(report["pixels"]), 2)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] in ("build", "check", "bench"):
        cli()
    else:
        unittest.main()
