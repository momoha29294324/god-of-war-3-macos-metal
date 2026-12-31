# SPDX-License-Identifier: GPL-2.0-or-later
"""Check admission of the Play tiler and compare a real shared Metal texture."""
import hashlib
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

IOS = Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
import play_texture_trace as trace


class TextureTrace(unittest.TestCase):
    def test_only_known_tiler_is_observed(self):
        body = f"void f_{trace.ENTRY}(BbCpu *c) {{" + "\n    original(c);\n}"
        with patch.object(trace, "SHA256", hashlib.sha256(body.encode()).hexdigest()):
            for invalid in ("", body + body, body.replace("original", "changed"), body[:-1]):
                with self.assertRaises(ValueError):
                    trace.bind(invalid)
            observed = trace.bind(body)
            self.assertEqual(observed.count("g3TraceTiler(c->r);"), 1)
            self.assertTrue(observed.endswith("original(c);\n}"))
            with self.assertRaises(ValueError):
                trace.bind(observed)

    @unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon Metal")
    def test_reference_and_report(self):
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / "texture-trace"
            tile = Path(work) / "tile.o"
            subprocess.run(["xcrun", "-sdk", "macosx", "clang++", "-std=c++17", "-c",
                            IOS / "TileLayout.mm", "-o", tile], check=True)
            subprocess.run([
                "xcrun", "-sdk", "macosx", "clang", "-fobjc-arc", "-fblocks", "-Wall", "-Werror", "-I", IOS,
                Path(__file__).with_name("ios_texture_trace.m"), IOS / "TextureCapture.m", IOS / "TextureTrace.c",
                tile, "-lc++", "-framework", "Foundation", "-framework", "Metal", "-lz", "-o", binary,
            ], check=True)
            subprocess.run([binary, Path(work) / "trace.json"], check=True, timeout=30)
