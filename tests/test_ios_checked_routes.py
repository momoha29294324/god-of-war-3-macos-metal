# SPDX-License-Identifier: GPL-2.0-or-later
"""Independent packaging/routing checks. No game input needed."""
import copy
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from test_ios_shader_coverage import fixture, PS, VS

import merge_prebakes as merge
import prebake_index as index
import prebake_metal
import shader_coverage as audit
import shader_inventory as inventory


class RouteTests(unittest.TestCase):
    def test_pair_order_and_uncovered_program(self):
        required, product = fixture()
        stages = [dict(stage="fragment", id=PS), dict(stage="vertex", id=VS)]
        required["files"].append(dict(path="eboot.bin", embedded=dict(groups=[dict(rows=[stages])])))
        banks = product["banks"]
        del banks["guest"]["g3_"+PS+"_0"]
        for keys, expected in [({VS, PS}, struct.pack("<QQ", int(VS, 16), int(PS, 16))), ({VS}, b"")]:
            plan, _ = audit.runtime_plan(required, banks, {}, {}, {}, keys)
            self.assertEqual(plan["pairs"], expected)

    def test_mismatched_entry_needs_independent_replacement_and_real_routing(self):
        required, product = fixture(image=True)
        name = "g3_"+PS+"_0"
        product["banks"]["guest"][name]["textures"] = {0: "texture2d_array"}
        self.assertIn("binding-mismatch", audit.compare(required, product)["issues"])
        product["routes"], _ = audit.runtime_plan(required, product["banks"], product["recipes"], {}, {}, {PS})
        self.assertEqual(product["routes"]["checked"], [name])
        with self.assertRaisesRegex(ValueError, "matching runtime"):
            audit.compare(required, product)
        product["identity"]["checked_pairs_linked"] = True
        product["prebake"] = dict(requirements_sha256=required["sha256"], objects=[
            dict(owner=PS, ids=[PS], stage="fragment", length=64, code_sha256="4"*64)])
        report = audit.compare(required, product)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["inactive_recipes"][name], "static texture type mismatch")
        self.assertIn(name, report["issues"]["unproven-prebake-domain"])
        product["routes"]["checked"] = []
        with self.assertRaisesRegex(ValueError, "disagree"):
            audit.compare(required, product)

    def test_local_permutation_number_is_not_a_duplicate_proof(self):
        src = "0x"+VS+"_1.spv"
        alt = "0x"+VS+"_2.spv"
        pair = dict(name=src, equivalent_selected=alt, selected=dict(sha256="a"*64, layout="b"*64),
                    shadowed=dict(sha256="c"*64, layout="d"*64, fetch="e"*64))
        compiled = {"g3_"+filename[2:-4]: dict(source=filename, stage="vert", **fields)
                    for filename, fields in [(src, pair["selected"]), (alt, pair["shadowed"])]}
        self.assertTrue(audit.equivalent_variant(pair, compiled))
        for field in ("fetch", "layout", "sha256"):
            wrong = copy.deepcopy(compiled)
            wrong["g3_"+VS+"_2"][field] = "f"*64
            self.assertFalse(audit.equivalent_variant(pair, wrong))
        self.assertFalse(audit.equivalent_variant(dict(pair, equivalent_selected=alt.replace(VS, PS)), compiled))

    def test_debug_vector_has_a_structure_not_a_size_cutoff(self):
        data = struct.pack("<III60s", 0x30008, 60+24*20, 20, b"file.fx") + bytes(24*20)
        self.assertTrue(inventory.debug_companion(data, 0, len(data)))
        for raw in [data[:-1], data[:8]+bytes(4)+data[12:], data[:-8]+inventory.sc.MAGIC]:
            self.assertFalse(inventory.debug_companion(raw, 0, len(raw)))
        for name, raw in [("sce_sys/unknown.bin", data), ("EXEC/DEV/LOCALWADS.DCS", b"PK\3\4"),
                          ("EXEC/WAD/PS4_LE/DEPENDENCYGRAPH.IFF", bytes(64))]:
            result = inventory.inventory([(name, len(raw), lambda: iter([raw]))])
            self.assertIn("unknown-format", result["files"][0]["gaps"])

    def test_immutable_input_set(self):
        required, _ = fixture()
        required.update(semantics={}, eboot_sha256="1"*64)
        required["files"][0]["sha256"] = "2"*64
        merge.verified_inputs(required, copy.deepcopy(required))
        changed = copy.deepcopy(required)
        changed["files"][0]["sha256"] = "3"*64
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            merge.verified_inputs(required, changed)
        changed = copy.deepcopy(required)
        changed["programs"][VS]["usage"] = [[1, 2, 3, 4]]
        with self.assertRaisesRegex(ValueError, "ABI changed"):
            merge.verified_inputs(required, changed)

    def test_join_preserves_compute_and_fragment_with_independent_offsets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            metal = prebake_metal.PrebakeMetal(root/"cache")
            inputs = []
            required = {"sha256": "a"*64, "programs": {}}
            for i, (stage, function) in enumerate([("fragment", "fragment float4 g3_live() {return 1;}"),
                        ("compute", "kernel void g3_live(device uint *a [[buffer(1)]]) {a[0] = 7;}")]):
                ident = f"{i+1:016x}"
                lib = metal.compile(("#include <metal_stdlib>\nusing namespace metal;\n"+function).encode(), stage)
                blob = root/(stage+".gcn")
                blob.write_bytes(b"GCNS"+bytes(256))
                sample = dict(id=ident, ids=[ident], stage=stage, key=stage, library=lib, blob=blob,
                              lib_sha=index.sha(lib.read_bytes()), blob_sha=index.sha(blob.read_bytes()),
                              length=8, code_sha256=hashlib.sha256(stage.encode()).hexdigest())
                required["programs"][ident] = dict(stage=stage, length=8, code_sha256=sample["code_sha256"],
                                                   usage=[], inputs_sha256="a"*64, abi_sha256="b"*64)
                inputs.append(root/(stage+".bin"))
                index.write(inputs[-1], required["sha256"], [sample])
            out = root/"out"
            self.assertEqual(merge.join(inputs, out, required)["programs"], 2)
            report = index.inspect(out, reflect=True)
            self.assertEqual([x["stage"] for x in report["objects"]], ["fragment", "compute"])
            previous = out.read_bytes()
            with self.assertRaisesRegex(ValueError, "Repeated specialization"):
                merge.join(inputs*2, out, required)
            self.assertEqual(out.read_bytes(), previous)
            corrupt = bytearray(previous)
            struct.pack_into("<I", corrupt, index.HEADER.size+2*index.ROUTE.size+36, 9)
            out.write_bytes(corrupt)
            with self.assertRaisesRegex(ValueError, "program record"):
                index.inspect(out)
