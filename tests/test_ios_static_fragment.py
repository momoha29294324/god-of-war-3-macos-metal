# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic contract tests; no game assets or native tools are required."""
import importlib.util
from pathlib import Path
import struct
import tempfile
import types
import unittest
from unittest import mock


spec = importlib.util.spec_from_file_location(
    'static_fragment', Path(__file__).resolve().parents[1] / 'packaging/ios/static_fragment.py')
sf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sf)


def instruction(op, *words):
    return [(len(words) + 1) << 16 | op, *words]


def module(*extra):
    words = [0x07230203, 0x00010000, 0, 80, 0]
    words += instruction(15, 4, 20, 0)
    words += instruction(71, 5, 11, 22)
    words += instruction(59, 6, 5, 3)
    words += list(extra)
    return struct.pack('<' + 'I' * len(words), *words)


def header(size):
    data = bytearray(size)
    struct.pack_into('<II', data, 8, size, 0xffffffff)
    return data


def job():
    ps = header(60)
    struct.pack_into('<10I', ps, 16, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0)
    return {'id': '0000000000000001', 'stage': 'fragment',
            'vs_header': bytes(header(40)), 'ps_header': bytes(ps),
            'code': struct.pack('<6I', 0xbeeb03ff, 2, 0x7e0002f0,
                                0xf8001881, 0, 0xbf810000),
            'technique': {'vertex': '0000000000000002', 'fragment': '0000000000000001'},
            'semantics': {}}


class FragmentTests(unittest.TestCase):
    def test_contract_and_g3p2(self):
        sample = module()
        with tempfile.TemporaryDirectory() as path:
            def compile_mock(args, **kwargs):
                Path(args[-1]).write_bytes(sample)
                return types.SimpleNamespace(returncode=0, stderr=b'')
            with mock.patch.object(sf.subprocess, 'run', side_effect=compile_mock):
                result, layout = sf.translate(Path('/synthetic/compiler'), job(), Path(path))
            self.assertEqual(result, sample)
            self.assertEqual(struct.unpack('<4sQBBBB', layout), (b'G3P2', 1, 16, 0, 0, 0))

    def test_reject_unproved_records_before_invoking_compiler(self):
        cases = []
        for key, value in [('id', 'BAD'), ('stage', 'vertex'), ('semantics', None),
                           ('code', b'not a program')]:
            j = job(); j[key] = value; cases.append(j)
        j = job(); j['technique']['fragment'] = '0000000000000003'; cases.append(j)
        j = job(); code = bytearray(j['code']); struct.pack_into('<I', code, 8, 0x7e000200)
        j['code'] = bytes(code); cases.append(j)  # register input, not an inline constant
        for offset, value in [(3, 1), (56, 1)]:
            j = job(); p = bytearray(j['ps_header']); p[offset] = value
            j['ps_header'] = bytes(p); cases.append(j)
        for index, value in [(2, 2), (3, 1), (6, 1), (8, 3)]:
            j = job(); p = bytearray(j['ps_header']); struct.pack_into('<I', p, 16+index*4, value)
            j['ps_header'] = bytes(p); cases.append(j)
        j = job(); p = bytearray(j['ps_header']); struct.pack_into('<II', p, 32, 1 << 14, 1 << 14)
        j['ps_header'] = bytes(p); cases.append(j)
        for j in cases:
            with self.subTest(job=j), tempfile.TemporaryDirectory() as path:
                with mock.patch.object(sf.subprocess, 'run') as run:
                    with self.assertRaises(sf.Unsupported):
                        sf.translate(Path('/synthetic/compiler'), j, Path(path))
                    run.assert_not_called()

    def test_reject_external_inputs_and_used_push_constant(self):
        sf._depth_only_spirv(module(*instruction(59, 6, 7, 9)))
        with self.assertRaises(sf.Unsupported):
            sf._depth_only_spirv(module(*instruction(59, 6, 7, 1)))
        with self.assertRaises(sf.Unsupported):
            sf._depth_only_spirv(module(*instruction(1, 2, 3)))
        extra = instruction(59, 6, 7, 9) + instruction(54, 1, 20, 0, 2) + instruction(61, 2, 3, 7) + instruction(56)
        with self.assertRaises(sf.Unsupported):
            sf._depth_only_spirv(module(*extra))

    def test_reject_nonempty_destination(self):
        with tempfile.TemporaryDirectory() as path:
            (Path(path) / 'existing').write_bytes(b'')
            with self.assertRaises(ValueError):
                sf.translate(Path('/synthetic/compiler'), job(), Path(path))


if __name__ == '__main__':
    unittest.main()
