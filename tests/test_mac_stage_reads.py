#!/usr/bin/env python3
"""Apple Silicon tests of layout compilation, guest reads and vertex bounds, without a game."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
HARNESS = ROOT / "tests/mac_stage_reads.m"


def apple_silicon():
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        return False
    proc = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True)
    return proc.returncode == 0 and proc.stdout.strip() == "1"


def extract(source):
    start, end = "static uintptr_t g3Address(", "static MTLVertexFormat g3VertexFormat"
    if source.count(start) != 1 or source.count(end) != 1:
        raise AssertionError("Geometry.inc layout extraction markers changed")
    return source[source.index(start):source.index(end)]


@unittest.skipUnless(apple_silicon(), "requires Apple Silicon and the macOS compiler")
class MacStageReads(unittest.TestCase):
    def test_real_stage_layout_and_last_vertex(self):
        with tempfile.TemporaryDirectory(prefix="g3-stage-reads-") as tmp:
            folder = Path(tmp)
            (folder / "StageLayout.inc").write_text(extract((IOS / "Geometry.inc").read_text()))
            program = folder / "stage-reads"
            command = ["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-fobjc-arc",
                       "-Wall", "-Wextra", "-Werror", "-I", IOS, "-I", folder, HARNESS,
                       "-framework", "Foundation", "-o", program]
            # Also compile the same production parser and index bounds for the real
            # iphoneos triple. Execution below is the Mini CPU, not a phone result.
            subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-target",
                            "arm64-apple-ios26.0", "-fobjc-arc", "-Wall", "-Wextra", "-Werror",
                            "-I", IOS, "-I", folder, "-fsyntax-only", HARNESS],
                           cwd=ROOT, check=True, timeout=60)
            compiled = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=60)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            result = subprocess.run([program], cwd=ROOT, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for marker in ("PASS: contiguous descriptors", "PASS: boundaries and inline descriptors",
                           "PASS: attributes", "PASS: invalid and unmapped", "PASS: fresh guest data",
                           "PASS: vertex bounds"):
                self.assertIn(marker, result.stdout)


if __name__ == "__main__":
    unittest.main()
