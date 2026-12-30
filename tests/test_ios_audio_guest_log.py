# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


@unittest.skipUnless(sys.platform == "darwin", "Darwin stdio streams")
class GuestAudioLog(unittest.TestCase):
    def test_numeric_host_cadence_only_when_opted_in(self):
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            host = scratch / "host"
            subprocess.run([
                "cc", "-std=gnu11", "-DG3_MOBILE_TEST", "-DGOW3_HOST_COMPONENT_TEST", "-I", root, "-Wall", "-Wextra", "-Werror",
                "-fsanitize=address,undefined", root / "tests/ios_audio_guest_log.c",
                root / "packaging/ios/MobileLog.c", "-o", host,
            ], check=True)
            for flag in ("unset", "0", "1"):
                docs = scratch / flag
                docs.mkdir()
                subprocess.run([host, docs, flag], check=True, timeout=10)
                log = (docs / "log.txt").read_text()
                if flag == "1":
                    self.assertEqual(log.count("audio-guest-stats "), 1, log)
                    self.assertRegex(log, r"audio-guest-stats port=0 buffers=2 expected=937 maxGapMs=\d+\.\d\d minQueuedBytes=2048 starved=0\n")
                else:
                    self.assertNotIn("audio-guest-stats", log)
                for forbidden in ("buffers=777", "buffers=779", "buffers=780", "778 buffers", "/private", "user text"):
                    self.assertNotIn(forbidden, log)
