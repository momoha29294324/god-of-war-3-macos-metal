#!/usr/bin/env python3
"""Metal 4 benchmark readback correctness on Apple Silicon; no game is run."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def supported():
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        return False
    result = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True)
    return result.returncode == 0 and result.stdout.strip() == "1"


@unittest.skipUnless(supported(), "requires Apple Silicon and Xcode")
class MacPixelCompare(unittest.TestCase):
    def test_buffer_and_fallback(self):
        with tempfile.TemporaryDirectory(prefix="g3-pixels-") as folder:
            binary = Path(folder) / "pixel-test"
            command = ["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=26.0",
                       "-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror",
                       "-I", ROOT / "packaging/ios", ROOT / "tests/mac_pixel_compare.m",
                       "-framework", "Foundation", "-framework", "Metal", "-o", binary]
            build = subprocess.run(command, text=True, capture_output=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
            result = subprocess.run([binary], text=True, capture_output=True, timeout=30)
            if result.returncode == 77:
                self.skipTest(result.stderr.strip())
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for marker in ("PASS: normal texture", "PASS: benchmark ring", "PASS: GPU and pixel comparison",
                           "PASS: padded and mixed paths", "PASS: resize"):
                self.assertIn(marker, result.stdout)
            print(result.stdout, end="")


if __name__ == "__main__":
    unittest.main()
