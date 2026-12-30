# SPDX-License-Identifier: GPL-2.0-or-later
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
from shader_layout import describe


def header(vertex_stage=True):
    # Synthetic linked headers, not game assets or a runnable shader.
    if vertex_stage:
        data = bytearray(52)
        data[3] = 2
        struct.pack_into("<II", data, 16, 0xc0041, 12)
        data[36] = 1
        data[40:48] = bytes((0x12, 0, 0, 0, 0x17, 0, 2, 16))
        data[48:52] = bytes((0, 4, 4, 0))
    else:
        data = bytearray(60)
    struct.pack_into("<I", data, 8, len(data))
    data[12:16] = b"\xff" * 4
    return bytes(data)


def minimal_spv():
    # The wrapper only reads the stage/name here; the real compiler and Metal
    # integration are tested separately with a local, verified input.
    return (struct.pack("<5I", 0x07230203, 0x10000, 0, 4, 0) +
            struct.pack("<HHII8s", 15, 5, 0, 1, b"main\0"))


class StaticVertexTests(unittest.TestCase):
    def setUp(self):
        self.ident = "0123456789abcdef"
        self.technique = dict(vertex=self.ident, vertices=[[0, 1, 10]])
        self.job = dict(id=self.ident, stage="vertex", technique=self.technique,
                        vs_header=header(), ps_header=header(False),
                        code=struct.pack("<III", 0xbeeb03ff, 2, 0xbf810000),
                        semantics={}, eboot=b"not-game-data")
        self.job["code_sha256"] = hashlib.sha256(self.job["code"]).hexdigest()
        self.job["abi_sha256"] = hashlib.sha256(self.job["vs_header"][16:]).hexdigest()
        self.formats = [0] * 24
        self.formats[6] = 0x3ac70d

    def test_generate_fetch_from_declared_semantic_and_register_allocation(self):
        data = self.job["vs_header"]
        usage = vertex._header(data, True)
        pointer, table, attrs, code = vertex._fetch(data, usage)
        self.assertEqual((pointer, table, attrs), (0, 2, [(0, 4, 4, 0)]))
        self.assertEqual(code, [0xc0840300, 0xbf8c007f, 0xe00c2000,
                                0x80020400, 0xbf8c0000, 0xbe802000])

    def test_reject_unknown_usage_and_invalid_header(self):
        data = self.job["vs_header"]
        with self.assertRaisesRegex(ValueError, "usage"):
            vertex._fetch(data, vertex._header(data, True) + [(2, 0, 4, 0)])
        invalid = bytearray(data)
        invalid[12] = 0
        with self.assertRaisesRegex(ValueError, "header"):
            vertex._header(bytes(invalid), True)
        invalid = bytearray(data)
        invalid[51] = 1
        with self.assertRaisesRegex(ValueError, "semantic"):
            vertex._fetch(bytes(invalid), vertex._header(bytes(invalid), True))

    def test_declaration_is_deterministic_and_duplicate_slots_fail(self):
        words = vertex._vertex_words(self.technique, self.formats)
        self.assertEqual(words[0], 0x6f3ac)
        self.assertTrue(all(x == 0x77200 for x in words[1:]))
        with self.assertRaisesRegex(ValueError, "declaration"):
            vertex._vertex_words(dict(vertices=[[0, 1, 10], [0, 2, 10]]), self.formats)

    def fake_compile(self, args, **kwargs):
        Path(args[3]).write_bytes(minimal_spv())
        Path(args[4]).write_text("0 4 4 2 0\n")
        return SimpleNamespace(returncode=0, stderr="")

    def test_translation_preserves_the_fetch_specialization(self):
        with tempfile.TemporaryDirectory() as root, patch.object(vertex, "_formats", return_value=self.formats), \
             patch.object(vertex.subprocess, "run", side_effect=self.fake_compile):
            path = Path(root)
            compiler = path / "compiler"
            compiler.touch()
            dest = path / "scratch"
            dest.mkdir()
            spv, layout, fetch = vertex.translate(compiler, self.job, dest)
        self.assertEqual(spv, minimal_spv())
        self.assertEqual(layout, struct.pack("<4sQBBBB", b"G3L2", int(self.ident, 16), 16, 0, 0, 1) +
                         bytes((0, 4, 4, 2, 0, 0, 0, 0, 0, 0)))
        self.assertEqual(fetch, b"G3V1\x01" + struct.pack("<IBBBBB", 0, 0, 4, 5, 6, 1))
        self.assertEqual(describe("g3_" + self.ident + "_0", "vertex", layout, fetch)["attributes"], 1)

    def test_mismatched_compiler_layout_and_additional_position_export_rejected(self):
        def bad_compile(args, **kwargs):
            Path(args[3]).write_bytes(minimal_spv())
            Path(args[4]).write_text("0 5 4 2 0\n")
            return SimpleNamespace(returncode=0, stderr="")
        with tempfile.TemporaryDirectory() as root, patch.object(vertex, "_formats", return_value=self.formats), \
             patch.object(vertex.subprocess, "run", side_effect=bad_compile):
            path = Path(root)
            (path / "compiler").touch()
            (path / "scratch").mkdir()
            with self.assertRaisesRegex(ValueError, "differs"):
                vertex.translate(path / "compiler", self.job, path / "scratch")
            bad = dict(self.job, code=struct.pack("<IIII", 0xbeeb03ff, 2, 0xf80000d0, 0xbf810000))
            bad["code_sha256"] = hashlib.sha256(bad["code"]).hexdigest()
            with self.assertRaisesRegex(ValueError, "position exports"):
                vertex.translate(path / "compiler", bad, path / "scratch")

    def test_code_and_abi_pins_cannot_be_mixed(self):
        with self.assertRaisesRegex(ValueError, "code_sha256"):
            vertex.translate(Path("unused"), dict(self.job, code_sha256="0" * 64), Path("unused"))
        with self.assertRaisesRegex(ValueError, "abi_sha256"):
            vertex.translate(Path("unused"), dict(self.job, abi_sha256="0" * 64), Path("unused"))

    def test_missing_executable_or_conflicting_semantics_rejected(self):
        with patch.object(vertex, "eboot_semantics", return_value={"0": {"shape": "texture2d"}}):
            with self.assertRaisesRegex(ValueError, "Semantics"):
                vertex._formats(b"untrusted", {})
        with self.assertRaisesRegex(ValueError, "executable"):
            vertex._formats(None, {})


if __name__ == "__main__":
    unittest.main()
