"""Test ordered ZPASS snapshots with a real Mac Metal 4 visibility buffer."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
SHADER = r"""
#include <metal_stdlib>
using namespace metal;
vertex float4 vis_vertex(uint id [[vertex_id]]) {
    const float2 pos[6] = {float2(-1,-1), float2(3,-1), float2(-1,3),
                           float2(2,-1), float2(3,-1), float2(2,1)};
    return float4(pos[id],0,1);
}
fragment half4 vis_fragment() { return half4(1); }
"""


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                     "native Apple Silicon required")
class MacVisibility(unittest.TestCase):
    def test_ordered_snapshots_and_real_metal4_counts(self):
        with tempfile.TemporaryDirectory(prefix="g3-mac-visibility-") as tmp:
            tmp = Path(tmp)
            shader, air = tmp / "visibility.metal", tmp / "visibility.air"
            library, binary = tmp / "visibility.metallib", tmp / "visibility"
            shader.write_text(SHADER)
            subprocess.run(["xcrun", "--sdk", "macosx", "metal", "-c", shader, "-o", air],
                           check=True, timeout=60)
            subprocess.run(["xcrun", "--sdk", "macosx", "metallib", air, "-o", library],
                           check=True, timeout=60)
            subprocess.run([
                "xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
                "-Wall", "-Wextra", "-Werror", "-I", IOS,
                ROOT / "tests/mac_visibility.m", IOS / "Timeline.m",
                "-framework", "Foundation", "-framework", "Metal", "-o", binary,
            ], check=True, timeout=60)
            result = subprocess.run([binary, library], text=True, capture_output=True, timeout=30)
            if result.returncode == 77:
                self.skipTest(result.stderr.strip() or "Metal 4 device unavailable")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS: Metal 4 visibility snapshots", result.stdout)


if __name__ == "__main__":
    unittest.main()
