# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise exact incomplete-list counts and the production PSO reflection gate on Metal 4."""
import os
import platform
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "requires Apple Silicon Metal 4")
class IncompleteList(unittest.TestCase):
    def test_written_resources_reject_and_partial_primitives_do_not_rasterize(self):
        with tempfile.TemporaryDirectory(prefix="g3-incomplete-list-") as tmp:
            binary = Path(tmp) / "fixture"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-macos26",
                            "-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function",
                            "-I", ROOT / "packaging/ios", ROOT / "tests/ios_incomplete_list.m",
                            "-framework", "Foundation", "-framework", "Metal", "-o", binary],
                           check=True, timeout=30)
            result = subprocess.run([binary], capture_output=True, text=True, timeout=20,
                                    env={**os.environ, "MTL_DEBUG_LAYER": "1"})
            print(result.stdout, end="")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            for item in ("nil and writable reject, read-only accepts",
                         "vertices=1 exact pixel changes=0/192", "vertices=2 exact pixel changes=0/192",
                         "vertices=3 exact pixel changes=192/192"):
                self.assertIn(item, result.stdout)


if __name__ == "__main__":
    unittest.main()
