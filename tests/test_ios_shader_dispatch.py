# SPDX-License-Identifier: GPL-2.0-or-later
"""One signing policy. Unknown inputs, bindings and missing routes stay fatal."""
import copy
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

IOS = Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
import shader_coverage as audit
import shader_dispatch as gate
import shader_package as package


class DispatchTests(unittest.TestCase):
    def test_real_adapter_section_bounds_and_ambiguity(self):
        header = "sectname __g3csabi\nsegname __TEXT\naddr 0x1234\nsize 0x10\noffset 7\n"
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder)/"bin"
            binary.write_bytes(bytes(7)+struct.pack("<QII", 100, 4, 1))
            self.assertEqual(package.compute_adapters(binary, header), {"0000000000000064": 4})
            for broken in (header*2, header.replace("0x10", "0x20"), header.replace("0x10", "0x11")):
                with self.assertRaises(ValueError):
                    package.compute_adapters(binary, broken)
            for params in ((100, 1, 0), (0, 2, 1), (100, 6, 1)):
                binary.write_bytes(bytes(7)+struct.pack("<QII", *params))
                with self.assertRaises(ValueError):
                    package.compute_adapters(binary, header)

    def test_direct_compute_requires_both_actual_variants_and_io_directions(self):
        key = "3333333333333333"
        program = dict(embedded_header="0x3850", threads=[8,8,1],
                       usage=[[27,1,2,0],[0,0,4,3],[2,0,12,0],[4,0,16,3]])
        def sig(images):
            return dict(stage="compute", textures={i:"texture2d" for i in range(images)},
                        samplers=[], buffers=[0,1,25],
                        access=dict(texture={0:"sample",1:"write"} if images else {},
                                    buffer={0:"read",1:"read",25:"read"}))
        primary, null = "g3_"+key+"_0", "g3_"+key+"_1"
        banks = dict(supplement={primary:sig(2), null:sig(0)}, guest={})
        product = dict(banks=banks,identity=dict(compute_direct_linked=True))
        def accepted():
            return gate.compute_contract(key,program,gate.COPY,product,set())
        self.assertTrue(accepted())
        del banks["supplement"][null]
        self.assertFalse(accepted())
        banks["supplement"][null] = sig(0)
        for field, value in [("textures",{0:"texture2d_array",1:"texture2d"}), ("stage","vertex"),
                             ("buffers",[0,1]), ("unused",{"texture":[1]}), ("access",{})]:
            row = banks["supplement"][primary] = sig(2)
            row[field] = value
            self.assertFalse(accepted(), field)
        row = banks["supplement"][primary] = sig(2)
        row["access"]["texture"][1] = "read"
        self.assertFalse(accepted())
        banks["supplement"][primary] = sig(2)
        program["threads"][0] = 16
        self.assertFalse(accepted())

    def test_table_requires_a_real_pointer_and_consistent_material_slot(self):
        p = dict(stage="fragment", usage=[[19,0,12,16]], contract=dict(textures=[],unresolved=[]))
        required = dict(programs={"k":p}, semantics={"7":dict(shape="texture2d")})
        declarations = {"k":[dict(textures=[[3,7]])]}
        def sources(fmt="G3L2", reg=12, offset=24):
            layout = dict(format=fmt,image_sources=[[reg,offset]])
            return audit.binding_contract(required,declarations,"k",layout)["textures"]
        self.assertEqual(sources()[0]["shape"],"texture2d")
        self.assertEqual(sources("G3P2")[0]["slot"],3)
        for args in (("GSR2",),("G3L2",2),("G3L2",12,23),("G3L2",12,32)):
            self.assertFalse(sources(*args))
        declarations["k"].append(dict(textures=[[3,8]]))
        self.assertFalse(sources())
        declarations["k"][-1]["textures"] = []
        self.assertFalse(sources())

    def test_embedded_sources_are_checked_even_when_the_view_is_dynamic(self):
        p = dict(embedded_header="0x230",usage=[[27,1,2,0],[0,0,4,3],[0,1,16,3]],
                 contract=dict(textures=[],unresolved=["unknown-texture-semantic"]))
        layout = dict(format="G3L2",images=2,image_sources=[[2,0],[255,4]])
        contract = audit.binding_contract({"programs":{"e":p}},{},"e",layout)
        sig = dict(textures={0:"texture2d",1:"texture2d"},samplers=[],buffers=[])
        self.assertFalse(list(audit.mismatches(contract,layout,sig)))
        layout["image_sources"][0] = [3,0]
        self.assertTrue(list(audit.mismatches(contract,layout,sig)))

    def test_no_wildcard_for_unproven_or_unverified_content(self):
        key = "1234567812345678"
        p = dict(stage="fragment",usage=[[19,0,12,16]],contract=dict(textures=[]))
        product = dict(identity=dict(indexed_first_use_linked=True,prebake_linked=True),
                       prebake=dict(objects=[dict(ids=[key])],routes=1,libraries=1))
        template = dict(issues={"unproven-indirect-or-unsupported-resources":[key],
                                "unproven-prebake-domain":[key]},inactive_recipes={},
                        verified_specializations=dict(objects=1,routes=1,libraries=1),
                        ids_with_artifacts=1)
        def decision(report):
            gate.finalize({"programs":{key:p}},product,report)
            return report["status"]
        self.assertEqual(decision(copy.deepcopy(template)),"pass")
        bad = copy.deepcopy(template)
        bad["verified_specializations"].update(compiler_omitted_arguments={"sampler":1},
                                               counts={"sampler_inactive_in_spirv":2})
        with self.assertRaisesRegex(ValueError, "Unaccounted argument"):
            decision(bad)
        for reason in ("unproven-unknown", "unproven-image-source", "unproven-fetch",
                       "unproven-supplement-input", "unproven-duplicate-metadata",
                       "missing-program", "binding-mismatch", "input-unknown-format"):
            bad = copy.deepcopy(template)
            bad["issues"][reason] = [key]
            self.assertEqual(decision(bad),"blocked")
        bad = copy.deepcopy(template)
        del bad["verified_specializations"]
        self.assertEqual(decision(bad),"blocked")
        product["identity"]["indexed_first_use_linked"] = False
        self.assertEqual(decision(copy.deepcopy(template)),"blocked")
        product["identity"]["indexed_first_use_linked"] = True
        p["usage"].append([31,0,0,0])
        self.assertEqual(decision(copy.deepcopy(template)),"blocked")

    @unittest.skipUnless(sys.platform == "darwin", "Apple host fixture")
    def test_writeback_alias_groups(self):
        with tempfile.TemporaryDirectory() as folder:
            binary = Path(folder)/"spans"
            subprocess.run(["xcrun", "clang", "-std=c11", "-Wall", "-Werror", "-I", IOS,
                            Path(__file__).with_name("ios_compute_binding.c"), "-o", binary], check=True)
            subprocess.run([binary], check=True)


if __name__ == "__main__":
    unittest.main()
