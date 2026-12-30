# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the actual SDK header policy for normal and diagnostic Play builds."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

IOS = Path(__file__).resolve().parents[1]/"packaging/ios"
sys.path.insert(0, str(IOS))
import native


@unittest.skipUnless(sys.platform == "darwin", "requires both Apple SDKs")
class EopBuildPolicy(unittest.TestCase):
    def test_both_sdk_defaults_omit_tracking_and_explicit_probes_enable_it(self):
        for sdk, osname in [("iphoneos", "ios"), ("macosx", "macos")]:
            for option in ("", "0", "1"):
                with self.subTest(sdk=sdk, option=option), patch.dict(
                        os.environ, G3_EOP_PROBE_BUILD=option, G3_EOP_TRACE="1", G3_EOP_SNAPSHOT="1"):
                    flags = native.eop_probe_flags(sdk)
                    self.assertEqual(bool(flags), option == "1")
                    source = '#include "EopReceipt.h"\n_Static_assert(G3_TRACK_GUEST_EOP == %d, "probe mismatch");\n'
                    proc = subprocess.run(["xcrun", "--sdk", sdk, "clang", "-target", f"arm64-apple-{osname}26.0",
                                           *flags, "-I", IOS, "-x", "c", "-fsyntax-only", "-"],
                                          input=source % int(option == "1"), capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
