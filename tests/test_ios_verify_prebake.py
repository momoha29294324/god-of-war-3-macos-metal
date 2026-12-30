# SPDX-License-Identifier: GPL-2.0-or-later
"""Small adversarial joins for the host GCN and iPhone AIR verifier."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'packaging/ios'))
import prebake_index as index
import verify_prebake as verify


class VerifyPrebake(unittest.TestCase):
    def setUp(self):
        self.ids = ['0000000000000001', '0000000000000002']
        self.requirements = {'sha256':'a'*64, 'programs':{}}
        self.bank = {'requirements_sha256':'a'*64, 'routes':2, 'libraries':2,
                     'objects':[], 'bindings':{}}
        self.rows = []
        for n, ident in enumerate(self.ids):
            stage = ('fragment','compute')[n]
            codehash, raw, lib = ('b' if not n else 'c')*64, ('d' if not n else 'e')*64, ('f' if not n else '1')*64
            program = dict(stage=stage,length=64,code_sha256=codehash,abi_sha256='2'*64,
                           inputs_sha256='3'*64,usage=[])
            if n:
                program['threads'] = [8,8,1]
            self.requirements['programs'][ident] = program
            self.bank['objects'].append(dict(owner=ident,ids=[ident],stage=stage,length=64,
                                             code_sha256=codehash,gcn=raw,library=lib))
            self.bank['bindings'][lib] = dict(stage=stage,textures={'0':'texture3d' if n else 'texture2d_array'},
                                              buffers=[0,1],samplers=[] if n else [0])
            parts = [str(n),ident,'2' if n else '0','6' if n else '0','5' if n else '0',ident,
                     '64','1','1','0' if n else '1','0','16','0:4:1' if n else '0:4:0',
                     '10:0:0:1' if n else '11:0:0:0',raw,lib,codehash,
                     '8' if n else '0','8' if n else '0','1' if n else '0',str(100+n), '20','-','0']
            self.rows.append('\t'.join(parts)+'\n')
        self.access = {'buffer':{1:'read_write'},'texture':{0:'write'}}

    def check(self):
        with patch.object(verify, '_compute_access', return_value=self.access):
            return verify._verify_rows(self.rows,Path('/unneeded'),0,1024,self.requirements,self.bank)

    def test_graphics_and_compute_with_string_air_keys(self):
        summary = self.check()
        self.assertEqual((summary['objects'],summary['routes'],summary['libraries']), (2,2,2))
        self.assertEqual(summary['stages'], {'fragment':1,'compute':1})
        self.assertEqual(summary['counts']['texture_gcn'], 2)

    def test_only_marked_guest_msaa_can_use_single_sample_air(self):
        obj = self.bank['objects'][0]
        binding = self.bank['bindings'][obj['library']]['textures']
        binding['0'] = 'texture2d'
        fields = self.rows[0].split('\t')
        fields[13] = '14:0:0:0'
        self.rows[0] = '\t'.join(fields)
        with self.assertRaisesRegex(ValueError, 'texture type'):
            self.check()
        fields[2] = str(index.SINGLE_FRAGMENT)
        self.rows[0] = '\t'.join(fields)
        obj['single_sample'] = True
        self.assertEqual(self.check()['stages']['fragment'], 1)
        binding['0'] = 'texture2d_ms'
        with self.assertRaisesRegex(ValueError, 'texture type'):
            self.check()
        fields[13] = '9:0:0:0'
        self.rows[0] = '\t'.join(fields)
        with self.assertRaisesRegex(ValueError, 'without a guest MSAA'):
            self.check()

    def test_omitted_sampler_requires_the_exact_inactive_spirv_slot(self):
        obj = self.bank['objects'][0]
        obj['single_sample'] = True
        binding = self.bank['bindings'][obj['library']]
        binding['textures'] = {0:'texture2d', 1:'texture2d'}
        fields = self.rows[0].strip().split('\t')
        fields[2] = str(index.SINGLE_FRAGMENT)
        fields[8:10] = ['2','2']
        fields[13] = '14:0:0:0,9:0:0:0'
        # Texture 0 is multisampled. Only sampler 1 is inactive.
        fields[23] = '2'
        self.rows[0] = '\t'.join(fields)
        result = self.check()
        self.assertEqual(result['counts']['sampler_inactive_in_spirv'], 1)
        self.assertEqual(result['compiler_omitted_arguments'], {})
        binding['samplers'] = [1]
        self.assertEqual(self.check()['compiler_omitted_arguments'], {'sampler':1})
        binding['samplers'] = []
        self.assertEqual(self.check()['compiler_omitted_arguments'], {'sampler':1})
        for mask in ('0','3'):
            fields[23] = mask
            self.rows[0] = '\t'.join(fields)
            result = self.check()
            self.assertEqual(result['compiler_omitted_arguments'], {'sampler':2} if mask == '0' else {})

    def test_rejects_invalid_or_wrong_stage_inactive_masks(self):
        fields = self.rows[0].strip().split('\t')
        for mask in ('-1','1','2'):
            fields[23] = mask
            self.rows[0] = '\t'.join(fields)
            with self.assertRaisesRegex(ValueError, 'invalid inactive sampler mask'):
                self.check()

    def test_rejects_identity_stage_threads_and_binding_changes(self):
        for row_number, field, value in [(0,1,self.ids[1]), (0,3,'6'), (0,14,'0'*64),
                                         (1,17,'4'), (0,22,'unsupported-info')]:
            with self.subTest(field=field):
                old = self.rows[row_number]
                pieces = old.rstrip('\n').split('\t'); pieces[field] = value
                self.rows[row_number] = '\t'.join(pieces)+'\n'
                with self.assertRaises(ValueError): self.check()
                self.rows[row_number] = old
        lib = self.bank['objects'][0]['library']
        self.bank['bindings'][lib]['textures']['0'] = 'texturecube'
        with self.assertRaisesRegex(ValueError, 'texture type'): self.check()

    def test_compute_write_access_is_checked(self):
        self.access['texture'][0] = 'read'
        with self.assertRaisesRegex(ValueError, 'texture write'): self.check()
        self.access['texture'][0] = 'write'
        self.access['buffer'][1] = 'read'
        with self.assertRaisesRegex(ValueError, 'buffer write'): self.check()

    def test_foreign_route_is_rejected(self):
        self.requirements['programs'][self.ids[0]]['code_sha256'] = '9'*64
        with self.assertRaisesRegex(ValueError, 'route disagrees'): self.check()

    def test_index_must_match_the_actual_span_and_routes(self):
        body = (index.HEADER.pack(index.MAGIC, bytes.fromhex('a'*64), 2, 2)
                + index.ROUTE.pack(1,0,0) + index.ROUTE.pack(2,1,0))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'image'
            path.write_bytes(b'prefix'+body+b'suffix')
            verify._check_index(path,6,len(body),self.requirements,self.bank)
            bad = copy.deepcopy(self.bank); bad['objects'][0]['ids'] = [self.ids[1]]
            with self.assertRaisesRegex(ValueError, 'routes differ'):
                verify._check_index(path,6,len(body),self.requirements,bad)
            with self.assertRaises(ValueError):
                verify._check_index(path,6,len(body)-1,self.requirements,self.bank)


if __name__ == '__main__':
    unittest.main()
