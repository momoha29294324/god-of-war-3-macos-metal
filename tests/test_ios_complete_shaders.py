# SPDX-License-Identifier: GPL-2.0-or-later
"""Checked, capture-free offline batches on synthetic WAD records."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import complete_shaders as batch
import shader_inventory as inventory

VS = "a5a3c083f47d0810"
PS = "a5a3c083e5e796cd"


def fixture_wad():
    # One linked technique with unaligned stage headers and independent inputs.
    payload = bytearray(201)
    struct.pack_into("<IIII", payload, 0, 0x10008, 0, 1, 16)
    struct.pack_into("<IIQQ", payload, 16, 1, 0, 16, 24)
    base = 40
    struct.pack_into("<I", payload, base+20, 0xaaaa)
    struct.pack_into("<Q", payload, base+32, 0xffffffffffffffff)
    struct.pack_into("<H", payload, base+0x44, 1)
    struct.pack_into("<i", payload, base+0x78, 180-(base+0x78))
    struct.pack_into("<I", payload, 180, 5 << 9 | 17 << 20)
    for pointer, stage, ident in ((0x84, 1, VS), (0x88, 0, PS)):
        struct.pack_into("<i", payload, base+pointer, len(payload)-(base+pointer))
        header = bytearray(40 if stage else 64)
        struct.pack_into("<II", header, 8, len(header), 0xffffffff)
        if not stage:
            header[3] = 1
            header[60:] = bytes((0, 5, 4, 3))
        # The GCN code's distance includes an 8-byte usage gap.
        payload.extend(header + inventory.sc.TOKEN + struct.pack("<I", 1) + b"gapbytes")
        payload.extend(struct.pack("<8sIIQI", b"OrbShdr\7", 8 << 8 | stage << 2, 0, int(ident, 16), 0))
    return struct.pack("<II56s", 0x770001, len(payload), b"tech") + payload + bytes(-len(payload) % 16)


def spirv(stage):
    return struct.pack("<5I", 0x07230203, 0x10000, 0, 2, 0) + struct.pack(
        "<III8s", 5 << 16 | 15, 0 if stage == "vertex" else 4, 1, b"main\0\0\0\0")


def vertex_result():
    attr = bytes((0, 1, 4, 2, 0, 0, 0, 0, 0))
    layout = struct.pack("<4sQBBBB", b"G3L2", int(VS, 16), 16, 0, 0, 1) + attr + b"\0"
    fetch = b"G3V1\1" + struct.pack("<IBBBBB", 0, 0, 4, 5, 6, 7)
    return spirv("vertex"), layout, fetch


class CompleteShaders(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = fixture_wad()
        self.required = inventory.inventory([("fixture.wad", len(self.data), lambda: iter([self.data]))])
        self.required.update(semantics={"17": {"shape": "texture2d"}}, title="CUSA01740", version="01.00", sha256="a"*64)
        self.sources = {"fixture.wad": (len(self.data), lambda: iter([self.data]))}

    def prepare(self, selected=(VS, PS)):
        return batch.prepare(self.required, list(selected), self.sources)

    def test_linked_pair_extracts_exact_code_and_headers_without_suffix_guess(self):
        jobs, failures, declarations = self.prepare()
        self.assertEqual(failures, {})
        self.assertEqual(set(jobs), {VS, PS})
        self.assertEqual(jobs[VS]["code"], inventory.sc.TOKEN + struct.pack("<I", 1))
        self.assertEqual(jobs[PS]["code"], jobs[VS]["code"])
        self.assertEqual(jobs[PS]["vs_header"], jobs[VS]["vs_header"])
        self.assertEqual(jobs[PS]["ps_header"], jobs[VS]["ps_header"])
        self.assertEqual(jobs[VS]["technique"]["permutation"], "ffffffffffffffff")
        self.assertEqual(len(declarations[VS]), 1)

    def test_source_and_linked_input_corruption_are_rejected(self):
        altered = bytearray(self.data)
        altered[-30] ^= 1
        self.sources["fixture.wad"] = (len(altered), lambda: iter([bytes(altered)]))
        jobs, failures, _ = self.prepare()
        self.assertFalse(jobs)
        self.assertEqual(set(failures), {VS, PS})
        self.assertTrue(all("differs" in why for why in failures.values()))
        self.sources["fixture.wad"] = (len(self.data), lambda: iter([self.data]))
        self.required["programs"][VS]["inputs_sha256"] = "0"*64
        jobs, failures, _ = self.prepare()
        self.assertFalse(jobs)
        self.assertEqual(set(failures), {VS, PS})
        self.assertIn("input gap", failures[VS])

    def test_game_directory_uses_the_same_verified_sources(self):
        (self.root/"fixture.wad").write_bytes(self.data)
        args = SimpleNamespace(rom=None, touchnx=None, game=self.root)
        self.sources = batch.available_sources(args)
        jobs, failures, _ = self.prepare((VS, PS))
        self.assertEqual(failures, {})
        self.assertEqual(set(jobs), {VS, PS})

    def test_ambiguous_and_missing_linked_techniques_are_reported(self):
        linked = self.required["files"][0]["techniques"][0]
        different = {**linked, "textures": [[5, 18]]}
        self.required["files"][0]["techniques"].append(different)
        jobs, failures, _ = self.prepare((VS,))
        self.assertFalse(jobs)
        self.assertIn("Ambiguous", failures[VS])
        self.required["files"][0]["techniques"].clear()
        jobs, failures, _ = self.prepare((PS,))
        self.assertFalse(jobs)
        self.assertIn("No linked", failures[PS])

    def test_duplicate_sources_with_distinct_permutations_can_agree(self):
        second = bytearray(self.data)
        struct.pack_into("<Q", second, 64+40+32, 0)
        second = bytes(second)
        self.required = inventory.inventory([
            ("first.wad", len(self.data), lambda: iter([self.data])),
            ("second.wad", len(second), lambda: iter([second]))])
        self.required["semantics"] = {}
        self.sources = {"first.wad": (len(self.data), lambda: iter([self.data])),
                        "second.wad": (len(second), lambda: iter([second]))}
        jobs, failures, declarations = self.prepare((VS, PS))
        self.assertEqual(failures, {})
        self.assertEqual(set(jobs), {VS, PS})
        self.assertEqual(len(declarations[VS]), 2)
        self.assertEqual({t["permutation"] for _, t in declarations[VS]},
                         {"0000000000000000", "ffffffffffffffff"})

    def test_guarded_batch_keeps_both_verified_texture_declarations(self):
        from prebake_shaders import groups
        second = bytearray(self.data)
        struct.pack_into("<I", second, 64+180, 5 << 9 | 18 << 20)
        files = {"one.wad": self.data, "two.wad": bytes(second)}
        sources = {k: (len(v), lambda v=v: iter([v])) for k, v in files.items()}
        required = inventory.inventory([(k, *row) for k, row in sources.items()])
        required["semantics"] = {}
        self.assertFalse(batch.prepare(required, [VS, PS], sources)[0])
        jobs, failures, _ = batch.prepare(required, [VS, PS], sources, all_linked=True)
        self.assertFalse(failures)
        variants = groups(jobs, required)
        self.assertEqual(sorted(ids for _, (_, ids) in variants), sorted([[VS], [PS], [PS]]))
        required["files"][0]["techniques"][0]["textures"] = [[5, 19]]
        self.assertFalse(batch.prepare(required, [VS, PS], sources, all_linked=True)[0])

    def test_duplicate_different_header_prefix_is_ambiguous(self):
        second = bytearray(self.data)
        code_at = self.required["programs"][VS]["sites"][0]["offset"]
        second[code_at-40] = 1  # Prefix is not included in the stored ABI hash.
        second = bytes(second)
        self.required = inventory.inventory([
            ("first.wad", len(self.data), lambda: iter([self.data])),
            ("second.wad", len(second), lambda: iter([second]))])
        self.required["semantics"] = {}
        self.sources = {"first.wad": (len(self.data), lambda: iter([self.data])),
                        "second.wad": (len(second), lambda: iter([second]))}
        jobs, failures, _ = self.prepare((VS, PS))
        self.assertFalse(jobs)
        self.assertTrue(all("Ambiguous linked stage header" in why for why in failures.values()))

    def test_conflicts_are_not_used(self):
        self.required["conflicts"] = [dict(id=VS)]
        jobs, failures, _ = self.prepare((VS,))
        self.assertFalse(jobs)
        self.assertIn("Conflicting duplicate", failures[VS])

    def test_output_binds_layout_and_fetch_to_the_exact_spirv(self):
        job = dict(id=VS, stage="vertex")
        spv, layout, fetch = vertex_result()
        batch.validate_result(job, spv, layout, fetch)
        batch.publish(self.root, job, spv, layout, fetch)
        stem = self.root/("0x" + VS + "_0")
        self.assertEqual(stem.with_suffix(".spv").read_bytes(), spv)
        self.assertEqual(stem.with_suffix(".g3l").read_bytes(), hashlib.sha256(spv).digest()+layout)
        self.assertEqual(stem.with_suffix(".g3v").read_bytes(),
                         hashlib.sha256(spv).digest()+hashlib.sha256(layout).digest()+fetch)
        batch.publish(self.root, job, spv, layout, fetch)
        with self.assertRaisesRegex(ValueError, "Conflicting existing"):
            batch.publish(self.root, job, spv+b"bad", layout, fetch)
        self.assertEqual(stem.with_suffix(".spv").read_bytes(), spv)

    def test_wrong_stage_or_missing_specialization_is_rejected(self):
        job = dict(id=VS, stage="vertex")
        spv, layout, fetch = vertex_result()
        with self.assertRaisesRegex(ValueError, "specialization"):
            batch.validate_result(job, spv, layout, None)
        with self.assertRaisesRegex(ValueError, "stage"):
            batch.validate_result(job, spirv("fragment"), layout, fetch)
        wrong_class = fetch[:9] + b"\1" + fetch[10:]
        with self.assertRaisesRegex(ValueError, "classes disagree"):
            batch.validate_result(job, spv, layout, wrong_class)

    def test_baseline_must_name_the_exact_requirements(self):
        path = self.root/"baseline.json"
        doc = dict(schema="g3-coverage-v1", title="CUSA01740", version="01.00",
                   requirements_sha256="a"*64, variants={VS: {"0": {}}})
        path.write_text(json.dumps(doc))
        self.assertEqual(batch.baseline_ids(path, self.required), {VS})
        doc["requirements_sha256"] = "b"*64
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "does not match"):
            batch.baseline_ids(path, self.required)

    def test_id_file_is_deduplicated_and_bad_lines_are_named(self):
        path = self.root/"ids.txt"
        path.write_text("0x"+VS.upper()+"\n"+PS+"\n"+VS+"\n")
        ids, duplicates = batch.read_id_selection([], [path])
        self.assertEqual(ids, sorted((VS, PS)))
        self.assertEqual(duplicates, [VS])
        path.write_text("bad id\n")
        with self.assertRaisesRegex(ValueError, "ids.txt:1"):
            batch.read_id_selection([], [path])

    def test_partial_batch_keeps_success_and_writes_failure_report(self):
        args = ["--game", str(self.root), "--requirements", str(self.root/"required.json"),
                "--eboot", str(self.root/"eboot.bin"), "--ps4-root", str(self.root),
                "--gcn-build", str(self.root), "--out", str(self.root/"out"),
                "--only", VS, PS]
        (self.root/"eboot.bin").write_bytes(b"eboot")
        self.required["eboot_sha256"] = hashlib.sha256(b"eboot").hexdigest()
        class Compiler:
            @staticmethod
            def build(*_):
                return self.root/"fake-compiler"
            @staticmethod
            def translate(_, job, destination):
                if job["stage"] == "fragment":
                    raise ValueError("unsupported fragment")
                self.assertEqual(list(destination.iterdir()), [])
                return vertex_result()
        with (patch.object(batch.requirements, "load", return_value=self.required),
              patch.object(batch.requirements, "semantics", return_value=self.required["semantics"]),
              patch.object(batch, "available_sources", return_value=self.sources),
              patch.object(batch.importlib, "import_module", return_value=Compiler)):
            self.assertEqual(batch.main(args), 1)
        report = json.loads((self.root/"out/report.json").read_text())
        self.assertEqual(report["status"], "partial")
        self.assertEqual([item["id"] for item in report["successes"]], [VS])
        self.assertEqual(report["failures"][0]["id"], PS)
        self.assertIn("unsupported fragment", report["failures"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
