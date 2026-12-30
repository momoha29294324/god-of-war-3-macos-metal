# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import os
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform=="darwin" and platform.machine()=="arm64","Apple Silicon")
class TextureUsageUpgrade(unittest.TestCase):
    def test_real_private_array_exact_upgrade(self):
        with tempfile.TemporaryDirectory(prefix="g3-usage-upgrade-") as tmp:
            fixture=Path(tmp)/"upgrade"
            subprocess.run(["xcrun","--sdk","macosx","clang","-arch","arm64","-mmacosx-version-min=26.0",
                            "-fobjc-arc","-fblocks","-Wall","-Wextra","-Werror","-I",ROOT/"packaging/ios",
                            ROOT/"tests/mac_texture_upgrade.m","-framework","Foundation","-framework","Metal",
                            "-o",fixture],check=True,timeout=35)
            r=subprocess.run([fixture],capture_output=True,text=True,env=dict(os.environ,MTL_DEBUG_LAYER="1"),timeout=20)
            if r.returncode==77:
                self.skipTest("Metal 4 and Apple5 required")
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            self.assertIn("7 no-publication faults; 6 exact mip/slice readbacks",r.stdout)
            self.assertIn("R32Uint new and unchanged old generations in one encoder",r.stdout)
            self.assertIn("held GPU gate and completion without later submission",r.stdout)
            self.assertNotIn("Validation Error",r.stderr)
