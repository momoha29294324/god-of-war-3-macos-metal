# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the common load policy and private BGRA readback on real Apple GPU."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "requires Apple Silicon")
class CommonSurfaceMetal(unittest.TestCase):
    def test_full_and_partial_private_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "common-surface"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                            "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
                            "-Wall", "-Wextra", "-Werror", "-I", ROOT / "packaging/ios",
                            ROOT / "tests/common_surface_metal.m", "-framework", "Foundation",
                            "-framework", "Metal", "-o", binary], check=True, timeout=60)
            result = subprocess.run([binary], capture_output=True, text=True, timeout=40)
            if result.returncode == 77:
                self.skipTest("requires Metal 4")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("exact shared direct and private staged BGRA", result.stdout)
            print(result.stdout, end="")
