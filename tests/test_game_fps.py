# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent


class GameFPS(unittest.TestCase):
    def run_source(self, name, *flags):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder) / "check"
            subprocess.run(["cc", *flags, TESTS / name, "-o", binary], check=True)
            subprocess.run([binary], check=True, timeout=15)

    def test_drawn_slot_and_time_accounting(self):
        self.run_source("ios_game_fps.c", "-std=c11")

    def test_mobile_display_callbacks_and_independent_game_rate(self):
        self.run_source("ios_display_fps.c", "-std=c11", "-Wall", "-Wextra", "-Werror")

    def test_mobile_display_wiring(self):
        root = TESTS.parent / "packaging/ios"
        screen = (root / "Screen.m").read_text()
        app = (root / "App.m").read_text()
        self.assertIn("addPresentedHandler:", screen)
        self.assertIn("recordHUDPresent:shown.presentedTime ticket:hud", screen)
        self.assertIn("setFPSHUDVisible:visible", app)
        self.assertIn("g3DisplayFPSReset(&_hudDisplayFPS,true)", screen)
        self.assertIn("BOOL track=visible;", screen)
        hud = (root / "PerformanceHUD_iOS.h").read_text()
        self.assertIn("frame.displayFPS", hud)
        self.assertIn("frame.size", hud)
        self.assertIn("frame.drawableSize", hud)
        self.assertNotIn("g3GameFPS", hud)
        self.assertIn("g3DisplayFPSRecordDrawable(&_hudDisplayFPS", screen)
        self.assertIn("g3VideoOutSize((uint32_t)target.width,(uint32_t)target.height)", screen)
        self.assertIn("[_fpsHUD layoutInPad:_pad]", app)

    @unittest.skipUnless(sys.platform == "darwin", "AppKit only")
    def test_native_label_lifecycle(self):
        self.run_source("ios_fps_hud.m", "-fobjc-arc", "-fblocks",
                        "-framework", "AppKit", "-framework", "QuartzCore")

    def test_ios_default_and_toggle(self):
        path = TESTS.parent / "packaging/ios/Settings.bundle/Root.plist"
        with path.open("rb") as f:
            spec, = plistlib.load(f)["PreferenceSpecifiers"]
        self.assertEqual(spec["Type"], "PSToggleSwitchSpecifier")
        self.assertEqual(spec["Key"], "ShowGameFPS")
        self.assertIs(spec["DefaultValue"], True)
