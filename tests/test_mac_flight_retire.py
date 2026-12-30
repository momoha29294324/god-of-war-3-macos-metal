"""Metal 4 queue-gated Replay retirement. Both scheduling modes; no game."""
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64", "Apple Silicon")
class FlightRetirement(unittest.TestCase):
    def test_timeline_gated_failure_and_reclamation(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "timeline-retire"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=26.0",
                            "-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror", "-DG3_TIMELINE_ONLY", "-I", IOS,
                            ROOT / "tests/mac_flight_retire.m", IOS / "Timeline.m",
                            "-framework", "Metal", "-framework", "Foundation", "-o", binary], check=True, timeout=45)
            result = subprocess.run([binary], env=dict(os.environ, MTL_DEBUG_LAYER="1"), timeout=20)
            if result.returncode == 77:
                self.skipTest("requires Metal 4")
            self.assertEqual(result.returncode, 0)

    def test_gated_generation_lifetime(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "retire"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=26.0",
                            "-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror", "-DG3_RECORD_TEST", "-I", IOS,
                            ROOT / "tests/mac_flight_retire.m", IOS / "MetalReplay.m", IOS / "Timeline.m",
                            "-framework", "Metal", "-framework", "Foundation", "-o", binary], check=True, timeout=45)
            for mode in ("0", "1"):
                result = subprocess.run([binary, mode], env=dict(os.environ, DM_NVN_ENC_THREAD=mode,
                                        DM_NVN_SUB_MERGE=mode, MTL_DEBUG_LAYER="1"), timeout=25)
                if result.returncode == 77:
                    self.skipTest("requires Metal 4")
                self.assertEqual(result.returncode, 0)
