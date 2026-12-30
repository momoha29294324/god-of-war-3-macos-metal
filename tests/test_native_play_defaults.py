# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class NativePlayDefaults(unittest.TestCase):
    def test_uniform_defaults_and_overrides(self):
        src = Path(__file__).resolve().with_name("shared_render_options.c")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "shared-render-options"
            for expected, mode in ((0, []), (1, ["-DGOW3_IOS_PLAY=1"]),
                                   (0, ["-DGOW3_IOS_PLAY=1", "-DG3_IOS_FIRST_BATTLE=1"])):
                with self.subTest(mode=mode):
                    subprocess.run([os.environ.get("CC", "cc"), "-Wall", "-Wextra", "-Werror",
                                    "-std=gnu11", "-I", src.parents[1] / "packaging/ios",
                                    *mode, f"-DEXPECT_PLAY={expected}", src, "-o", exe], check=True)
                    subprocess.run([exe], check=True)

    def test_defaults_and_launch_overrides(self):
        src = Path(__file__).resolve().with_name("native_play_defaults.c")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "native-play-defaults"
            subprocess.run([os.environ.get("CC", "cc"), "-Wall", "-Wextra", "-Werror",
                            "-std=c11", "-I", src.parents[1] / "packaging/ios",
                            src, "-o", exe], check=True)
            subprocess.run([exe], check=True)
            for threshold in ("0", "64", "128", "256"):
                with self.subTest(threshold=threshold):
                    subprocess.run([exe, threshold], check=True)
