# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline replay guards, with no game, compiler or Metal device required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mac_retune as rt
import pso_seed


class Retune(unittest.TestCase):
    def test_match_by_provenance_not_permutation(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "0x1111111111111111_7.spv"
            source.write_bytes(b"fixture")
            key = rt.digest(b"fixture")
            table = {"g3_1111111111111111_0": {"sha256": key}}
            name = "clip_g3_1111111111111111_0"
            self.assertIsNone(rt.source_for(name, table, {}))
            self.assertEqual(rt.source_for(name, table, {key: source}), b"fixture")
            source.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                rt.source_for(name, table, {key: source})

    def test_unavailable_program_keeps_original_and_is_reported(self):
        name = "g3_1b4f84d1cc5f5f9e_1"
        records = {name: {"sha256": "1" * 64}}
        tools = (None, None, [], {"tuning": ["focus"]}, None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(
                rt.metal_exports, "_records", return_value=[(name, "fragment", b"original")]):
            data, report = rt.tune_bank(b"unchanged", records, {}, Path(tmp) / "bank", tools, 1)
        self.assertEqual((data, report["missing"], report["changes"]), (b"unchanged", [name], {}))

    def test_air_control_retains_instruction_types_and_order(self):
        a = (b'%struct._1 = type {i32}\n%struct._2 = type {float}\n'
             b'load %struct._1, %struct._1* %0\n'
             b'!8 = !{!"Apple metal version 1.0 (metalfe-1.0.2)"}')
        b = a.replace(b"_1", b"_9.118").replace(b"1.0", b"2.0")
        self.assertEqual(rt.canonical_ir(a), rt.canonical_ir(b))
        for bad in (b.replace(b"i32", b"i16"), b.replace(b"load", b"store"),
                    b.replace(b"_9.118*", b"_2*"), b.replace(b"%0", b"%1")):
            self.assertNotEqual(rt.canonical_ir(a), rt.canonical_ir(bad))
        with patch.object(rt.metal_exports, "_metal_opt", return_value="tool"), \
                patch.object(rt.subprocess, "check_output", side_effect=[a, bad]):
            with self.assertRaisesRegex(ValueError, "cannot reproduce"):
                rt.verify_module("entry", b"original", b"recompiled")

    def test_viewport_transform_is_shared_and_guarded(self):
        code = b"vertex Out sample() { Out out; out.gl_Position = p; return out; }"
        result = rt.supplement.adapt_viewport(code, "sample")
        self.assertIn(b"[[buffer(28)]])", result)
        self.assertIn(b"out.gl_Position.z = dot(", result)
        with self.assertRaisesRegex(ValueError, "Unrecognized"):
            rt.supplement.adapt_viewport(code + code, "sample")

    def test_capture_is_image_bound_and_revalidated(self):
        sid = "1" * 64
        seed = (pso_seed.SEED_MAGIC + "\t" + sid + "\n").encode()
        row = 'C\t["sample",["C",[0,"work"]],"C"]\n'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pso_seed_capture.tsv"
            with patch.object(rt.shader_image, "verify_seed", side_effect=lambda _, x, data: data) as verify:
                for header, key, body in [(pso_seed.CAPTURE_MAGIC, "2" * 64, row),
                                          (pso_seed.SEED_MAGIC, sid, row),
                                          (pso_seed.CAPTURE_MAGIC, sid, "")]:
                    path.write_text(header + "\t" + key + "\n" + body)
                    with self.assertRaises(ValueError):
                        rt.captured_seed({}, sid, seed, [path])
                verify.assert_not_called()
                path.write_text(pso_seed.CAPTURE_MAGIC + "\t" + sid + "\n" + row)
                result = rt.captured_seed({}, sid, seed, [path, path])
                verify.assert_called_once_with({}, sid, result)
                self.assertEqual(result.decode().count(row), 1)
                other = 'C\t["second",["C",[0,"extra"]],"C"]\n'
                previous = seed + other.encode()
                combined = rt.captured_seed({}, sid, seed, [path], previous)
                self.assertEqual(combined.decode().splitlines()[2:], [other.strip(), row.strip()])
                with self.assertRaisesRegex(ValueError, "identity"):
                    rt.captured_seed({}, sid, seed, [path], previous.replace(sid.encode(), b"2" * 64))
