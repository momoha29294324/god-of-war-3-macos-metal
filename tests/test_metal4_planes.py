"""Mac Metal 4 version of test_stencil_plane.mm, using offline test shaders."""
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHADER = """#include <metal_stdlib>
using namespace metal;
vertex float4 vs(uint i [[vertex_id]]) { return float4(i==1?3.0:-1.0,i==2?3.0:-1.0,0.0,1.0); }
vertex float4 vsDepth(uint id [[vertex_id]]) {
    uint corner=id%3;
    float z=0.9375f-float(id/3)*0.003125f;
    return float4(corner==1?3.0f:-1.0f,corner==2?3.0f:-1.0f,z,1.0f);
}
fragment float4 fs(){return float4(0.25);}
"""


def run_probe(source, *, validate=True, shader=None):
    with tempfile.TemporaryDirectory(prefix="g3-planes-") as folder:
        tmp = Path(folder)
        (tmp / "planes.metal").write_text(SHADER)
        extra = []
        if shader:
            extra.append(["metal", "-std=metal4.0", "-fno-fast-math", "-ffp-contract=off", "-c",
                          ROOT / "packaging/ios" / shader, "-o", "direct.air"])
        for command in [
            ["metal", "-std=metal4.0", "-c", "planes.metal", "-o", "planes.air"],
            *extra,
            ["metallib", "planes.air", *(["direct.air"] if shader else []), "-o", "planes.metallib"],
            ["clang", "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
             "-DG3_PLAY_ASPECT=1", "-Wall", "-Wextra", "-Werror", "-I", ROOT / "packaging/ios",
             ROOT / "tests" / source, "-framework", "Metal",
             "-framework", "Foundation", "-o", "probe"],
        ]:
            subprocess.run(["xcrun", "--sdk", "macosx", *command],
                           cwd=tmp, check=True, timeout=60)
        result = subprocess.run([tmp / "probe", tmp / "planes.metallib"],
                                env=dict(os.environ, MTL_DEBUG_LAYER="1" if validate else "0"),
                                capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError(f"{source} exited {result.returncode}\n{result.stderr}")
        return result.stdout


def depth_samples(*, validate):
    rows = run_probe("metal4_depth_ab.m", validate=validate).splitlines()
    if len(rows) != 104:
        raise ValueError("incomplete depth benchmark")
    samples = [[], []]
    for i, row in enumerate(rows):
        trial, arm, us = row.split()
        continuous = (i % 4 in (1, 2)) ^ bool((i // 4) % 2)
        if int(trial) != i or int(arm) != continuous or not float(us) > 0:
            raise ValueError(f"invalid depth sample {row}")
        if i >= 8:
            samples[continuous].append(float(us))
    return samples


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                     "native Apple Silicon required")
class Metal4Planes(unittest.TestCase):
    def test_direct_depth_stencil_threshold_and_scaled_coordinates(self):
        self.assertIn("256 stencil values", run_probe("metal4_direct_depth.m", shader="DirectDepth.metal"))

    def test_grade_unorm_view_and_rgb_write_mask(self):
        self.assertIn("32768 colors", run_probe("metal4_grade.m", shader="GradeFetch.metal"))

    def test_exposure_two_reductions(self):
        self.assertIn("73 exposure texels", run_probe("metal4_exposure.m", shader="Exposure.metal"))

    def test_stencil_projection(self):
        self.assertIn("4096 identical", run_probe("metal4_planes.m"))

    def test_depth_split_preserves_both_planes(self):
        split, continuous = depth_samples(validate=True)
        self.assertEqual((len(split), len(continuous)), (48, 48))


if __name__ == "__main__":
    split, continuous = depth_samples(validate=False)
    for label, times in (("split", split), ("continuous", continuous)):
        print(label, "median GPU us", statistics.median(times), "samples", *times)
