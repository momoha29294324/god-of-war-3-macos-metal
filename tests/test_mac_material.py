"""Mac-only material and sampler cache checks with synthetic guest memory.

The actual Material.inc methods and MetalReplay invalidation are exercised with
real Metal 4 resources, without game data or running the game.
"""
from pathlib import Path
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"


def supported_host():
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        return False
    version = platform.mac_ver()[0].split(".")[0]
    if not version or int(version) < 26:
        return False
    cpu = subprocess.run(["sysctl", "-n", "hw.optional.arm64"], capture_output=True, text=True)
    return cpu.returncode == 0 and cpu.stdout.strip() == "1"


@unittest.skipUnless(supported_host(), "requires Apple Silicon, macOS 26+, and Xcode")
class MacMaterialCache(unittest.TestCase):
    def test_metal_material_cache(self):
        with tempfile.TemporaryDirectory(prefix="g3-material-") as folder:
            temp = Path(folder)
            material = (IOS / "Material.inc").read_text()
            marker = "- (id<MTLTexture>)groupMaterial:(NSData *)key descriptor:(const uint32_t *)t {"
            if material.count(marker) != 1:
                self.fail("Material.inc extraction marker changed")
            (temp / "MaterialMethods.inc").write_text(material[material.index(marker):])

            def run(*args):
                result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=90)
                if result.returncode:
                    self.fail(f"Command failed: {args}\n{result.stdout}{result.stderr}")
                return result

            run("xcrun", "--sdk", "macosx", "clang++", "-arch", "arm64", "-std=c++17",
                "-mmacosx-version-min=26.0", "-c", IOS / "TileLayout.mm", "-o", temp / "tile.o")
            run("xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-mmacosx-version-min=26.0",
                "-fobjc-arc", "-fblocks", "-Wall", "-Wextra", "-Werror", "-Wno-sign-compare",
                *(["-fsanitize=address,undefined", "-fno-omit-frame-pointer"]
                  if os.environ.get("G3_MATERIAL_SANITIZE") == "1" else []),
                "-I", IOS, "-I", temp, ROOT / "tests/mac_material.m", IOS / "MetalReplay.m", IOS / "Timeline.m",
                temp / "tile.o", "-lc++", "-framework", "Foundation", "-framework", "Metal", "-o", temp / "material")
            result = subprocess.run([temp / "material"], cwd=ROOT, capture_output=True, text=True, timeout=45)
            if result.returncode == 77:
                self.skipTest(result.stderr.strip() or "Metal 4 unavailable")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertRegex(result.stderr, r"gnm-material-allocation size=2048x2048 .*evictedBytes=[1-9]\d* .*recovered=1")
            self.assertRegex(result.stderr, r"gnm-material-allocation size=2048x2048 format=37 mips=11 .*reused=1 recovered=1")
            self.assertIn("gnm-material-read-failed level=0 layer=0 row=32 bytes=262144", result.stderr)
            self.assertIn("gnm-material-remapped level=0 layer=0 row=32", result.stderr)
            self.assertRegex(result.stderr, r"gnm-material-allocation size=2001x1027 .*recovered=0")
            for marker in ("PASS: live surface lookup and replacement", "PASS: texture hits and invalidation",
                           "PASS: dynamic guest snapshots", "PASS: 2048 BC1 mip chain", "PASS: 2048 BC3 mip chain",
                           "PASS: sampler identity and descriptor changes", "PASS: bounded ownership"):
                self.assertIn(marker, result.stdout)
            print(result.stdout, end="")


if __name__ == "__main__":
    unittest.main()
