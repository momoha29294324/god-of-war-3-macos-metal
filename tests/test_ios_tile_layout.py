"""Verify the unmodified upstream tiler and its bounded C adapter."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
VENDOR = IOS / "third_party/ps4-native-mac"
REF = os.environ.get("GOW3_PS4_NATIVE_REF")
EXTRACTS = (
    ("ps4_gnm_tile_types.inc", "ps4_gnm_resources.h", ((1, 23), (211, 347)),
     "d4b0c0d55faec2d39c1e222d29501f24068a29213dd7936746bfeb5eca1009f2"),
    ("ps4_gnm_tile_impl.inc", "ps4_gnm_resources.mm", ((1, 15), (48, 59), (580, 1505)),
     "bfe0609582c0507af7bdaf99cc6592fff9ae6528085b3183720064cef867ef85"),
)


class UpstreamExtracts(unittest.TestCase):
    def test_original_ranges_and_attribution(self):
        for name, original, ranges, digest in EXTRACTS:
            with self.subTest(name=name):
                data = (VENDOR / name).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                self.assertIn(b"shadPS4 Emulator Project", data)
                if REF:
                    path = Path(REF) / "pkg/runtime/modules/libSceGnmDriver" / original
                    lines = path.read_bytes().splitlines(keepends=True)
                    expected = b"".join(b"".join(lines[start - 1:end]) for start, end in ranges)
                    self.assertEqual(data, expected)


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("xcrun"), "requires Xcode")
class TileLayout(unittest.TestCase):
    def run_command(self, *args):
        return subprocess.run(args, cwd=ROOT, check=True, capture_output=True, text=True, timeout=120)

    def test_ios_arm64_c_and_objcxx_build(self):
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            common = ("-arch", "arm64", "-miphoneos-version-min=26.0", "-Wall", "-Wextra", "-Werror")
            self.run_command("xcrun", "--sdk", "iphoneos", "clang++", "-std=c++17", "-fobjc-arc",
                             *common, "-c", str(IOS / "TileLayout.mm"), "-o", str(temp / "adapter.o"))
            self.run_command("xcrun", "--sdk", "iphoneos", "clang", "-std=c11", *common, "-I", str(IOS),
                             "-c", str(ROOT / "tests/ios_tile_layout.c"), "-o", str(temp / "caller.o"))

    @unittest.skipUnless(platform.machine() == "arm64", "requires native Apple Silicon")
    def test_macos_arm64_offsets_bounds_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            common = ("-arch", "arm64", "-mmacosx-version-min=26.0", "-Wall", "-Wextra", "-Werror",
                      "-O1", "-g", "-fsanitize=address,undefined", "-fno-omit-frame-pointer")
            self.run_command("xcrun", "--sdk", "macosx", "clang++", "-std=c++17", "-fobjc-arc", *common,
                             "-c", str(IOS / "TileLayout.mm"), "-o", str(temp / "adapter.o"))
            self.run_command("xcrun", "--sdk", "macosx", "clang", "-std=c11", *common, "-I", str(IOS),
                             "-c", str(ROOT / "tests/ios_tile_layout.c"), "-o", str(temp / "caller.o"))
            self.run_command("xcrun", "--sdk", "macosx", "clang++", "-arch", "arm64", "-mmacosx-version-min=26.0",
                             "-fsanitize=address,undefined", str(temp / "adapter.o"), str(temp / "caller.o"),
                             "-o", str(temp / "check"))
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
            result = subprocess.run([str(temp / "check")], cwd=ROOT, env=env,
                                    check=True, capture_output=True, text=True, timeout=120)
            self.assertIn("PS4 native tile layout, offsets and bounds passed", result.stdout)


if __name__ == "__main__":
    unittest.main()
