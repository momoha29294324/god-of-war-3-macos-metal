# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent


class PadRumble(unittest.TestCase):
    def test_motor_reports_and_device_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            check = Path(tmp) / "rumble"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                            TESTS / "ios_pad_rumble.c", "-lm", "-o", check], check=True)
            subprocess.run([check], check=True)

    @unittest.skipUnless(sys.platform == "darwin", "requires the Apple SDKs")
    def test_controls_build_with_uikit(self):
        subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-target", "arm64-apple-ios26.0",
                        "-fsyntax-only", "-fobjc-arc", "-fblocks", "-DGOW3_IOS_PLAY=1",
                        TESTS / "ios_launcher_controls.m"], check=True)

    @unittest.skipUnless(sys.platform == "darwin", "requires the Apple SDKs")
    def test_play_controller_on_both_hosts(self):
        for sdk, platform in (("iphoneos", "ios"), ("macosx", "macos")):
            with self.subTest(sdk=sdk):
                subprocess.run(["xcrun", "--sdk", sdk, "clang", "-target", f"arm64-apple-{platform}26.0",
                                "-fsyntax-only", "-fobjc-arc", "-fblocks", "-DGOW3_IOS_PLAY=1",
                                "-Wall", "-Wextra", "-Werror", TESTS.parent / "packaging/ios/Controller.m"],
                               check=True)
