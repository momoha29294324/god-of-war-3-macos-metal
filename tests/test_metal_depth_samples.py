# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare production depth-only and depth/stencil kernels on Apple Silicon."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging" / "ios"


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "requires Apple Silicon")
class MetalDepthSamples(unittest.TestCase):
    def test_both_depth_resolve_variants(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            objects = []
            for name in ("Display", "Video", "DepthOnly"):
                air = out / (name + ".air")
                subprocess.run(["xcrun", "--sdk", "macosx", "metal", "-std=metal4.0",
                                "-c", IOS / (name + ".metal"), "-o", air], check=True, timeout=30)
                objects.append(air)
            lib, fixture = out / "depth.metallib", out / "fixture"
            subprocess.run(["xcrun", "--sdk", "macosx", "metallib", *objects, "-o", lib],
                           check=True, timeout=30)
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-fblocks",
                            "-Wall", "-Wextra", "-Werror", "-I", IOS, ROOT / "tests/metal_depth_samples.m",
                            "-framework", "Foundation", "-framework", "Metal", "-o", fixture],
                           check=True, timeout=30)
            result = subprocess.run([fixture, lib], capture_output=True, text=True, timeout=20)
            if result.returncode == 77:
                self.skipTest("requires Metal 4")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS real 1x depth/stencil", result.stdout)
            self.assertIn("PASS real 2x depth/stencil", result.stdout)
            print(result.stdout, end="")
