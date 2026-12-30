# SPDX-License-Identifier: GPL-2.0-or-later
"""Contracts for GCN-backed offline vertex candidates (synthetic inputs only)."""
import hashlib
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging/ios"))
import static_vertex as vertex


def vs_header(usage):
    raw = bytearray(40 + 4 * len(usage) + 4)
    raw[3] = len(usage)
    struct.pack_into("<I", raw, 8, len(raw))
    raw[12:16] = b"\xff" * 4
    struct.pack_into("<II", raw, 16, 0xc0041, 12)
    raw[36] = 1
    for index, row in enumerate(usage):
        raw[40 + 4*index:44 + 4*index] = bytes(row)
    raw[-4:] = bytes((0, 4, 4, 0))
    return bytes(raw)


def ps_header():
    raw = bytearray(60)
    struct.pack_into("<I", raw, 8, len(raw))
    raw[12:16] = b"\xff" * 4
    return bytes(raw)


FETCH = [(0x12, 0, 0, 0), (0x17, 0, 2, 16)]
RESOURCES = [(0x1b, 1, 6, 0), (0, 0, 8, 0), (0, 1, 12, 0), (2, 0, 16, 0)]


class PrebakeVertexTests(unittest.TestCase):
    def setUp(self):
        self.ident = "0123456789abcdef"
        self.header = vs_header(FETCH + RESOURCES)
        self.code = struct.pack("<III", 0xbeeb03ff, 2, 0xbf810000)
        self.job = dict(id=self.ident, stage="vertex", vs_header=self.header,
                        ps_header=ps_header(), code=self.code, semantics={}, eboot=b"test",
                        technique=dict(vertex=self.ident, vertices=[[0, 1, 10]]),
                        code_sha256=hashlib.sha256(self.code).hexdigest(),
                        abi_sha256=hashlib.sha256(self.header[16:]).hexdigest())
        self.formats = [0] * 24
        self.formats[6] = 0x3ac70d

    def test_usage_seeds_direct_and_extended_buffers_without_touching_legacy_subset(self):
        usage = vertex._header(self.header, True)
        fetch, table, attrs, code, extension, resources = vertex._prebake_inputs(self.header, usage)
        self.assertEqual((fetch, table, attrs, extension, resources),
                         (0, 2, [(0, 4, 4, 0)], 6, [(8, 0, 0), (12, 0, 1), (16, 2, 0)]))
        self.assertTrue(code)
        with self.assertRaisesRegex(ValueError, "usage"):
            vertex._fetch(self.header, usage)  # legacy output has no buffer-specialization gate

    def test_reject_ambiguous_pointers_and_unsupported_resource_types(self):
        cases = [
            (FETCH + [(2, 0, 8, 1)], "resource usage"),
            (FETCH + [(3, 0, 8, 0)], "resource usage"),
            (FETCH + [(2, 0, 2, 0)], "Overlapping"),
            (FETCH + [(2, 0, 14, 0)], "Overlapping"),
            (FETCH + [(2, 0, 16, 0)], "extended"),
            (FETCH + [(0x1b, 1, 2, 0)], "extended"),
            (FETCH + [(0x1b, 1, 6, 0), (0x1b, 2, 4, 0)], "Ambiguous"),
            (FETCH + [(0x1b, 1, 6, 0), (2, 0, 16, 0), (0, 0, 18, 0)], "extended"),
        ]
        for usage, reason in cases:
            with self.subTest(usage=usage):
                header = vs_header(usage)
                with self.assertRaisesRegex(ValueError, reason):
                    vertex._prebake_inputs(header, vertex._header(header, True))

    def test_prebake_returns_only_compiler_blob_and_preserves_seed(self):
        def compile_fake(args, **kwargs):
            self.assertEqual(args[1], "--prebake")
            params = Path(args[2]).read_bytes()
            head = struct.unpack_from("<4sIQ8I16I", params)
            self.assertEqual(head[:11], (b"G3SB", 3, int(self.ident, 16), 0xc0041, 12,
                                         0, 2, 1, 6, 6, 3))
            self.assertEqual(struct.unpack_from("<3I", params, 112),
                             (8 | 48 << 24, 12 | 1 << 16 | 64 << 24, 16 | 2 << 8 | 16 << 24))
            self.assertEqual(Path(args[3]).read_bytes(), self.code)
            Path(args[4]).write_bytes(b"fake serialized shader")
            return SimpleNamespace(returncode=0, stderr="")

        with tempfile.TemporaryDirectory() as root, \
                patch.object(vertex, "_prebake_formats", return_value=self.formats), \
                patch.object(vertex.subprocess, "run", side_effect=compile_fake):
            path = Path(root)
            (path / "compiler").touch()
            (path / "scratch").mkdir()
            result = vertex.prebake(path / "compiler", self.job, path / "scratch")
        self.assertEqual(result, b"fake serialized shader")

    def test_captured_fetch_order_and_buffer_stride(self):
        flat = bytearray(80)
        for slot, stride in [(8, 64), (12, 64), (16, 16)]:
            struct.pack_into("<4I", flat, slot*4, 4, stride << 16, 10,
                             0x20077fac if stride == 16 else 0x20027204)
        self.assertEqual(vertex._resource_word(8, 0, 0, flat) >> 24, 64)
        self.assertEqual(vertex._resource_word(8, 0, 0, None) >> 24, 48)
        program = dict(self.job, length=len(self.code))
        args = (None, None, self.ident, self.header, self.code, program)
        with patch.object(vertex, "_serialize_vertex") as serialize:
            vertex.prebake_captured(*args, [(1234, 20 << 16, 3, 0x2005f22c)], flat)
            self.assertEqual(serialize.call_args.args[6], [0x5f22c] + [vertex._NULL_WORD]*15)
            with self.assertRaisesRegex(ValueError, "count"):
                vertex.prebake_captured(*args, [], flat)
        with self.assertRaisesRegex(ValueError, "placement"):
            vertex._resource_word(16, 2, 0, flat[:64])
        flat[8*4] = 1
        with self.assertRaisesRegex(ValueError, "format"):
            vertex._resource_word(8, 0, 0, flat)

    def test_reject_mismatched_code_and_header_before_invoking_compiler(self):
        for change, message in (({"code_sha256": "0"*64}, "code_sha256"),
                                ({"abi_sha256": "0"*64}, "abi_sha256")):
            with self.subTest(change=change), patch.object(vertex.subprocess, "run") as run:
                with self.assertRaisesRegex(ValueError, message):
                    vertex.prebake(Path("unused"), dict(self.job, **change), Path("unused"))
                run.assert_not_called()

    def test_rigid_uses_null_descriptors_only_for_declared_skinning_sources(self):
        technique = {"vertices": [[0, 1, 10], [1, 8, 10], [2, 10, 10]]}
        full = vertex._prebake_vertex_words(technique, self.formats, "full")
        rigid = vertex._prebake_vertex_words(technique, self.formats, "rigid")
        self.assertNotEqual(full[1], vertex._NULL_WORD)
        self.assertNotEqual(full[2], vertex._NULL_WORD)
        self.assertEqual(rigid[0], full[0])
        self.assertEqual(rigid[1:3], [vertex._NULL_WORD, vertex._NULL_WORD])
        self.assertEqual(rigid[3:], full[3:])
        with self.assertRaisesRegex(ValueError, "distinct"):
            vertex._prebake_vertex_words({"vertices": [[0, 1, 10]]}, self.formats, "rigid")
        with self.assertRaisesRegex(ValueError, "mode"):
            vertex._prebake_vertex_words(technique, self.formats, "guessed")

    def test_mesh_modes_preserve_slots_and_only_join_the_same_declaration(self):
        from prebake_shaders import modes
        vertices = ((0, 8, 10), (3, 1, 10), (5, 2, 10))
        technique = {"vertices": [list(row) for row in vertices]}
        job = {"stage": "vertex", "technique": technique}
        mesh = {("a", vertices): {(0, 5)}, ("b", vertices): {(0, 5), ()},
                ("a", vertices[:1]): {(0,)}, ("c", vertices): {(5,)}}
        self.assertEqual(list(modes(job, ["a", "b"], mesh)), ["full", "rigid", (), (0, 5)])
        full = vertex._prebake_vertex_words(technique, self.formats, "full")
        filtered = vertex._prebake_vertex_words(technique, self.formats, (0, 5))
        full[3] = vertex._NULL_WORD
        self.assertEqual(filtered, full)
        for slots in [(8,), (0, 0), (5, 0), (False,)]:
            with self.assertRaisesRegex(ValueError, "slots"):
                vertex._prebake_vertex_words(technique, self.formats, slots)

    def test_compiler_failure_never_returns_a_candidate(self):
        with tempfile.TemporaryDirectory() as root, \
                patch.object(vertex, "_prebake_formats", return_value=self.formats), \
                patch.object(vertex.subprocess, "run",
                             return_value=SimpleNamespace(returncode=1, stderr="not supported")):
            path = Path(root)
            (path / "compiler").touch()
            (path / "scratch").mkdir()
            with self.assertRaisesRegex(ValueError, "not supported"):
                vertex.prebake(path / "compiler", self.job, path / "scratch")

    def test_executable_format_cache_uses_semantic_value_and_revalidates_changes(self):
        vertex._prebake_formats.cache_clear()
        try:
            with patch.object(vertex, "_formats", side_effect=lambda exe, table: tuple(table.items())) as parse:
                self.assertEqual(vertex._prebake_formats(b"game", '{"x":1}'), (("x", 1),))
                self.assertEqual(vertex._prebake_formats(b"game", '{"x":1}'), (("x", 1),))
                self.assertEqual(vertex._prebake_formats(b"game", '{"x":2}'), (("x", 2),))
                self.assertEqual(parse.call_count, 2)
        finally:
            vertex._prebake_formats.cache_clear()

    def test_non_string_semantic_keys_are_not_normalized_into_valid_data(self):
        job = dict(self.job, semantics={1: "value"})
        with self.assertRaisesRegex(ValueError, "semantics"):
            vertex.prebake(Path("unused"), job, Path("unused"))


if __name__ == "__main__":
    unittest.main()
