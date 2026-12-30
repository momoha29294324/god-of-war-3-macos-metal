"""Check the production Mac surface map and its texture ownership."""
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                     "native Apple Silicon is required")
class MacSurfaceMap(unittest.TestCase):
    def test_surface_map(self):
        with tempfile.TemporaryDirectory(prefix="g3-surface-map-") as tmp:
            binary = Path(tmp) / "surface-map"
            subprocess.run([
                "xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                "-mmacosx-version-min=26.0", "-O2", "-fobjc-arc", "-fblocks",
                "-Wall", "-Wextra", "-Werror", "-I", ROOT / "packaging/ios",
                ROOT / "tests/mac_surface_map.m", "-framework", "Foundation",
                "-framework", "Metal", "-o", binary,
            ], check=True, timeout=60)
            result = subprocess.run([binary], text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PASS: Mac surface map", result.stdout)
            print(result.stdout, end="")


if __name__ == "__main__":
    unittest.main()
