# SPDX-License-Identifier: GPL-2.0-or-later
import pathlib
import sys
import unittest

IOS = pathlib.Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
from build import info


class LaunchOrientation(unittest.TestCase):
    def test_play_and_preview_launch_landscape_only_on_iphone(self):
        for play in (False, True):
            with self.subTest(play=play):
                metadata = info(play=play)
                phone = metadata["UISupportedInterfaceOrientations"]
                tablet = metadata["UISupportedInterfaceOrientations~ipad"]
                self.assertEqual(phone, ["UIInterfaceOrientationLandscapeRight",
                                         "UIInterfaceOrientationLandscapeLeft"])
                self.assertEqual(tablet, ["UIInterfaceOrientationPortrait",
                                          "UIInterfaceOrientationLandscapeLeft",
                                          "UIInterfaceOrientationLandscapeRight"])

    def test_landscape_policy_is_shared_by_root_app_scene_and_covers(self):
        app = (IOS / "App.m").read_text()
        guard = (IOS / "LaunchOrientation.h").read_text()
        self.assertEqual(app.count("return g3SceneOrientations("), 3)
        self.assertIn("supportedInterfaceOrientationsForWindowScene:", app)
        self.assertIn("supportedInterfaceOrientationsForWindow:", app)
        self.assertNotIn("requestGeometryUpdateWithPreferences:", app)
        self.assertIn("resetTouchControls];", app.split("didUpdateEffectiveGeometry:", 1)[1])
        self.assertIn("UIUserInterfaceIdiomPhone", guard)
        self.assertIn("horizontalSizeClass == UIUserInterfaceSizeClassRegular &&", guard)
        self.assertIn("verticalSizeClass == UIUserInterfaceSizeClassRegular", guard)
        self.assertIn("? UIInterfaceOrientationMaskLandscape :", guard)
        self.assertIn("UIInterfaceOrientationMaskPortrait | UIInterfaceOrientationMaskLandscape", guard)
