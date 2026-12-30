# SPDX-License-Identifier: GPL-2.0-or-later
"""Capture-free fragment candidates and their draw-time compatibility inputs."""
import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    'static_fragment', Path(__file__).resolve().parents[1] / 'packaging/ios/static_fragment.py')
fragment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fragment)


def aligned(size):
    return (size + 3) & ~3


def headers(usage=(), vs_exports=((4, 2),), ps_inputs=(0x0404,)):
    vs = bytearray(aligned(40 + 2*len(vs_exports)))
    vs[37] = len(vs_exports)
    struct.pack_into('<II', vs, 8, len(vs), 0xffffffff)
    for i, row in enumerate(vs_exports):
        vs[40+2*i:42+2*i] = bytes(row)
    ps = bytearray(aligned(60 + 4*len(usage) + 2*len(ps_inputs)))
    ps[3], ps[56] = len(usage), len(ps_inputs)
    struct.pack_into('<II', ps, 8, len(ps), 0xffffffff)
    struct.pack_into('<10I', ps, 16, 0, 0, 1, 4, 2, 2, len(ps_inputs), 0, 1, 0)
    for i, row in enumerate(usage):
        ps[60+4*i:64+4*i] = bytes(row)
    for i, semantic in enumerate(ps_inputs):
        struct.pack_into('<H', ps, 60+4*len(usage)+2*i, semantic)
    return bytes(vs), bytes(ps)


def job(usage=(), vs_exports=((4, 2),), ps_inputs=(0x0404,)):
    vs, ps = headers(usage, vs_exports, ps_inputs)
    code = struct.pack('<6I', 0xbeeb03ff, 2, 0x7e0002f0,
                       0xf8001881, 0, 0xbf810000)
    return dict(id='0000000000000001', stage='fragment', vs_header=vs, ps_header=ps,
                code=code, code_sha256=hashlib.sha256(code).hexdigest(),
                abi_sha256=hashlib.sha256(ps[16:]).hexdigest(),
                technique=dict(vertex='0000000000000002', fragment='0000000000000001',
                               textures=[[2, 22], [3, 25]]),
                semantics={'22': {'shape': 'texturecube'}, '25': {'shape': 'texture3d'}})


class PrebakeFragmentTests(unittest.TestCase):
    def test_semantics_are_linked_and_packed_forms_rejected(self):
        vs, ps = headers(vs_exports=((4, 2),), ps_inputs=(0x0404, 0x0305, 0x1004))
        self.assertEqual(fragment._pixel_inputs(vs, ps), [0x402, 0x320, 0x22])
        vs, ps = headers(vs_exports=((4, 0xc2),))
        with self.assertRaisesRegex(fragment.Unsupported, 'packed vertex'):
            fragment._pixel_inputs(vs, ps)
        vs, ps = headers(ps_inputs=(0xe004,))
        with self.assertRaisesRegex(fragment.Unsupported, 'packed pixel'):
            fragment._pixel_inputs(vs, ps)
        vs, ps = headers(vs_exports=((4, 1), (4, 2)))
        with self.assertRaisesRegex(fragment.Unsupported, 'ambiguous'):
            fragment._pixel_inputs(vs, ps)

    def test_memory_uses_declared_slots_and_eud(self):
        usage = [(0x1b, 1, 2, 0), (0, 2, 4, 3), (0x13, 0, 12, 16),
                 (1, 2, 16, 0), (2, 0, 20, 0), (0, 3, 24, 3)]
        j = job(usage)
        user, eud, images, samplers = fragment._candidate_memory(
            j['ps_header'], j['technique'], j['semantics'])
        self.assertFalse(any(samplers))
        self.assertEqual(user[2:4], [0x100000, 0])
        self.assertEqual(user[12:14], [0x200000, 0])
        self.assertEqual(user[7] >> 28, 11)   # slot 2 is a cube
        self.assertEqual(eud[3], 0)           # sampler
        self.assertEqual(eud[4:8], [0x10000, 16 << 16, 256, 0x77fac])
        self.assertEqual(eud[11] >> 28, 10)   # slot 3 is 3D
        self.assertEqual(images[2*8+3] >> 28, 11)
        self.assertEqual(images[3*8+3] >> 28, 10)
        self.assertEqual(images[4*8+3] >> 28, 9)  # guarded 2D candidate

    def test_flat_sampler_pointer_is_distinct_from_resource_table(self):
        j = job([(0x13, 0, 12, 16), (0x15, 2, 10, 16)])
        user, _, images, samplers = fragment._candidate_memory(
            j['ps_header'], j['technique'], j['semantics'], 'degamma')
        self.assertEqual(user[10:14], [0x300000, 0, 0x200000, 0])
        self.assertEqual(images[2*8+3] >> 28, 11)
        self.assertEqual(samplers, [1 << 20, 0, 0, 0] * 64)

    def test_hero_mode_needs_the_linked_pair_and_a_color_export(self):
        with mock.patch.object(sys, 'path', [str(Path(fragment.__file__).parent), *sys.path]):
            from prebake_shaders import modes
        j = job()
        normal = ['unorm', 'srgb']
        self.assertEqual(list(modes(j, [], {})), normal)
        j['id'] = j['technique']['fragment'] = '3e8ae3f5f3186ce0'
        self.assertEqual(list(modes(j, [], {})), normal)
        j['technique']['vertex'] = '3e8ae3f5a3a4414c'
        self.assertEqual(list(modes(j, [], {})), normal + [fragment.HERO_MSAA])
        j['ps_header'] = j['ps_header'][:28] + bytes(4) + j['ps_header'][32:]
        self.assertEqual(list(modes(j, [], {})), ['unorm'])

    def test_combat_image_in_table_and_extended_user_data(self):
        for direct in (True, False):
            usage = [(0x1b, 1, 2, 0), (1, 2, 4, 0), (1, 3, 8, 0),
                     (1, 4, 16, 0), (0, 5, 20, 3) if direct else (0x13, 0, 12, 16)]
            j = job(usage)
            j['id'] = j['technique']['fragment'] = '0674f5cf0c68fe72'
            j['technique']['vertex'] = '0674f5cf46a92be8'
            j['technique']['textures'].append([5, 38])
            j['semantics']['38'] = {'shape': 'texture2d'}
            material = fragment.combat_material(j)
            self.assertEqual(material, ((3, 4), 5))
            args = j['ps_header'], j['technique'], j['semantics']
            user, eud, images, samplers = fragment._candidate_memory(*args)
            user[8] = eud[0] = 1 << 20
            if direct:
                eud[7] = (14 << 28) | (1 << 16) | 0xfac
            else:
                images[5*8+3] = (14 << 28) | (1 << 16) | 0xfac
            self.assertEqual(fragment._candidate_memory(*args, combat=material),
                             (user, eud, images, samplers))
            with self.assertRaisesRegex(fragment.Unsupported, 'combat multisample bindings'):
                fragment._candidate_memory(headers(usage[:-1])[1], *args[1:], combat=material)
            j['semantics']['38']['shape'] = 'texturecube'
            with self.assertRaisesRegex(fragment.Unsupported, 'combat multisample bindings'):
                fragment._candidate_memory(*args, combat=material)

    def test_hero_multisample_candidate(self):
        usage = [(0x1b, 1, 2, 0), (1, 2, 4, 0), (1, 3, 8, 0), (0x13, 0, 12, 16),
                 (1, 4, 16, 0), (1, 5, 20, 0), (1, 6, 24, 0), (1, 9, 28, 0)]
        j = job(usage)
        j['technique']['textures'].append([11, 38])
        j['semantics']['38'] = {'shape': 'texture2d'}
        args = j['ps_header'], j['technique'], j['semantics']
        user, eud, images, samplers = fragment._candidate_memory(*args)
        self.assertEqual(images[11*8+3] >> 28, 9)
        images[11*8+3] = (14 << 28) | (1 << 16) | 0xfac
        user[4] = eud[4] = eud[8] = eud[12] = 1 << 20
        self.assertEqual(fragment._candidate_memory(*args, hero_msaa=True),
                         (user, eud, images, samplers))
        self.assertEqual(j['semantics']['38']['shape'], 'texture2d')
        with self.assertRaisesRegex(fragment.Unsupported, 'multisample program'):
            fragment.prebake(None, dict(j, fragment_mode=fragment.HERO_MSAA), None)
        for bad in (usage[:-1], usage[:3]+usage[4:]):
            with self.assertRaisesRegex(fragment.Unsupported, 'multisample bindings'):
                fragment._candidate_memory(headers(bad)[1], *args[1:], hero_msaa=True)
        j['semantics']['38']['shape'] = 'texturecube'
        with self.assertRaisesRegex(fragment.Unsupported, 'multisample bindings'):
            fragment._candidate_memory(*args, hero_msaa=True)

    def test_combat_sampler_candidates_preserve_linear_inputs(self):
        with mock.patch.object(sys, 'path', [str(Path(fragment.__file__).parent), *sys.path]):
            from prebake_shaders import modes
        for owner, suffix, slots in (('7ad66156', '444ed1ca', (2, 5)),
                                     ('ef55224a', '444ed1ca', (2, 5)),
                                     ('b03a4e72', '7e41777b', (2, 5, 6)),
                                     ('1761ffe4', '7e41777b', (2, 5, 6))):
            usage = [(0x1b, 1, 2, 0), (1, 2, 4, 0), (1, 3, 8, 0),
                     (1, 4, 16, 0), (1, 5, 20, 0)]
            if 6 in slots:
                usage.append((1, 6, 24, 0))
            j = job(usage)
            j['id'] = j['technique']['fragment'] = owner + suffix
            self.assertEqual(list(modes(j, [], {})), ['unorm', 'srgb'])
            with self.assertRaisesRegex(fragment.Unsupported, 'combat sampler program'):
                fragment.prebake(None, dict(j, fragment_mode=fragment.COMBAT_SRGB), None)
            j['technique']['vertex'] = owner + '8634f5c0'
            self.assertEqual(list(modes(j, [], {})), ['unorm', 'srgb', fragment.COMBAT_SRGB])
            material = fragment.combat_material(j)
            self.assertEqual(material, (slots, None))
            args = j['ps_header'], j['technique'], j['semantics']
            user, eud, images, samplers = fragment._candidate_memory(*args)
            user[4] = eud[4] = 1 << 20
            if 6 in slots:
                eud[8] = 1 << 20
            self.assertEqual(fragment._candidate_memory(*args, combat=material),
                             (user, eud, images, samplers))
            with self.assertRaisesRegex(fragment.Unsupported, 'combat sampler bindings'):
                fragment._candidate_memory(headers(usage[:-1])[1], *args[1:], combat=material)
            j['ps_header'] = j['ps_header'][:28] + bytes(4) + j['ps_header'][32:]
            self.assertEqual(list(modes(j, [], {})), ['unorm'])

    def test_combat_overlay_checks_each_link_before_grouping(self):
        with mock.patch.object(sys, 'path', [str(Path(fragment.__file__).parent), *sys.path]):
            from prebake_shaders import combat_groups
        original = '15734c2a1f9c9782'
        alias = 'c62487b01f9c9782'
        program = dict(inputs_sha256='c' * 64, usage=[])
        required = dict(programs={original: program, alias: program})

        def linked(ident, vertex):
            j = job()
            j['id'] = j['technique']['fragment'] = ident
            j['technique']['vertex'] = vertex
            return j

        good = linked(original, '15734c2a8634f5c0')
        other = linked(alias, 'c62487b08634f5c0')
        jobs = {original: good, alias: other}
        result = combat_groups(jobs, required, [original])
        self.assertEqual([row for _, row in result], [(good, [original])])
        result = combat_groups(jobs, required, [original, alias])
        self.assertEqual([row for _, row in result], [(good, [original]), (other, [alias])])
        other['technique']['vertex'] = good['technique']['vertex']
        with self.assertRaisesRegex(ValueError, alias):
            combat_groups(jobs, required, [original, alias])
        good['ps_header'] = good['ps_header'][:28] + bytes(4) + good['ps_header'][32:]
        with self.assertRaisesRegex(ValueError, original):
            combat_groups(jobs, required, [original])

    def test_combat_overlay_only_writes_a_complete_new_bank(self):
        with mock.patch.object(sys, 'path', [str(Path(fragment.__file__).parent), *sys.path]):
            import prebake_shaders as pb
        from contextlib import ExitStack, redirect_stdout
        import io
        import json

        ident = '15734c2a1f9c9782'
        j = job()
        j['id'] = j['technique']['fragment'] = ident
        j['technique']['vertex'] = '15734c2a8634f5c0'
        required = dict(sha256='a' * 64, semantics={}, eboot_sha256=pb.batch.digest(b'boot'),
                        programs={ident: dict(stage='fragment', inputs_sha256='b' * 64, usage=[])})
        alias = 'c62487b01f9c9782'
        other = dict(j, id=alias, technique=dict(j['technique'], vertex='c62487b08634f5c0', fragment=alias))
        required['programs'][alias] = required['programs'][ident]
        with tempfile.TemporaryDirectory() as td, ExitStack() as stack:
            base = Path(td)
            args = types.SimpleNamespace(out=base / 'out', eboot=base / 'boot', deps=base,
                                         requirements=base / 'required.json', stage='all', limit=None,
                                         jobs=1, combat_fragment=[ident, ident])
            args.eboot.write_bytes(b'boot')
            stack.enter_context(redirect_stdout(io.StringIO()))

            def patch(target, name, **options):
                return stack.enter_context(mock.patch.object(target, name, **options))

            patch(pb.batch.requirements, 'load', return_value=required)
            patch(pb.batch.requirements, 'semantics', return_value={})
            prepare = patch(pb.batch, 'prepare', return_value=({ident: j}, {}, {}))
            patch(pb.batch, 'available_sources', return_value={})
            patch(pb, 'bridge', return_value=lambda *_: b'metal')
            patch(pb.static_fragment, 'build')
            for path in (base / 'shaders-macosx/gcn/libgcn_recompiler.a', base / 'lib'):
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(b'data')
            compile_metal = patch(pb, 'PrebakeMetal').return_value.compile
            compile_metal.return_value = base / 'lib'
            translate = patch(pb, 'translated', return_value=(base / 'blob', b'code'))
            write = patch(pb.index, 'write', side_effect=lambda p, *_: p.write_bytes(b'bank'))

            args.limit = 1
            with self.assertRaisesRegex(ValueError, 'limit'):
                pb.run(args)
            args.limit = None
            args.combat_fragment = ['not-in-manifest']
            with self.assertRaisesRegex(ValueError, 'Unknown fragment'):
                pb.run(args)
            prepare.assert_not_called()
            args.combat_fragment = [ident, alias]
            prepare.return_value = ({ident: j}, {alias: 'Source digest mismatch'}, {})
            with self.assertRaisesRegex(ValueError, alias + ' .*Source digest mismatch'):
                pb.run(args)
            compile_metal.assert_not_called()
            write.assert_not_called()
            prepare.return_value = ({ident: j, alias: other}, {}, {})
            compile_metal.side_effect = [base / 'lib', ValueError('compiler failure')]
            self.assertEqual(pb.run(args), 1)
            write.assert_not_called()
            self.assertFalse((args.out / 'prebake.bin').exists())
            self.assertIn('compiler failure', (args.out / 'prebake.json').read_text())
            args.combat_fragment = [ident, ident]
            prepare.return_value = ({ident: j}, {}, {})
            compile_metal.side_effect = None
            self.assertEqual(pb.run(args), 0)
            self.assertEqual(prepare.call_args.args[1], [ident])
            self.assertIsNone(prepare.call_args.kwargs['on_verified'])
            self.assertEqual(translate.call_args.args[2]['fragment_mode'], fragment.COMBAT_SRGB)
            self.assertEqual(write.call_count, 1)
            report = json.loads((args.out / 'prebake.json').read_text())
            self.assertEqual(report['modes'], {fragment.COMBAT_SRGB: 1})
            self.assertEqual(report['combat_fragments'], [ident])
            with self.assertRaisesRegex(ValueError, 'separate output'):
                pb.run(args)

    def test_reject_unsafe_or_ambiguous_resource_layout(self):
        bad = [
            [(0x1b, 1, 2, 0), (0, 2, 4, 3), (1, 3, 8, 0)],
            [(0, 2, 12, 3)],  # straddles registers and EUD
            [(1, 2, 16, 0)],  # no EUD pointer
            [(0x1b, 1, 2, 0), (0x1b, 1, 6, 0)],
            [(0x15, 2, 10, 16), (0x13, 1, 10, 16)],
            [(0x15, 2, 10, 16), (0x15, 1, 12, 16)],
            [(0x15, 2, 10, 0)],
            [(0x16, 2, 10, 16)],
        ]
        for usage in bad:
            with self.subTest(usage=usage):
                j = job(usage)
                with self.assertRaises(fragment.Unsupported):
                    fragment._candidate_memory(j['ps_header'], j['technique'], j['semantics'])
        j = job()
        j['technique']['textures'].append([2, 25])
        with self.assertRaisesRegex(fragment.Unsupported, 'conflicting'):
            fragment._candidate_memory(j['ps_header'], j['technique'], j['semantics'])

    def test_prebake_returns_blob_and_preserves_legacy_mode(self):
        j = job([(0x1b, 1, 2, 0), (0, 2, 4, 3), (1, 2, 16, 0)])
        with tempfile.TemporaryDirectory() as directory:
            def run(argv, **kwargs):
                self.assertEqual(argv[1], '--prebake')
                params = Path(argv[-2]).read_bytes()
                self.assertEqual(params[:16], b'G3SF\x03\0\0\0'+b'\0'*8)
                self.assertEqual(struct.unpack_from('<I', params, 16+2*4)[0], 0x100000)
                self.assertEqual(struct.unpack_from('<I', params, 16+16*4)[0], 0x402)
                Path(argv[-1]).write_bytes(b'GCNS' + b'\0'*20)
                return types.SimpleNamespace(returncode=0, stderr=b'')
            with mock.patch.object(fragment.subprocess, 'run', side_effect=run):
                self.assertEqual(fragment.prebake(Path('/compiler'), j, Path(directory)),
                                 b'GCNS' + b'\0'*20)

    def test_srgb_and_sampler_variants_are_explicit(self):
        j = job([(0x1b, 1, 2, 0), (1, 2, 16, 0)])
        j['fragment_mode'] = {'color': 'srgb', 'sampler': 'degamma-unnorm', 'samples': 4}
        with tempfile.TemporaryDirectory() as directory:
            def run(argv, **kwargs):
                params = Path(argv[-2]).read_bytes()
                self.assertEqual(struct.unpack_from('<III', params, 4), (3, 1, 2))
                eud_start = 16 + 16*4 + 32*4
                self.assertEqual(struct.unpack_from('<I', params, eud_start)[0],
                                 (1 << 20) | (1 << 15))
                Path(argv[-1]).write_bytes(b'GCNS' + b'\0'*20)
                return types.SimpleNamespace(returncode=0, stderr=b'')
            with mock.patch.object(fragment.subprocess, 'run', side_effect=run):
                fragment.prebake(Path('/compiler'), j, Path(directory))
        for mode in ('unsupported', {'samples': 3}, {'color': []}, {'sampler': []}, {'extra': 1}):
            j = job()
            j['fragment_mode'] = mode
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                with mock.patch.object(fragment.subprocess, 'run') as run:
                    with self.assertRaises(fragment.Unsupported):
                        fragment.prebake(Path('/compiler'), j, Path(directory))
                    run.assert_not_called()

    def test_bad_code_header_and_compiler_output_fail_closed(self):
        cases = []
        j = job(); j['code'] += b'\0\0\0\0'; cases.append(j)
        j = job(); j['abi_sha256'] = '0'*64; cases.append(j)
        j = job(); j['technique']['fragment'] = '0000000000000003'; cases.append(j)
        j = job(); ps = bytearray(j['ps_header']); struct.pack_into('<I', ps, 40, 2)
        j['ps_header'] = bytes(ps); cases.append(j)
        for j in cases:
            with self.subTest(j=j), tempfile.TemporaryDirectory() as directory:
                with mock.patch.object(fragment.subprocess, 'run') as run:
                    with self.assertRaises(fragment.Unsupported):
                        fragment.prebake(Path('/compiler'), j, Path(directory))
                    run.assert_not_called()
        with tempfile.TemporaryDirectory() as directory:
            def run(argv, **kwargs):
                Path(argv[-1]).write_bytes(b'not serialized')
                return types.SimpleNamespace(returncode=0, stderr=b'')
            with mock.patch.object(fragment.subprocess, 'run', side_effect=run):
                with self.assertRaisesRegex(fragment.Unsupported, 'invalid serialized'):
                    fragment.prebake(Path('/compiler'), job(), Path(directory))


@unittest.skipUnless(sys.platform == 'darwin' and platform.machine() == 'arm64' and
                     os.getenv('GOW3_TEST_PLAY_DEPS'), 'requires macOS ARM64 and GOW3_TEST_PLAY_DEPS')
class NativeFragmentRoundtrip(unittest.TestCase):
    def test_serialized_candidates_require_their_actual_state(self):
        # Program from gcn-recompiler's public self-test: interpolate, sample,
        # export. No game data, and no guest register capture.
        words = [0xbeeb03ff, 7, 0xc8080000, 0xc8090001, 0xc80c0100, 0xc80d0101,
                 0xc8100200, 0xc8110201, 0xc8140300, 0xc8150301, 0xf0804f00,
                 0x00610602, 0xbf8c0000, 0xf800180f, 0x09080706, 0xbf810000]
        j = job([(0, 2, 4, 3), (1, 2, 12, 0)], vs_exports=((4, 0),), ps_inputs=(4,))
        j['code'] = struct.pack('<16I', *words)
        j['code_sha256'] = hashlib.sha256(j['code']).hexdigest()
        ps = bytearray(j['ps_header'])
        struct.pack_into('<10I', ps, 16, 2, 32, 0, 9, 2, 2, 1, 0, 0, 0)
        j['ps_header'] = bytes(ps)
        j['abi_sha256'] = hashlib.sha256(ps[16:]).hexdigest()
        j['technique']['textures'] = [[2, 0]]
        j['semantics'] = {'0': {'shape': 'texture2d'}}
        check_source = r"""
#define main g3_fragment_tool_main
#include "gcn_static_fragment.cpp"
#undef main
#include <gcn_recompiler.h>
#include <cassert>
#include <fstream>
#include <iterator>
#include <vector>
int main(int argc, char** argv) {
  assert(argc == 3);
  // The snapshot reader also probes aligned 256-byte blocks.  A completely
  // unmapped block must fail rather than leaving a zero-filled candidate.
  SyntheticMemory memory{}; uint8_t scratch[256]{};
  assert(readSynthetic(&memory, 0x100000, scratch, sizeof(scratch)) && !memory.failed);
  assert(!readSynthetic(&memory, 0x101000, scratch, sizeof(scratch)) && memory.failed);
  std::ifstream f(argv[1], std::ios::binary);
  std::vector<char> blob((std::istreambuf_iterator<char>(f)), {});
  gcn_shader* shader = nullptr;
  char err[1024]{};
  assert(gcn_shader_deserialize(blob.data(), blob.size(), 0x300000, &shader, err,
                                sizeof(err)) == GCN_OK && shader);
  gcn_shader_info info{}; gcn_shader_get_info(shader, &info);
  assert(info.num_images == 1 && info.num_samplers == 1 && !info.translation_failed);
  gcn_runtime_info rt{};
  rt.hw_stage = GCN_HW_PS; rt.sw_stage = GCN_SW_FRAGMENT;
  rt.num_allocated_vgprs = 12; rt.num_user_data = 16;
  rt.fs.en_flags = rt.fs.addr_flags = 2; rt.fs.num_inputs = 1;
  rt.fs.num_samples = 1;
  rt.fs.color_buffers[0] = {10, static_cast<unsigned char>(argv[2][0] == 's' ? 9 : 0),
                             0, 9, 0, {6, 5, 4, 7}};
  uint32_t ud[16]{};
  ud[4] = 0x4000; ud[5] = 0xa00000; ud[7] = 0x90000fac;
  auto match = [&] { return gcn_shader_is_compatible(shader, ud, &rt, nullptr, nullptr); };
  assert(match());
  ud[4] = 0x5000; assert(match()); // same type at another address
  ud[7] = 0xd0000fac; ud[8] = 1; assert(!match()); // array texture
  ud[7] = 0x90000fac; ud[8] = 0;
  rt.fs.inputs[0].param_index = 1; assert(!match());
  rt.fs.inputs[0].param_index = 0;
  rt.fs.color_buffers[0].num_format = argv[2][0] == 's' ? 0 : 9; assert(!match());
  gcn_shader_destroy(shader);
}
"""
        deps = Path(os.environ['GOW3_TEST_PLAY_DEPS']).resolve()
        source = deps / 'ps4-native-mac'
        library = deps / 'shaders-macosx/gcn'
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            compiler = fragment.build(source, library, base / 'compiler')
            checker = base / 'check'
            (base / 'check.cpp').write_text(check_source)
            subprocess.run(['clang++', '-std=c++20', '-O2', '-I',
                            str(source / '3rdparty/gcn-recompiler/include'),
                            '-I', str(Path(__file__).resolve().parents[1] / 'packaging/ios'),
                            str(base / 'check.cpp'), str(library / 'libgcn_recompiler.a'),
                            '-o', str(checker)], check=True)
            for mode in ('unorm', 'srgb'):
                j['fragment_mode'] = mode
                destination = base / mode
                destination.mkdir()
                blob = fragment.prebake(compiler, j, destination)
                (base / (mode + '.gcns')).write_bytes(blob)
                subprocess.run([checker, base / (mode + '.gcns'), mode], check=True)

            # A captured sampler change must regenerate the same shader as
            # compiling that specialization directly, even with one library.
            import ctypes
            import prebake_shaders
            import spartan_pso
            import spartan_shaders
            spartan_pso.build_tools(base, deps)
            bridge = base/'fragment.dylib'
            source = prebake_shaders.source_reader(bridge)
            specialize = spartan_shaders.compiler(bridge)
            pid = int(j['id'], 16)
            out = spartan_shaders.Output()

            def convert(data, fmt, second=0):
                return specialize(blob, len(blob), pid, pid, j['code'], len(j['code']),
                                  data, len(data), fmt, second, ctypes.byref(out))

            initial = (base/'srgb/job.bin').read_bytes()[16:80]
            self.assertEqual(convert(initial, 80), 0)
            self.assertEqual(convert(initial, 81), 1)
            direct = base/'direct'
            direct.mkdir()
            j['fragment_mode'] = dict(color='srgb', sampler='degamma')
            expected = fragment.prebake(compiler, j, direct)
            captured = (direct/'job.bin').read_bytes()[16:80]
            self.assertNotEqual(initial, captured)
            self.assertEqual(convert(captured, 81), 2, out.error)
            self.assertFalse(out.single)
            self.assertFalse(out.changed_view)
            self.assertEqual(source(expected, j), out.source)
            self.assertEqual(source(ctypes.string_at(out.blob, out.size), j), out.source)
            self.assertEqual(convert(captured[:60], 81), -1)

            # A declared second export can be disabled by the pipeline.
            # Check the resulting GCN runtime against the one-target registers.
            dual = base/'dual'
            dual.mkdir()
            struct.pack_into('<I', ps, 28, 0x99)
            j['ps_header'] = bytes(ps)
            j['abi_sha256'] = hashlib.sha256(ps[16:]).hexdigest()
            j['fragment_mode'] = 'srgb'
            blob = fragment.prebake(compiler, j, dual)
            self.assertEqual(convert(initial, 81, 81), 1, out.error)
            self.assertEqual(convert(initial, 81), 2, out.error)
            (base/'single.gcns').write_bytes(ctypes.string_at(out.blob, out.size))
            subprocess.run([checker, base/'single.gcns', 'srgb'], check=True)


if __name__ == '__main__':
    unittest.main()
