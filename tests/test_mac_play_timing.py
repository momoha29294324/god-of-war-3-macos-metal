# SPDX-License-Identifier: GPL-2.0-or-later
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
IOS = TESTS.parent / "packaging/ios"
sys.path.insert(0, str(IOS))
import mac_play_timing as timing


class MacPlayTiming(unittest.TestCase):
    def test_limits_movie_fixed_steps_and_elapsed_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "clock"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I", IOS,
                            TESTS / "mac_play_timing.c", "-o", binary], check=True)
            subprocess.run([binary], check=True)

    def test_only_bind_the_reviewed_guest_function(self):
        body = f"\nL_{timing.LABEL}:\n    use_step();"
        source = f"void f_{timing.ENTRY}(BbCpu *c) {{" + body + "\n}\n"
        with self.assertRaises(ValueError):
            timing.bind_clock(source)
        with patch.object(timing, "BODY_SHA256", hashlib.sha256(body.encode()).hexdigest()):
            bound = timing.bind_clock(source)
            self.assertEqual(bound.count(timing.STEP), 1)
            self.assertLess(bound.index(timing.STEP), bound.index("use_step"))
            for invalid in ("", source + source, bound, source.replace("use_step", "changed")):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    timing.bind_clock(invalid)
