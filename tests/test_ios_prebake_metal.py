import concurrent.futures
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

IOS = Path(__file__).resolve().parents[1] / 'packaging' / 'ios'
sys.path.insert(0, str(IOS))
spec = importlib.util.spec_from_file_location('prebake_metal', IOS / 'prebake_metal.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

VERTEX = b'#include <metal_stdlib>\nusing namespace metal;\nvertex float4 g3_live(uint i [[vertex_id]]) { return float4(float(i)); }\n'
FRAGMENT = b'#include <metal_stdlib>\nusing namespace metal;\nfragment float4 g3_live() { return float4(1); }\n'


class MetalCacheTest(unittest.TestCase):
    def test_real_compiler_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = module.PrebakeMetal(Path(tmp))
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                paths = list(pool.map(lambda _: cache.compile(VERTEX, 'vertex'), range(4)))
            self.assertEqual(len(set(paths)), 1)
            first = paths[0].read_bytes()
            self.assertEqual(cache.compile(VERTEX, 'vertex').read_bytes(), first)
            fragment = cache.compile(FRAGMENT, 'fragment')
            self.assertNotEqual(paths[0], fragment)
            with self.assertRaises(ValueError):
                cache.compile(VERTEX, 'fragment')
            with self.assertRaises(ValueError):
                cache.compile(VERTEX + b'\nvertex float4 other() { return float4(0); }\n', 'vertex')
            with self.assertRaises(ValueError):
                cache.compile(VERTEX.replace(b'g3_live', b'wrong'), 'vertex')
            with self.assertRaises(subprocess.CalledProcessError):
                cache.compile(b'not valid metal', 'vertex')
            with self.assertRaises(ValueError):
                cache.compile(VERTEX, 'compute')
            alternative = cache.compile(VERTEX.replace(b'float(i)', b'float(i + 1)'), 'vertex')
            self.assertNotEqual(alternative.read_bytes(), first)
            paths[0].write_bytes(alternative.read_bytes())
            self.assertEqual(cache.compile(VERTEX, 'vertex').read_bytes(), first)
            paths[0].write_bytes(b'broken')
            self.assertEqual(cache.compile(VERTEX, 'vertex').read_bytes(), first)


if __name__ == '__main__':
    unittest.main()
