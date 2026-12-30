"""The production EOP copy pool must retain immutable bytes across overwrite."""
from pathlib import Path
import os,platform,subprocess,sys,tempfile,unittest
ROOT=Path(__file__).resolve().parents[1]
@unittest.skipUnless(sys.platform=="darwin" and platform.machine()=="arm64","Apple Silicon required")
class EopSnapshot(unittest.TestCase):
    def test_real_pixels_and_receipts(self):
        with tempfile.TemporaryDirectory() as work:
            binary=Path(work)/"eop-snapshot"
            subprocess.run(["xcrun","--sdk","macosx","clang","-target","arm64-apple-macos26.0",
                "-fobjc-arc","-fblocks","-Wall","-Werror","-I",ROOT/"packaging/ios",
                ROOT/"tests/eop_snapshot_metal.m","-framework","Metal","-framework","Foundation",
                "-o",binary],check=True,timeout=60)
            r=subprocess.run([binary],env=dict(os.environ,MTL_DEBUG_LAYER="1"),text=True,
                             capture_output=True,timeout=20)
            if r.returncode==77: self.skipTest("No Metal 4 device")
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            self.assertIn("PASS immutable EOP pixels",r.stdout)
