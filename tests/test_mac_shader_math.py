"""Compare strict Metal 4 math before and after the production MSL rewrite.

Set G3_SHADER_MATH_REAL_MSL to a local g3_40e31a6e2c3526e4_0 compute shader to
also test its actual code with synthetic inputs. That file and the compiled
libraries stay outside the repository; the test never runs the game.
"""
from pathlib import Path
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(IOS))
from bone_msl import bone_kernel, light_kernel, light_range_kernel
import shader_tuning
import supplement  # noqa: E402


SYNTHETIC = b"""\
#include <metal_stdlib>
using namespace metal;
template<typename T>
[[clang::optnone]] T spvFMul(T l, T r) { return fma(l, r, T(0)); }
template<typename T>
[[clang::optnone]] T spvFAdd(T l, T r) { return fma(T(1), l, r); }
template<typename T>
[[clang::optnone]] T spvFSub(T l, T r) { return fma(T(-1), r, l); }
kernel void g3_test_math(const device uint4 *input [[buffer(0)]],
                         device uint *output [[buffer(1)]],
                         uint i [[thread_position_in_grid]]) {
    float a=as_type<float>(input[i].x), b=as_type<float>(input[i].y);
    float c=as_type<float>(input[i].z);
    output[5*i+0]=as_type<uint>(spvFAdd(a,b));
    output[5*i+1]=as_type<uint>(spvFSub(a,b));
    output[5*i+2]=as_type<uint>(spvFMul(a,b));
    output[5*i+3]=as_type<uint>(spvFAdd(spvFMul(a,b),c));
    output[5*i+4]=as_type<uint>(fma(a,b,c));
}
"""


def supported_host():
    if sys.platform != "darwin" or platform.machine() != "arm64" or not shutil.which("xcrun"):
        return False
    version = platform.mac_ver()[0].split(".")[0]
    return bool(version) and int(version) >= 26


@unittest.skipUnless(supported_host(), "requires Apple Silicon, macOS 26+, and Xcode")
class MacShaderMath(unittest.TestCase):
    def run_command(self, args, timeout=180):
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            self.fail(f"Command failed: {args}\n{result.stdout}{result.stderr}")
        return result

    def check_pair(self, source, mode):
        optimized = supplement.final_msl(source)
        self.assertIn(b"[[clang::optnone]] ", source)
        self.assertNotIn(b"[[clang::optnone]] ", optimized)
        self.compare_libraries(source, optimized, mode)

    def compare_libraries(self, source, optimized, mode):
        self.assertNotEqual(source, optimized)
        with tempfile.TemporaryDirectory(prefix="g3-shader-math-") as folder:
            temp = Path(folder)
            libs = []
            for name, data in (("reference", source), ("optimized", optimized)):
                msl, air, lib = (temp / f"{name}.{suffix}" for suffix in ("metal", "air", "metallib"))
                msl.write_bytes(data)
                self.run_command(["xcrun", "--sdk", "macosx", "metal", "-target", "air64-apple-macos26.0",
                                  "-std=metal4.0", "-fno-fast-math", "-c", msl, "-o", air])
                self.run_command(["xcrun", "--sdk", "macosx", "metallib", air, "-o", lib])
                libs.append(lib)
            binary = temp / "shader-math"
            self.run_command(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-O2",
                              "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks", "-Wall",
                              "-Wextra", "-Werror", ROOT / "tests/mac_shader_math.m",
                              "-framework", "Foundation", "-framework", "Metal", "-o", binary])
            result = subprocess.run([binary, mode, *libs], cwd=ROOT, capture_output=True,
                                    text=True, timeout=120)
            if result.returncode == 77:
                self.skipTest(result.stderr.strip() or "Metal 4 GPU unavailable")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(f"PASS: {mode}", result.stdout)
            print(result.stdout, end="")

    def test_synthetic_gpu_math(self):
        self.check_pair(SYNTHETIC, "synthetic")

    def test_checked_bone_rows(self):
        for key, options in [("d0b03eeba10c6e6b", dict(motion=True)),
                             ("aed40011eb5259f3", dict(motion=False)),
                             ("a80c854a2e2637ea", dict(motion=False, shadow=True))]:
            with self.subTest(program=key):
                source = bone_kernel(**options).encode()
                optimized = shader_tuning.tune(source, f"clip_g3_{key}_0", ["skinning"])
                self.compare_libraries(source, optimized, "shadow" if options.get("shadow") else "bones")

    def test_checked_light_vectors(self):
        source = light_kernel().encode()
        optimized = shader_tuning.tune(source, "clip_g3_3ea8243d8634f5c0_0", ["lighting"])
        self.compare_libraries(source, optimized, "lights")

    def test_bounded_light_ranges(self):
        source = light_range_kernel()
        with patch.object(shader_tuning, "FALLOFF_GRAPHS", {shader_tuning.falloff_graph(source)}):
            optimized = shader_tuning.packed_lights(source, bounded=True)
        self.compare_libraries(source.encode(), optimized.encode(), "ranges")

    def test_saturated_light_cosine(self):
        # Mix arbitrary bit patterns with a dense sweep across the clamp.
        # The second scale has a nonzero endpoint to catch a hardcoded zero.
        source = """#include <metal_stdlib>
using namespace metal;
kernel void g3_test_math(const device uint4* input [[buffer(0)]],
                         device uint4* output [[buffer(1)]],
                         uint i [[thread_position_in_grid]]) {
    float x = (i & 1u) ? as_type<float>(input[i].x) : as_type<float>(0x3f7f0000u + (i >> 1));
            float _1 = fma(3.1415925, fast::clamp(x, 0.0, 1.0), 0.0);
            float _2 = fma(1.0, 1.0, precise::cos(6.2831855 * fract(abs(fma(_1, 0.15915494, 0.0)))));
    output[i] = uint4(as_type<uint>(_1), as_type<uint>(_2),
                      as_type<uint>(fma(_2, _2, x)), uint(x >= 1.0));
}
"""
        for scale in ("3.1415925", "2.75"):
            with self.subTest(scale=scale):
                original = source.replace("3.1415925", scale)
                optimized = shader_tuning.specialize_saturated_light(original)
                self.compare_libraries(original.encode(), optimized.encode(), "falloff")

    def test_local_compute_shader(self):
        path = os.environ.get("G3_SHADER_MATH_REAL_MSL")
        if not path:
            self.skipTest("set G3_SHADER_MATH_REAL_MSL to the local volume compute MSL")
        self.check_pair(Path(path).read_bytes(), "volume")


if __name__ == "__main__":
    unittest.main()
