"""Regression for native Metal 4 reflection plans on Apple Silicon.

The fixture shader is compiled offline in a temporary directory. The harness
uses a real Metal 4 pipeline for reflection and controlled guest/resource
objects to exercise the actual bindStage method without starting the game.
"""
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
HARNESS = ROOT / "tests/mac_binding.m"

SHADER = r"""
#include <metal_stdlib>
using namespace metal;
vertex float4 binding_vertex(uint id [[vertex_id]],
    constant float4 &constant_alias_3 [[buffer(4)]],
    device const float4 *ssbo_5 [[buffer(5)]]) {
    return float4(float(id), 0, 0, 1) + constant_alias_3 + ssbo_5[0];
}
struct SceneData {
    float4 viewport; uint4 user[4]; uint4 offsets[2]; uint2 tail; uint motion;
    uint scene_size; uint logical_scene_size; uint logical_image_sizes[128];
};
struct AuxData {
    float xoffset, yoffset, xscale, yscale;
    uint4 buf_offsets0, buf_offsets1;
    uint2 buf_offsets2;
    uint buf_sizes[56];
};
fragment float4 binding_fragment(constant SceneData &scene [[buffer(0)]],
                                 texture2d<float> image [[texture(0)]],
                                 sampler state [[sampler(0)]]) {
    return image.sample(state, float2(0.5)) + float(scene.scene_size);
}
fragment float4 binding_solid() { return float4(0.5); }
fragment float4 binding_ms(texture2d_ms<float> samples [[texture(4)]],
                           texture2d<float, access::read> plane [[texture(2)]]) {
    return samples.read(uint2(0), 1) + plane.read(uint2(0));
}
fragment float4 binding_wide(constant AuxData &push_data [[buffer(0)]],
                             texture2d<float> image12 [[texture(12)]],
                             texture2d<float> image15 [[texture(15)]],
                             sampler sampler12 [[sampler(12)]],
                             sampler sampler15 [[sampler(15)]]) {
    return float(push_data.buf_sizes[1]) + image12.sample(sampler12, float2(0.5)) + image15.sample(sampler15, float2(0.5));
}
vertex float4 binding_alternate(uint id [[vertex_id]],
                               constant float4 &constant_alias_7 [[buffer(3)]]) {
    return float4(float(id), 0, 0, 1) + constant_alias_7;
}
"""


def between(text, first, last):
    """Extract production definitions, failing visibly if they move/change."""
    if text.count(first) != 1 or text.count(last) != 1:
        raise AssertionError(f"Geometry.inc extraction markers changed: {first!r}, {last!r}")
    start = text.index(first)
    end = text.index(last, start)
    return text[start:end]


def apple_silicon():
    if sys.platform != "darwin":
        return False
    result = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], text=True,
                            capture_output=True, check=False)
    return result.returncode == 0 and result.stdout.strip() == "1"


def macos_26():
    version = platform.mac_ver()[0].split(".")
    return bool(version[0]) and int(version[0]) >= 26


@unittest.skipUnless(apple_silicon() and macos_26() and shutil.which("xcrun"),
                     "requires Apple Silicon, macOS 26 or later, and Xcode")
class MacBindingPlan(unittest.TestCase):
    def test_stage_owner_and_depth_fold_without_gpu(self):
        with tempfile.TemporaryDirectory(prefix="g3-own-cpu-") as folder:
            fixture = ROOT / "tests/shared_stage_owner.m"
            args = ["-fobjc-arc", "-fblocks", "-O2", "-I", IOS, fixture]
            subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-target", "arm64-apple-ios26.0",
                            "-fsyntax-only", *args], check=True, timeout=30)
            exe = Path(folder) / "test"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-macos26.0",
                            *args, "-framework", "Foundation", "-o", exe], check=True, timeout=30)
            subprocess.run([exe], check=True, timeout=15)

    def test_uniform_same_generation_and_padding_without_gpu(self):
        # Actual cache method; no game, driver cache, rendering or simulated FPS.
        with tempfile.TemporaryDirectory(prefix="g3-bind-cpu-") as folder:
            temp = Path(folder)
            source = (IOS / "Geometry.inc").read_text()
            method = between(source, "- (G3Range)uniform:", "- (BOOL)bindStage:")
            upload = between(source, "- (G3Range)payload:", "- (G3Range)stream:")
            (temp / "UniformMethod.inc").write_text(upload + method)
            fixture = ROOT / "tests/shared_uniform.m"
            args = ["-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror",
                    "-I", IOS, "-I", temp, fixture]
            subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-target", "arm64-apple-ios26.0",
                            "-fsyntax-only", *args], check=True, timeout=30)
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-macos26.0",
                            *args, "-framework", "Foundation", "-o", temp / "test"], check=True, timeout=30)
            subprocess.run([temp / "test"], check=True, timeout=15)

    def test_real_metal4_reflection_and_binding(self):
        with tempfile.TemporaryDirectory(prefix="g3-binding-") as folder:
            temp = Path(folder)
            source = (IOS / "Geometry.inc").read_text()
            address = between(source, "static uintptr_t g3Address(", "static uint64_t g3Word(")
            method = between(source, "static BOOL g3BindError(", "static MTLStencilDescriptor *g3Stencil(")
            (temp / "BindingStage.inc").write_text(address)
            upload = between(source, "- (G3Range)payload:", "- (G3Range)stream:")
            (temp / "BindingMethod.inc").write_text(upload + method)
            (temp / "fixture.metal").write_text(SHADER)

            def run(*args):
                result = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=90)
                if result.returncode:
                    raise AssertionError(f"Command failed: {args}\n{result.stdout}{result.stderr}")
                return result

            run("xcrun", "--sdk", "macosx", "metal", "-c", temp / "fixture.metal",
                "-o", temp / "fixture.air")
            run("xcrun", "--sdk", "macosx", "metallib", temp / "fixture.air",
                "-o", temp / "fixture.metallib")
            run("xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
                "-Wall", "-Wextra", "-Werror", "-I", IOS, "-I", temp,
                "-DG3_PLAY_ASPECT=1", HARNESS, "-framework", "Foundation", "-framework", "Metal",
                "-o", temp / "binding")
            result = subprocess.run([temp / "binding", temp / "fixture.metallib"],
                                    cwd=ROOT, text=True, capture_output=True, timeout=45)
            if result.returncode == 77:
                self.skipTest(result.stderr.strip() or "Metal 4 GPU unavailable")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for marker in ("PASS: real Metal 4 reflection", "PASS: live guest data",
                           "PASS: per-pass Metal argument block lifetime", "PASS: versioned uniform snapshots",
                           "PASS: texture and sampler registration", "PASS: pipeline plan cache",
                           "PASS: inactive alias metadata", "PASS: mapped buffer alias",
                           "PASS: direct and empty stage bindings",
                           "PASS: invalid resources rejected", "PASS: native wide texture and sampler slots"):
                self.assertIn(marker, result.stdout)
            print(result.stdout, end="")


if __name__ == "__main__":
    unittest.main()
