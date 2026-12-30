# SPDX-License-Identifier: GPL-2.0-or-later
"""Small synthetic inputs exercise the delivered index and coverage gate."""
import copy
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'packaging/ios'))
import prebake_index as index
import prebake_metal
import shader_coverage as coverage
from test_ios_shader_coverage import fixture, PS

SOURCE = b'#include <metal_stdlib>\nusing namespace metal;\nfragment float4 g3_live() {return float4(1);}\n'


@unittest.skipUnless(sys.platform == 'darwin', 'requires the iPhoneOS Metal toolchain')
class PrebakeIndex(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.lib = prebake_metal.PrebakeMetal(cls.root/'cache').compile(SOURCE, 'fragment')
        # The writer checks the container marker and digest, not the GCN payload semantics.
        cls.blob = cls.root/'fixture.blob'
        cls.blob.write_bytes(b'GCNS synthetic fixture')

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def item(self, owner, ids):
        return dict(id=owner, ids=ids, key=owner, stage='fragment', length=64,
                    code_sha256='4'*64, blob=self.blob, library=self.lib,
                    blob_sha=index.sha(self.blob.read_bytes()), lib_sha=index.sha(self.lib.read_bytes()))

    def test_specialization_blocks_are_bounded_and_independent(self):
        raw = b"GCNS" + b"a"*16384
        packed = index.store_blob(raw)
        self.assertEqual(packed[:4], b"G3Z1")
        self.assertEqual(index.unpack_blob(packed), raw)
        for invalid in (packed[:-1], packed + b"extra",
                        packed[:4] + struct.pack("<I", 64) + packed[8:],
                        packed[:4] + struct.pack("<I", index.MAX_PAYLOAD+1) + packed[8:]):
            with self.assertRaises(ValueError):
                index.unpack_blob(invalid)

    def test_shared_ids_and_library_roundtrip(self):
        a, b, c = '0000000000000001', '0000000000000002', '0000000000000003'
        path = self.root/'shared.bin'
        index.write(path, 'a'*64, [self.item(a, [a, b]), self.item(c, [b, c])])
        report = index.inspect(path)
        self.assertEqual(report['requirements_sha256'], 'a'*64)
        self.assertEqual((report['routes'], report['libraries']), (4, 1))
        self.assertEqual([o['ids'] for o in report['objects']], [[a, b], [b, c]])
        embedded = self.root/'embedded.bin'
        embedded.write_bytes(b'prefix'+path.read_bytes()+b'suffix')
        self.assertEqual(index.inspect(embedded, 6, path.stat().st_size), report)

    def test_single_sample_stage_keeps_fragment_export(self):
        key = '0000000000000001'
        path = self.root/'single.bin'
        item = dict(self.item(key, [key]), single_sample=True, blob=self.blob.read_bytes())
        index.write(path, 'a'*64, [item])
        obj = index.inspect(path)['objects'][0]
        self.assertTrue(obj['single_sample'])
        self.assertEqual(obj['stage'], 'fragment')
        record = index.OBJECT.unpack_from(path.read_bytes(), index.HEADER.size + index.ROUTE.size)
        self.assertEqual(record[6], index.SINGLE_FRAGMENT)
        self.assertEqual(index.library_stages([record]), {obj['library']: 'fragment'})
        for stage in ('vertex', 'compute'):
            with self.assertRaisesRegex(ValueError, 'fragment shader'):
                index.write(path, 'a'*64, [dict(item, stage=stage)])

    def test_final_air_checks_the_sixteenth_texture_and_sampler(self):
        owner = "0000000000000001"
        compiler = prebake_metal.PrebakeMetal(self.root/'cache')
        path = self.root/'wide.bin'
        for slot in (15, 16):
            source = (b"#include <metal_stdlib>\nusing namespace metal;\n"
                      b"fragment float4 g3_live(texture2d<float> t [[texture(%d)]],"
                      b" sampler s [[sampler(15)]]) {return t.sample(s, float2(0.5));}" % slot)
            lib = compiler.compile(source, 'fragment')
            item = dict(self.item(owner, [owner]), library=lib, lib_sha=index.sha(lib.read_bytes()))
            index.write(path, 'a'*64, [item])
            if slot == 16:
                with self.assertRaisesRegex(ValueError, "argument layout"):
                    index.inspect(path, reflect=True)
            else:
                layout = index.inspect(path, reflect=True)['bindings'][item['lib_sha'].hex()]
                self.assertEqual(layout['textures'], {15: 'texture2d'})
                self.assertEqual(layout['samplers'], [15])

    def test_corruption_bad_ranges_stage_and_duplicates_rejected(self):
        a = '0000000000000001'
        path = self.root/'bad.bin'
        item = self.item(a, [a])
        index.write(path, 'b'*64, [item])
        original = path.read_bytes()
        for label, mutate in [
            ('magic', lambda x: x.__setitem__(0, 0)),
            ('payload', lambda x: x.__setitem__(-1, x[-1]^1)),
            ('reserved', lambda x: struct.pack_into('<I', x, index.HEADER.size+12, 1)),
            ('blob out of bounds', lambda x: struct.pack_into('<Q', x, index.HEADER.size+index.ROUTE.size+8, len(x)+1)),
            ('wrong stage', lambda x: struct.pack_into('<I', x, index.HEADER.size+index.ROUTE.size+36, 1)),
        ]:
            with self.subTest(label=label):
                data = bytearray(original); mutate(data); path.write_bytes(data)
                with self.assertRaises(ValueError): index.inspect(path)
        path.write_bytes(original)
        with self.assertRaises(ValueError): index.inspect(path, 0, len(original)-1)
        with self.assertRaises(ValueError): index.write(path, 'b'*64, [self.item(a, [a, a])])
        bad = copy.copy(item); bad['blob_sha'] = bytes(32)
        with self.assertRaises(ValueError): index.write(path, 'b'*64, [bad])
        self.assertEqual(index.inspect(path)['routes'], 1)

    def test_requirement_route_mismatch_and_signing_gate(self):
        required, product = fixture()
        original = required['programs'][PS]
        twin = '0000000000000055'
        required['programs'][twin] = copy.deepcopy(original)
        product['catalog'][twin] = product['catalog'][PS]
        item = dict(owner=PS, ids=[PS, twin], stage='fragment', length=64,
                    code_sha256=original['code_sha256'])
        product['prebake'] = dict(requirements_sha256=required['sha256'], objects=[item])
        report = coverage.compare(required, product)
        self.assertEqual(report['prebaked_ids'], 2)
        self.assertEqual(report['status'], 'blocked')
        self.assertEqual(report['issues'], {'unproven-prebake-domain': [twin]})
        for field, value in [('abi_sha256', '9'*64), ('stage', 'vertex'),
                             ('code_sha256', '8'*64), ('usage', [[1, 2, 3, 4]]),
                             ('inputs_sha256', '7'*64)]:
            with self.subTest(field=field):
                mutated = copy.deepcopy(required)
                mutated['programs'][twin][field] = value
                with self.assertRaisesRegex(ValueError, 'route disagrees'):
                    coverage.compare(mutated, product)
        wrong = copy.deepcopy(product)
        wrong['prebake']['requirements_sha256'] = '0'*64
        with self.assertRaisesRegex(ValueError, 'different independent inventory'):
            coverage.compare(required, wrong)
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(coverage.requirements, 'load', return_value=required), \
             patch.object(coverage.package, 'inspect', return_value=product):
            output = Path(tmp)/'audit.json'
            with self.assertRaisesRegex(ValueError, 'coverage blocked'):
                coverage.verify(None, None, None, None, output)
            self.assertEqual(json.loads(output.read_text())['status'], 'blocked')


if __name__ == '__main__':
    unittest.main()
