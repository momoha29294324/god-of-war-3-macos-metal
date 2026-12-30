# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import os
import platform
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SHADER=r"""
#include <metal_stdlib>
using namespace metal;
vertex float4 vs(uint id [[vertex_id]]) {
    return float4(id==1 ? 3.0 : -1.0,id==2 ? 3.0 : -1.0,0.0,1.0);
}
fragment float4 fs(float4 position [[position]]) {
    return float4(0.07f+fract(position.x*0.017f)*0.1f,0.31f,0.69f,1.0f);
}
kernel void readView(texture2d<float,access::read> image [[texture(0)]],
                     device float4* out [[buffer(0)]], uint2 p [[thread_position_in_grid]]) {
    out[p.y*64+p.x]=image.read(p);
}
"""

@unittest.skipUnless(sys.platform=="darwin" and platform.machine()=="arm64","Apple Silicon")
class ExactColor(unittest.TestCase):
    def test_private_bgra_view_equivalence(self):
        with tempfile.TemporaryDirectory(prefix="g3-bgra-view-") as t:
            work=Path(t)
            (work/"sample.metal").write_text(SHADER)
            for cmd in [
                ["metal","-c","sample.metal","-o","sample.air"],
                ["metallib","sample.air","-o","sample.metallib"],
                ["clang","-arch","arm64","-mmacosx-version-min=26.0","-fobjc-arc","-fblocks","-Wall","-Wextra","-Werror",
                 "-I",ROOT/"packaging/ios",ROOT/"tests/mac_exact_color.m","-framework","Foundation","-framework","Metal","-o","fixture"],
            ]:
                subprocess.run(["xcrun","--sdk","macosx",*cmd],cwd=work,check=True,timeout=30)
            r=subprocess.run([work/"fixture",work/"sample.metallib"],capture_output=True,text=True,
                             env=dict(os.environ,MTL_DEBUG_LAYER="1"),timeout=20)
            if r.returncode==77: self.skipTest("Apple5/Metal4 unavailable")
            self.assertEqual(r.returncode,0,r.stdout+r.stderr)
            self.assertIn("8192 identical",r.stdout)
