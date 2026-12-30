"""Check the Metal 4 transfer views and exact guest writeback ranges."""
import os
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
class TransferRuns(unittest.TestCase):
    def test_shared_integer_views(self):
        source = (IOS / 'Screen.m').read_text()
        start = source.index('static id<MTLTexture> g3TransferView(')
        end = source.index('\n}', start) + 2
        with tempfile.TemporaryDirectory(prefix='transfer-view-') as folder:
            tmp = Path(folder)
            (tmp / 'TransferView.inc').write_text(source[start:end])
            (tmp / 'copy.metal').write_text("""
#include <metal_stdlib>
using namespace metal;
kernel void transfer(texture2d<uint, access::read> a [[texture(0)]],
                     texture2d<uint, access::write> b [[texture(1)]],
                     uint2 pos [[thread_position_in_grid]]) {
    b.write(a.read(pos), pos);
}
""")
            def build(*args):
                subprocess.run(['xcrun', '--sdk', 'macosx', *args], cwd=tmp, check=True, timeout=60)
            build('metal', '-target', 'air64-apple-macos26.0', '-std=metal4.0',
                  '-c', 'copy.metal', '-o', 'copy.air')
            build('metallib', 'copy.air', '-o', 'copy.metallib')
            build('clang', '-arch', 'arm64', '-mmacosx-version-min=26.0', '-fobjc-arc',
                  '-Wall', '-Wextra', '-Werror', '-I', tmp, ROOT / 'tests/mac_transfer_views.m',
                  '-framework', 'Foundation', '-framework', 'Metal', '-o', 'views')
            result = subprocess.run([tmp / 'views', tmp / 'copy.metallib'], timeout=30,
                                    env=dict(os.environ, MTL_DEBUG_LAYER='1'))
            if result.returncode == 77:
                self.skipTest('Metal 4 device required')
            self.assertEqual(result.returncode, 0)

    def test_production_loop_byte_ranges_and_failure_prefix(self):
        source = (IOS / 'Screen.m').read_text()
        transfer = source.index('- (BOOL)transfer:')
        marker = source.index('submitTransferPreparing:prepareDestination', transfer)
        begin_marker = '    /* G3_TRANSFER_WRITEBACK_BEGIN */\n'
        start = source.index(begin_marker, marker) + len(begin_marker)
        end = source.index('    /* G3_TRANSFER_WRITEBACK_END */\n', start)
        body = source[start:end]
        self.assertIn('runtime_memory_write_backing_runs', body)
        self.assertIn('wroteRuns:', body)
        self.assertNotIn('TARGET_OS_', body)
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            (tmp / 'RunBody.inc').write_text(body)
            cache = source.index('enum { G3TransferCacheLimit=')
            (tmp / 'TransferMap.inc').write_text(source[cache:source.index('@implementation G3Screen {', cache)])
            common = ['-arch', 'arm64', '-mmacosx-version-min=26.0', '-O1', '-g',
                      '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined', '-fno-omit-frame-pointer']
            def run(*args):
                result = subprocess.run(args, cwd=ROOT, text=True, capture_output=True, timeout=120)
                if result.returncode:
                    raise AssertionError(result.stdout + result.stderr)
                return result
            run('xcrun', '--sdk', 'macosx', 'clang++', '-std=c++17', '-fobjc-arc', *common,
                '-I', str(IOS), '-c', str(IOS / 'TileLayout.mm'), '-o', str(tmp / 'tile.o'))
            run('xcrun', '--sdk', 'macosx', 'clang', '-fobjc-arc', *common, '-I', str(IOS), '-I', str(tmp),
                '-c', str(ROOT / 'tests/mac_transfer_runs.m'), '-o', str(tmp / 'runs.o'))
            run('xcrun', '--sdk', 'macosx', 'clang++', '-arch', 'arm64', '-mmacosx-version-min=26.0',
                '-fsanitize=address,undefined', str(tmp / 'tile.o'), str(tmp / 'runs.o'),
                '-framework', 'Foundation', '-o', str(tmp / 'runs'))
            output = run(str(tmp / 'runs')).stdout
            self.assertIn('Screen transfer batches match original bytes, ranges and failure prefix', output)


if __name__ == '__main__':
    unittest.main()
