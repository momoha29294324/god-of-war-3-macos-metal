# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the optional Metal 4 paths against the current renderer without game data."""
from pathlib import Path
import platform
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
sys.path.insert(0, str(IOS))
from air_native_gaia_link import replace_compile
from air_native_gaia_run import title_aux_routes


class NativeIntegration(unittest.TestCase):
    def test_only_verified_title_dimensions_count(self):
        scene = hex(1680 | (720 << 16))
        lines = [f"AIR_NATIVE_TITLE_PS_AUX route={i} scene={scene} logical={scene} verified=1"
                 for i in (1, 2, 3)]
        self.assertEqual(title_aux_routes("\n".join(lines)), {1, 2, 3})
        self.assertEqual(title_aux_routes("\n".join([lines[0]] * 3)), {1})
        for wrong in ("logical=0", "verified=0", "route=4"):
            key = wrong.split("=")[0]
            bad = " ".join(wrong if word.startswith(key + "=") else word for word in lines[0].split())
            self.assertFalse(title_aux_routes(bad))

    def test_current_headers_override_the_donor(self):
        old = ["clang", "-I/old/packaging/ios", "-include", "/old/Screen.h", "-c", "old.m", "-o", "old.o"]
        cmd = replace_compile(old, "new.m", "new.o", ["-DTEST"])
        self.assertEqual(cmd[cmd.index("-include")+1], str(IOS / "Screen.h"))
        self.assertLess(cmd.index("-I"+str(IOS)), cmd.index("-I/old/packaging/ios"))
        self.assertEqual(cmd[-4:], ["-c", "new.m", "-o", "new.o"])
        with self.assertRaises(ValueError):
            replace_compile(old[:-1], "new.m", "new.o", [])

    @unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "Apple Silicon required")
    def test_native_renderer_profiles(self):
        for w, h, options in (
            (1280, 960, ["NATIVE_VERTPLUS_COMPOSITE", "NATIVE_WORLD_ROLES"]),
            (1680, 720, ["NATIVE_DUAL_PADDED_PROOF", "NATIVE_UI_BINDINGS", "GLYPH_ROI", "GLYPH_PS_ABI"]),
            (1680, 720, ["NATIVE_DUAL_PADDED_PROOF", "NATIVE_UI_BINDINGS", "NATIVE_HORPLUS_SPOTS"]),
        ):
            with self.subTest(width=w, options=options):
                flags = ["NATIVE_STOCK_FLOW", "NATIVE_UI_TRACE", "CAPTURE_FIT43",
                         "GAIA_HEADLESS", "CHECKPOINT_READ", *options]
                subprocess.run([
                    "xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-macos26.0",
                    "-fobjc-arc", "-fblocks", "-DGOW3_IOS_PLAY=1", "-I", IOS, "-fsyntax-only",
                    f"-DG3_AIR_WIDE_WIDTH={w}", f"-DG3_AIR_WIDE_HEIGHT={h}",
                    *(f"-DG3_AIR_{key}=1" for key in flags),
                    IOS / "Screen.m", IOS / "MetalReplay.m", ROOT / "tests/ios_play.m",
                ], check=True, timeout=60)
