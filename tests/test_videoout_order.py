"""Portable game-slot ordering fixture (no graphics device or game needed)."""
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest


class VideoOutOrder(unittest.TestCase):
    def test_game_slot_ledger(self):
        self.run_ledger("videoout_order.c")

    def test_explicit_guest_writer_prefix(self):
        self.run_ledger("videoout_producer.c")

    def run_ledger(self, filename):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "videoout-order"
            src = Path(__file__).resolve().with_name(filename)
            subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall",
                            "-Wextra", "-Werror", str(src), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    @unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                         "Apple Silicon Metal 4 required")
    def test_real_writer_read_pins(self):
        src = Path(__file__).resolve().with_name("videoout_producer_metal.m")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "videoout-producer-metal"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-macos26.0",
                            "-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror", "-I",
                            src.parents[1] / "packaging/ios", src, "-framework", "Foundation",
                            "-framework", "Metal", "-o", binary], check=True, timeout=60)
            r = subprocess.run([binary], text=True, capture_output=True, timeout=20,
                               env=dict(os.environ, MTL_DEBUG_LAYER="1"))
            if r.returncode == 77:
                self.skipTest("Metal 4 device unavailable")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("PASS same-queue", r.stdout)
            self.assertIn("PASS cross-queue", r.stdout)
            self.assertIn("PASS consumer-first gate", r.stdout)
            print(r.stdout, end="")
