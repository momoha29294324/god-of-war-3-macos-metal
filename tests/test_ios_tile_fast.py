"""Exercise the optimized adapter against the unchanged upstream scalar path."""
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / 'packaging/ios'


@unittest.skipUnless(sys.platform == 'darwin' and platform.machine() == 'arm64' and shutil.which('xcrun'),
                     'requires native Apple Silicon and Xcode')
class FastTileRectangles(unittest.TestCase):
    def test_original_offsets_and_byte_exact_regions(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = str(Path(folder) / 'tile-fast')
            subprocess.run(['xcrun', '--sdk', 'macosx', 'clang++', '-std=c++17', '-fobjc-arc',
                            '-arch', 'arm64', '-mmacosx-version-min=26.0', '-Wall', '-Wextra', '-Werror',
                            '-O1', '-g', '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                            '-I', str(IOS), str(IOS / 'TileLayout.mm'), str(ROOT / 'tests/ios_tile_fast.mm'),
                            '-o', binary], cwd=ROOT, check=True, capture_output=True, text=True, timeout=120)
            result = subprocess.run([binary], cwd=ROOT, check=True, capture_output=True, text=True, timeout=120)
            self.assertIn('PS4 scalar and fast rectangle offsets match', result.stdout)


if __name__ == '__main__':
    unittest.main()
