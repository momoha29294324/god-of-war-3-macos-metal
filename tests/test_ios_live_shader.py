# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the native Metal 4 fixture with play_deps.py --host outputs."""
import os
import hashlib
import struct
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"


@unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64"
                     and os.getenv("GOW3_TEST_PLAY_DEPS"),
                     "requires Apple Silicon, Metal 4 and GOW3_TEST_PLAY_DEPS")
class LiveShader(unittest.TestCase):
    def test_live_specializations(self):
        deps = Path(os.environ["GOW3_TEST_PLAY_DEPS"]).resolve()
        build = deps/"shaders-macosx"
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp)/"live"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang++", "-std=c++23", "-O2",
                            "-fobjc-arc", "-target", "arm64-apple-macos26", "-I", IOS, "-I",
                            deps/"ps4-native-mac/3rdparty/gcn-recompiler/include",
                            "-I", deps/"spirv-cross", ROOT/"tests/ios_live_shader.mm",
                            IOS/"LiveShader.cpp", build/"gcn/libgcn_recompiler.a",
                            *(build/"cross"/("libspirv-cross-"+name+".a")
                              for name in ("msl", "glsl", "core")),
                            "-framework", "Foundation", "-framework", "Metal", "-lz", "-o", binary],
                           check=True)
            for phase in ("record-write", "record-read"):
                subprocess.run([binary, phase, Path(tmp)/"variant"], check=True)
            run = subprocess.run([binary], text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stdout+run.stderr)
            self.assertIn("fresh descriptors, view change", run.stdout)
            fixture = Path(tmp)/"fixture"
            subprocess.run([binary, "prepare", fixture], check=True)
            sys.path.insert(0, str(IOS))
            from prebake_metal import PrebakeMetal
            from prebake_index import store_blob
            blob = store_blob(fixture.with_suffix(".blob").read_bytes())
            self.assertEqual(blob[:4], b"G3Z1")
            code = fixture.with_suffix(".code").read_bytes()
            source = fixture.with_suffix(".metal").read_bytes()
            library = PrebakeMetal(Path(tmp)/"cache").compile(source, "fragment").read_bytes()
            digest = lambda b: hashlib.sha256(b).digest()
            header = struct.pack("<8s32sII", b"G3PREB01", bytes(32), 1, 1)
            route = struct.pack("<QII", 0x1234567890abcdef, 0, 0)
            offset = 48 + 16 + 136
            obj = struct.pack("<QQQIIII32s32s32s", 0x1234567890abcdef,
                              offset, offset+len(blob), len(blob), len(library),
                              len(code), 0, digest(code), digest(blob), digest(library))
            index = Path(tmp)/"fixture.index"
            index.write_bytes(header+route+obj+blob+library)
            run = subprocess.run([binary, "offline", index], text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stdout+run.stderr)
            self.assertIn("offline specialization hits and misses passed", run.stdout)
