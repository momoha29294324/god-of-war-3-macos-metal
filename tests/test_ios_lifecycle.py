# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import os
import platform
import subprocess
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent


@unittest.skipUnless(sys.platform == "darwin", "Darwin thread and clock primitives")
class MobileLifecycle(unittest.TestCase):
    def test_pause_resume_and_persistent_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            executable = work / "check"
            ios = TESTS.parent / "packaging/ios"
            subprocess.run(["cc", "-std=gnu11", "-DG3_MOBILE_TEST", "-Wall", "-Wextra", "-Werror",
                            TESTS / "ios_lifecycle.c", ios / "MobileLifecycle.c",
                            ios / "MobileLog.c", "-o", executable], check=True)
            doc = work / "Documents"
            doc.mkdir()
            log = doc / "log.txt"
            log.write_text("last session marker\n")
            subprocess.run([executable, doc], check=True, timeout=10)
            entries = log.read_text()
            self.assertEqual((doc / "log.prev.txt").read_text(), "last session marker\n")
            self.assertEqual(entries.count("first-presented-frame"), 2)
            self.assertEqual(entries.count("metal-drained"), 2)
            self.assertIn("sanitized line line line line\n", entries)
            subprocess.run([executable, doc], check=True, timeout=10)
            self.assertEqual((doc / "log.prev.txt").read_text(), entries)
            session = work / "long-session"
            session.mkdir()
            current, previous = session / "log.txt", session / "log.prev.txt"
            subprocess.run([executable, session], check=True, timeout=10)
            self.assertFalse(previous.exists())
            full = current.read_text()
            self.assertGreater(len(full), 2 * 256 * 1024)
            self.assertEqual(full.count("first-presented-frame"), 2)
            self.assertEqual([int(s.split()[2]) for s in full.splitlines() if " sample " in s], list(range(1800)))
            self.assertTrue(full.endswith("last-entry\n"))
            subprocess.run([executable, session], check=True, timeout=10)
            self.assertEqual(previous.read_text(), full)
            self.assertEqual(current.read_text().count("last-entry"), 1)

    @unittest.skipUnless(platform.machine() == "arm64", "native Apple Silicon required")
    def test_one_physical_metal4_batch_and_pause(self):
        with tempfile.TemporaryDirectory() as tmp:
            executable = Path(tmp) / "gpu"
            ios = TESTS.parent / "packaging/ios"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64",
                            "-mmacosx-version-min=26.0", "-fobjc-arc", "-fblocks",
                            "-DG3_MOBILE_TEST", "-Wall", "-Wextra", "-Werror",
                            TESTS / "metal4_commit_gate.m", ios / "MobileLifecycle.c",
                            ios / "MobileLog.c", "-framework", "Foundation", "-framework", "Metal",
                            "-o", executable], check=True, timeout=45)
            result = subprocess.run([executable], text=True, capture_output=True, timeout=15,
                                    env=dict(os.environ, MTL_DEBUG_LAYER="1"))
            if result.returncode == 77:
                self.skipTest("requires a Metal 4 device")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("two real Metal 4 commands / one physical ticket", result.stdout)
