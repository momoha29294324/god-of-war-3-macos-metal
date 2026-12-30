# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

IOS = Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
import aot
import surface_layout as layout


class SurfaceLayout(unittest.TestCase):
    def test_modes(self):
        key = "G3_AOT_SURFACE_CACHE"
        self.assertEqual(aot.aot_options(True, {})[key], "0")
        for mode in ("verify", "1"):
            self.assertEqual(aot.aot_options(True, {key: mode})[key], mode)
        for play, mode in ((False, "1"), (True, "auto"), (True, "")):
            with self.assertRaises(ValueError):
                aot.aot_options(play, {key: mode})

    def test_binding_checks_both_inputs_and_preserves_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            caller, helper = files = [root / name for name in layout.PINS]
            caller.write_text(layout.ENTRY + "\n" + layout.PATH + " }\n}\n")
            helper.write_text("fixture")
            pins = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
            with patch.object(layout, "PINS", pins):
                for mode, flag in (("verify", 1), ("1", 0)):
                    bound, unchanged = layout.bind_sources(files, root / "work", mode)
                    text = bound.read_text()
                    self.assertEqual(unchanged, helper)
                    self.assertEqual(text.count(layout.ENTRY), 1)
                    self.assertIn("*qualified = 1;", text)
                    self.assertIn(f"g3Layout(c, {flag});", text)
                for p in files:
                    raw = p.read_bytes()
                    p.write_bytes(raw + b" ")
                    with self.assertRaisesRegex(ValueError, "Unqualified"):
                        layout.bind_sources(files, root / "work", "1")
                    p.write_bytes(raw)

    @unittest.skipUnless(shutil.which("cc"), "C compiler required")
    def test_registers_writes_and_collisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "layout"
            subprocess.run(["cc", "-std=c11", "-O3", "-Wall", "-Wextra", "-Werror",
                            "-I", IOS, Path(__file__).with_name("ios_surface_layout.c"),
                            "-o", binary], check=True)
            subprocess.run([binary], check=True, timeout=10)
