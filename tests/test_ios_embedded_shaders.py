# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic executable tables, mutations and guarded candidate selection."""
import copy
import hashlib
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'packaging/ios'))
import embedded_shaders as embedded
import prebake_embedded as prebake
import static_vertex
import static_fragment


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fixture():
    # A made-up ELF image: one graphics pair plus a compute program. These
    # bytes are only parser fixtures; they are not functional game shaders.
    data = bytearray(0x4000)
    base = 0x100
    def put(at, value):
        struct.pack_into('<I', data, at, value)
    put(base, 2); put(base + 4, 12); put(base + 8, 44)
    for group, headers in ((base + 12, (0x200, 0x280)), (base + 44, (0x300, 0))):
        put(group, 1); put(group + 4, group + 8 - base)
        for n, header in enumerate(headers):
            put(group + 8 + 4*n, header - base - 4 if header else 0)
    specs = [
        ('0000000000000001', 1, 0x2000, 0x280, []),
        ('0000000000000002', 0, 0x2100, 0x200, [[2, 0, 4, 0]]),
        ('0000000000000003', 4, 0x2200, 0x300, [[10, 0, 0, 1]]),
    ]
    programs = {}
    for ident, stage, code, header, usage in specs:
        # Each payload spans code + input gap + the complete OrbShdr footer.
        put(code, 0xbeeb03ff); put(code + 4, 3); put(code + 8, 0x7e000200); put(code + 12, 0xbf810000)
        footer = code + 32
        data[footer:footer + 8] = b'OrbShdr\x07'
        put(footer + 8, 16 << 8 | stage << 2)
        data[footer + 12] = 0; data[footer + 13] = len(usage)
        struct.pack_into('<Q', data, footer + 16, int(ident, 16))
        for i, item in enumerate(usage):
            data[footer - len(usage)*4 + i*4:footer - len(usage)*4 + i*4 + 4] = bytes(item)
        fixed = 60 if stage == 0 else 40
        size = fixed + len(usage)*4
        put(header - 4, size//4)
        put(header, 60 | len(usage) << 24)
        put(header + 8, (code - 0x2000)//256)
        put(header + 12, 0xffffffff)
        if stage == 4:
            struct.pack_into('<3I', data, header + 24, 8, 8, 1)
        for i, item in enumerate(usage):
            data[header + fixed + 4*i:header + fixed + 4*i + 4] = bytes(item)
        programs[ident] = dict(stage={0:'fragment', 1:'vertex', 4:'compute'}[stage], length=16,
            code_sha256=digest(data[code:code+16]), inputs_sha256=digest(data[code+16:footer]),
            sites=[dict(file='eboot.bin', offset=code, package=None, scope='base')])
    raw = bytes(data)
    required = dict(eboot_sha256=digest(raw), semantics={}, programs=programs, conflicts=[],
                    files=[dict(path='eboot.bin', size=len(raw), sha256=digest(raw))])
    segments = [dict(type=1, flags=2, offset=0, vaddr=0x1000, filesz=len(raw))]
    return raw, required, segments


def recover_fixture(raw, required, segments):
    with patch.object(embedded.requirements, 'semantics', return_value={}), \
         patch.object(embedded.requirements, 'parse_self', return_value=(bytearray(raw), None, segments, None, None)):
        return embedded.recover(raw, required)


def resnapshot(raw, required):
    # Model a rewritten outer receipt while retaining the independent program
    # inventory; inner bytecode and header checks must still reject mutation.
    result = copy.deepcopy(required)
    result['eboot_sha256'] = digest(raw)
    result['files'][0]['sha256'] = digest(raw)
    return result


class EmbeddedShadersTests(unittest.TestCase):
    def test_pair_and_compute_thread_recovery(self):
        raw, required, segments = fixture()
        result = recover_fixture(raw, required, segments)
        lookup = embedded.by_id(result)
        self.assertEqual(set(lookup), {'0000000000000001','0000000000000002','0000000000000003'})
        vs = lookup['0000000000000001']; ps = lookup['0000000000000002']; cs = lookup['0000000000000003']
        self.assertEqual(vs['occurrences'][0]['linked_ids'], [ps['id']])
        self.assertEqual(ps['usage'], [[2, 0, 4, 0]])
        self.assertEqual(cs['occurrences'][0]['threads'], [8, 8, 1])
        occurrence = ps['occurrences'][0]
        self.assertNotEqual(occurrence['raw_header'][8:12], occurrence['header'][8:12])
        self.assertEqual(struct.unpack_from('<I', occurrence['header'], 8)[0], len(occurrence['header']))
        self.assertEqual(occurrence['raw_header'][16:], occurrence['header'][16:])
        summary = embedded.summary(result)
        self.assertEqual(summary['stage_occurrences'], {'fragment':1,'vertex':1,'compute':1})
        self.assertEqual(summary['program_count'], 3)

    def test_executable_and_program_mutations_fail_closed(self):
        raw, required, segments = fixture()
        bad = bytearray(raw); bad[0x2108] ^= 1
        with self.assertRaisesRegex(ValueError, 'executable|Executable'):
            recover_fixture(bytes(bad), required, segments)
        with self.assertRaisesRegex(ValueError, 'inventory'):
            recover_fixture(bytes(bad), resnapshot(bytes(bad), required), segments)
        missing = copy.deepcopy(required); del missing['programs']['0000000000000002']
        with self.assertRaisesRegex(ValueError, 'Unexpected'):
            recover_fixture(raw, missing, segments)
        wrong = copy.deepcopy(required); wrong['programs']['0000000000000002']['stage'] = 'vertex'
        with self.assertRaisesRegex(ValueError, 'inventory'):
            recover_fixture(raw, wrong, segments)
        conflict = copy.deepcopy(required); conflict['conflicts'] = [{'id':'0000000000000001'}]
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            recover_fixture(raw, conflict, segments)

    def test_linkage_usage_and_thread_mutations_fail_closed(self):
        raw, required, segments = fixture()
        for at, value in ((0x208, 3), (0x200+60, 0xff), (0x300+24, 0)):
            bad = bytearray(raw); bad[at] = value
            with self.subTest(offset=at), self.assertRaises(ValueError):
                recover_fixture(bytes(bad), resnapshot(bytes(bad), required), segments)
        duplicate = segments + [dict(segments[0])]
        with self.assertRaisesRegex(ValueError, 'Ambiguous ELF'):
            recover_fixture(raw, required, duplicate)

    def test_unmatched_and_ambiguous_assignments_are_not_guessed(self):
        programs = {10:{'id':'a'}, 20:{'id':'b'}}
        def group(table, ident):
            return dict(table_rva=table, base_rva=1, rows=[[{'id':ident}]])
        table = {1:[group(1,'a'),group(1,'b')], 2:[group(2,'a'),group(2,'b')]}
        with self.assertRaisesRegex(ValueError, 'found 2'):
            embedded._solve(table, programs)
        with self.assertRaisesRegex(ValueError, 'found 0'):
            embedded._solve({1:[group(1,'a')]}, programs)

    def test_candidate_slots_come_from_header_and_formats_are_only_candidates(self):
        raw, required, segments = fixture()
        recovered = recover_fixture(raw, required, segments)
        tasks, unsupported = prebake.candidates(recovered, {})
        self.assertFalse(unsupported)
        self.assertEqual({job['id'] for job, _, _ in tasks}, {'0000000000000001','0000000000000002'})
        self.assertTrue(all('compute' != job['stage'] for job, _, _ in tasks))
        for job, _, candidate in tasks:
            if job['stage'] == 'vertex':
                self.assertEqual(candidate, {'vertex_float_components': {}})
            else:
                self.assertEqual(candidate, {'texture_shape_candidates': {}})

    def test_prebake_fetch_accepts_nonzero_fourth_byte_only_with_guard(self):
        h = bytearray(52); h[3] = 2; h[36] = 1
        struct.pack_into('<II',h,8,len(h),0xffffffff); struct.pack_into('<II',h,16,0xc0041,12)
        h[40:48] = bytes((0x12,0,0,0,0x17,0,2,16)); h[48:52] = bytes((0,4,4,0))
        plain = bytes(h); h[51] = 0xff; extended = bytes(h)
        with self.assertRaisesRegex(ValueError, 'semantic'):
            static_vertex._fetch(extended, static_vertex._header(extended,True))
        fetch1 = static_vertex._prebake_inputs(plain, static_vertex._header(plain,True))
        fetch2 = static_vertex._prebake_inputs(extended, static_vertex._header(extended,True))
        self.assertEqual(fetch1[3], fetch2[3])
        self.assertNotEqual(fetch1[2], fetch2[2])  # original semantic bytes are preserved

    def test_explicit_texture_candidates_cannot_override_semantics_or_slots(self):
        h = bytearray(64); h[3] = 1; h[60:64] = bytes((0,2,4,3))
        struct.pack_into('<II',h,8,len(h),0xffffffff)
        technique = {'textures': []}
        for shape, number in (('texture2d',9),('texture2darray',13),('texturecube',11)):
            user, *_ = static_fragment._candidate_memory(bytes(h),technique,{},candidate_shapes={2:shape})
            self.assertEqual(user[7] >> 28, number)
        for candidates in ({}, {1:'texture2d'}, {2:'unsupported'}, {'2':'texture2d'}):
            with self.subTest(candidates=candidates), self.assertRaises(static_fragment.Unsupported):
                static_fragment._candidate_memory(bytes(h),technique,{},candidate_shapes=candidates)
        with self.assertRaisesRegex(static_fragment.Unsupported, 'conflicts'):
            static_fragment._candidate_memory(bytes(h),{'textures':[[2,0]]},
                                              {'0':{'shape':'texturecube'}},candidate_shapes={2:'texture2d'})


# This opt-in test uses a shader from the public GCN recompiler self-test and
# generated descriptors; it never reads an executable or game asset.
import os
import platform
import subprocess
import tempfile


@unittest.skipUnless(sys.platform == 'darwin' and platform.machine() == 'arm64' and
                     os.getenv('GOW3_TEST_PLAY_DEPS'), 'requires macOS ARM64 and GOW3_TEST_PLAY_DEPS')
class EmbeddedNativeGateTests(unittest.TestCase):
    def test_generated_shader_restores_only_for_matching_program_and_state(self):
        import prebake_index as index
        import prebake_shaders
        from prebake_metal import PrebakeMetal
        from play_deps import shader_libraries
        deps = Path(os.environ['GOW3_TEST_PLAY_DEPS']).resolve()
        root = Path(__file__).resolve().parents[1]
        words = [0xbeeb03ff,7,0xc8080000,0xc8090001,0xc80c0100,0xc80d0101,
                 0xc8100200,0xc8110201,0xc8140300,0xc8150301,0xf0804f00,
                 0x00610602,0xbf8c0000,0xf800180f,0x09080706,0xbf810000]
        code = struct.pack('<16I', *words)
        vs = bytearray(44); struct.pack_into('<II',vs,8,44,0xffffffff); vs[37] = 1
        vs[40:42] = bytes((4,0))
        ps = bytearray(72); ps[3] = 2; ps[56] = 1
        struct.pack_into('<II',ps,8,72,0xffffffff)
        struct.pack_into('<10I',ps,16,2,32,0,9,2,2,1,0,0,0)
        ps[60:68] = bytes((0,2,4,3,1,2,12,0)); struct.pack_into('<H',ps,68,4)
        job = dict(id='1234567890abcdef', stage='fragment', vs_header=bytes(vs), ps_header=bytes(ps),
                   code=code, code_sha256=digest(code), abi_sha256=digest(ps[16:]),
                   technique={'vertex':'0000000000000002','fragment':'1234567890abcdef','textures':[]},
                   semantics={}, fragment_texture_shapes={2:'texture2d'}, fragment_mode='unorm')
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d); scratch = tmp/'input'; scratch.mkdir()
            compiler = static_fragment.build(deps/'ps4-native-mac',deps/'shaders-macosx/gcn',tmp/'compiler')
            blob = static_fragment.prebake(compiler,job,scratch)
            blob_path = tmp/'shader.gcns'; blob_path.write_bytes(blob)
            source = prebake_shaders.bridge(deps,tmp)(blob,job)
            library = PrebakeMetal(tmp/'metal').compile(source,'fragment')
            item = dict(id=job['id'],ids=[job['id']],stage='fragment',key='fixture',
                        blob=blob_path,blob_sha=index.sha(blob),library=library,
                        lib_sha=index.sha(library.read_bytes()),length=len(code),code_sha256=digest(code))
            bank = tmp/'bank.bin'; index.write(bank,'0'*64,[item])
            probe = tmp/'probe'
            subprocess.run(['xcrun','-sdk','macosx','clang++','-std=c++23','-O2',
                '-I',deps/'ps4-native-mac/3rdparty/gcn-recompiler/include','-I',deps/'spirv-cross',
                root/'tests/ios_embedded_prebake_probe.cpp',*shader_libraries(deps,'macosx'),
                '-framework','Foundation','-framework','Metal','-lz','-o',probe],check=True,capture_output=True)
            run = subprocess.run([probe,bank,'fragment',job['id'],scratch/'job.bin',
                                  scratch/'ps.header',scratch/'code.bin'],check=True,capture_output=True,text=True)
            self.assertIn('image3d=rejected',run.stdout)
            self.assertIn('match=yes code/identity/stage/runtime=rejected',run.stdout)

    def test_generated_vertex_rejects_changed_fetch_and_descriptor(self):
        import prebake_index as index
        import prebake_shaders
        from prebake_metal import PrebakeMetal
        from play_deps import shader_libraries
        deps = Path(os.environ['GOW3_TEST_PLAY_DEPS']).resolve()
        root = Path(__file__).resolve().parents[1]
        # Adapted from the public GCN recompiler vertex self-test: call fetch,
        # export two vectors, then stop. It contains no game instructions.
        code = struct.pack('<8I',0xbeeb03ff,3,0xbe802100,0xf800020f,
                           0x0b0a0908,0xf80008cf,0x07060504,0xbf810000)
        vs = bytearray(56); vs[3] = 2; vs[36] = 2
        struct.pack_into('<II',vs,8,len(vs),0xffffffff)
        struct.pack_into('<II',vs,16,0xc0041,12)
        vs[40:48] = bytes((0x12,0,0,0,0x17,0,2,16))
        vs[48:56] = bytes((0,4,4,0xff,1,8,4,4))
        ps = bytearray(60); struct.pack_into('<II',ps,8,len(ps),0xffffffff)
        job = dict(id='1234567890abcdef',stage='vertex',vs_header=bytes(vs),ps_header=bytes(ps),
                   code=code,code_sha256=digest(code),abi_sha256=digest(vs[16:]),
                   technique={'vertex':'1234567890abcdef','fragment':'0000000000000002',
                              'vertices':[[0,0,11],[1,0,11]]},
                   eboot=b'synthetic executable',semantics={},vertex_mode='full')
        formats = [0]*24; formats[7] = 0xfac70e
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d); scratch = tmp/'input'; scratch.mkdir()
            compiler = static_vertex.build(deps/'ps4-native-mac',deps/'shaders-macosx/gcn',tmp/'compiler')
            with patch.object(static_vertex,'_prebake_formats',return_value=formats):
                blob = static_vertex.prebake(compiler,job,scratch)
            blob_path = tmp/'shader.gcns'; blob_path.write_bytes(blob)
            source = prebake_shaders.bridge(deps,tmp)(blob,job)
            library = PrebakeMetal(tmp/'metal').compile(source,'vertex')
            item = dict(id=job['id'],ids=[job['id']],stage='vertex',key='fixture',
                        blob=blob_path,blob_sha=index.sha(blob),library=library,
                        lib_sha=index.sha(library.read_bytes()),length=len(code),code_sha256=digest(code))
            bank = tmp/'bank.bin'; index.write(bank,'0'*64,[item])
            probe = tmp/'probe'
            subprocess.run(['xcrun','-sdk','macosx','clang++','-std=c++23','-O2',
                '-I',deps/'ps4-native-mac/3rdparty/gcn-recompiler/include','-I',deps/'spirv-cross',
                root/'tests/ios_embedded_prebake_probe.cpp',*shader_libraries(deps,'macosx'),
                '-framework','Foundation','-framework','Metal','-lz','-o',probe],check=True,capture_output=True)
            header = scratch/'vs.header'; header.write_bytes(vs)
            run = subprocess.run([probe,bank,'vertex',job['id'],scratch/'job.bin',
                                  header,scratch/'code.bin'],check=True,capture_output=True,text=True)
            self.assertIn('match=yes code/identity/stage/runtime=rejected',run.stdout)


if __name__ == '__main__':
    unittest.main()
