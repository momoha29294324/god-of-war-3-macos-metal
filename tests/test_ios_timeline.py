"""Exercise the iOS replay timeline with a real Apple Silicon Metal 4 queue.

The test shader is compiled offline into a temporary metallib. No game data or
runtime shader conversion is involved. An iPhone SDK syntax check is separate
from the Mac execution; it is not a substitute for an iOS device test.
"""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
SOURCE = ROOT / "tests/ios_timeline.m"
SOURCES = [SOURCE, IOS / "Timeline.m", IOS / "MetalReplay.m"]
SHADER = r"""
#include <metal_stdlib>
using namespace metal;
kernel void timeline_copy(const device uint *src [[buffer(0)]],
                          device uint *dst [[buffer(1)]],
                          uint i [[thread_position_in_grid]]) {
    dst[i] = src[i];
}

struct PostVertex {
    float4 position [[position]];
    uint2 value [[flat]];
};
uint2 post_digest(device const uint *b0, device const uint *b1,
                  device const uint *b2, device const uint *b25,
                  device const uint *b3) {
    uint a=b0[0], b=b1[0], c=b2[1], d=b25[0], e=b3[0];
    return uint2(a+3*b+5*c+7*d+11*e,
                 (13*a)^(17*b)^(19*c)^(23*d)^(29*e));
}
vertex PostVertex timeline_post_vertex(uint vertexID [[vertex_id]],
    device const uint *b0 [[buffer(0)]], device const uint *b1 [[buffer(1)]],
    device const uint *b2 [[buffer(2)]], device const uint *b25 [[buffer(25)]],
    device const uint *b3 [[buffer(3)]]) {
    const float2 positions[] = {float2(-1,-1),float2(3,-1),float2(-1,3)};
    return {float4(positions[vertexID],0,1),post_digest(b0,b1,b2,b25,b3)};
}
fragment uint4 timeline_post_fragment(PostVertex in [[stage_in]],
    device const uint *b0 [[buffer(0)]], device const uint *b1 [[buffer(1)]],
    device const uint *b2 [[buffer(2)]], device const uint *b25 [[buffer(25)]],
    device const uint *b3 [[buffer(3)]]) {
    return uint4(in.value,post_digest(b0,b1,b2,b25,b3));
}
"""


@unittest.skipUnless(sys.platform == "darwin", "Apple toolchain required")
class IosTimeline(unittest.TestCase):
    def test_iphone_sdk_syntax(self):
        subprocess.run([
            "xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64",
            "-miphoneos-version-min=26.0", "-fobjc-arc", "-fblocks",
            "-Wall", "-Wextra", "-Werror", "-I", IOS, "-fsyntax-only",
            *SOURCES,
        ], check=True, timeout=60)

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_real_metal4_queue(self):
        self.run_metal4()

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_real_metal4_post_arguments(self):
        self.run_metal4("post")

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_real_metal4_double_gate(self):
        self.run_metal4("double-gate")

    def run_metal4(self, mode=None):
        with tempfile.TemporaryDirectory(prefix="g3-timeline-") as tmp:
            tmp = Path(tmp)
            shader, air = tmp / "copy.metal", tmp / "copy.air"
            library, binary = tmp / "copy.metallib", tmp / "timeline"
            shader.write_text(SHADER)
            subprocess.run([
                "xcrun", "--sdk", "macosx", "metal", "-c", shader, "-o", air,
            ], check=True, timeout=60)
            subprocess.run([
                "xcrun", "--sdk", "macosx", "metallib", air, "-o", library,
            ], check=True, timeout=60)
            subprocess.run([
                "xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
                "-Wall", "-Wextra", "-Werror", "-I", IOS, *SOURCES,
                "-framework", "Foundation", "-framework", "Metal", "-o", binary,
            ], check=True, timeout=60)
            command = [binary, library]
            if mode:
                command.append(mode)
            if not mode:
                batched = subprocess.run(command, env=dict(os.environ, G3_BATCH_QUERY_POST="1"),
                                         text=True, capture_output=True, timeout=45)
                if batched.returncode != 77:
                    self.assertEqual(batched.returncode, 0, batched.stdout + batched.stderr)
                    self.assertIn("bounded group crossing", batched.stdout)
            result = subprocess.run(command, text=True, capture_output=True, timeout=45)
            if result.returncode == 77:
                self.skipTest(result.stderr.strip() or "Metal 4 device unavailable")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            expected = {"post": "PASS: Metal 4 post arguments",
                        "double-gate": "PASS: Metal 4 double gate"}.get(
                            mode, "PASS: Metal 4 timeline and replay")
            self.assertIn(expected, result.stdout)
            print(result.stdout, end="")
            if result.stderr:
                print(result.stderr, end="", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
