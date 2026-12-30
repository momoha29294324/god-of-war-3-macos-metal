# SPDX-License-Identifier: GPL-2.0-or-later
"""Tiny offline contracts. Real iPhone AIR and adversarial binaries are tested separately."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import shader_coverage as audit
import shader_inventory as inventory
import shader_requirements as requirements
import supplement

VS = "a5a3c083f47d0810"
PS = "a5a3c083e5e796cd"
D2 = "3ea8243dc299f63d"


def signature(stage, textures=None):
    return dict(stage=stage, textures=textures or {}, buffers=[], samplers=[])


def contract(ident, stage, address=None):
    usage = [[0, 5, address, 3]] if address is not None else []
    raw = dict(stage=stage, usage=usage, length=64, abi_sha256="3"*64, code_sha256="4"*64,
               sites=[dict(file="path.wad", offset=7, package="sample", scope="base")])
    raw["contract"] = requirements.obligations(raw, [dict(textures=[[5, 17]])],
                                               {"17": dict(shape="texture2d")})
    return raw


def layout(ident, image=False):
    return (struct.pack("<4sQBBBB", b"G3L2", int(ident, 16), 16, int(image), 0, 0)
            + (struct.pack("<BBH", 1, 255, 4) if image else b""))


def fixture(fragment=PS, image=False):
    static = {VS: contract(VS, "vertex"), fragment: contract(fragment, "fragment", 4 if image else None)}
    required = dict(schema=requirements.SCHEMA, title="CUSA01740", version="01.00", source="dump",
                    files=[dict(path="path.wad", size=8192, found=2, gaps=[], scope="base")],
                    programs=static, conflicts=[])
    required["sha256"] = inventory.canonical(required)
    banks = dict(guest={}, supplement={"g3_video_gamma": signature("compute"),
                                     "g3_ps4_material_detile": signature("compute")},
                 display={"g3_screen_vertex": signature("vertex"), "g3_screen_fragment": signature("fragment"),
                          "g3_read_depth": signature("compute")})
    product = dict(identity={}, banks=banks, programs={}, recipes={}, catalog={}, variants={}, fetches={},
                   layouts={}, compiled=dict(version=1, programs={}, duplicates=[]))
    for ident, obj in static.items():
        vertex = obj["stage"] == "vertex"
        product["catalog"][ident] = (int(vertex), obj["code_sha256"], "path.wad", 7, 64)
        for part in ([0, 2] if image and not vertex else [0]):
            name = f"g3_{ident}_{part}"
            sha = hashlib.sha256(name.encode()).hexdigest()
            row = dict(source=f"0x{ident}_{part}.spv", stage="vert" if vertex else "frag", sha256=sha)
            if vertex:
                product["layouts"][name] = layout(ident)
                row["layout"] = audit.package.digest(product["layouts"][name])
                product["compiled"]["programs"][name] = row
                banks["supplement"][name] = signature("vertex")
                banks["supplement"]["clip_"+name] = signature("vertex")
            else:
                product["programs"][name] = row
                product["recipes"][name] = layout(ident, image)
                textures = {0: "texture2d" if part == 2 else "texture2d_array"} if image else {}
                banks["guest"][name] = signature("fragment", textures)
    return required, product


class Coverage(unittest.TestCase):
    def test_complete_fixture_passes_and_clip_overrides_name(self):
        required, product = fixture()
        result = audit.compare(required, product)
        self.assertEqual(result["status"], "pass", result["issues"])
        self.assertEqual(result["variants"][VS]["0"]["target"], f"clip_g3_{VS}_0")

    def test_alias_resolves_to_guest_even_if_supplement_shadows_name(self):
        for stage in ("vertex", "fragment"):
            raw, target = "g3_0000000000000001_0", "g3_0000000000000001_2"
            aliases = {raw: target}
            mobile = {target, raw}
            self.assertEqual(audit.runtime_name(raw, stage, aliases, mobile), ("guest", target))
            self.assertEqual(audit.runtime_name(raw, stage, {}, mobile), ("supplement", raw))
            mobile.add("clip_"+raw)
            self.assertEqual(audit.runtime_name(raw, "vertex", aliases, mobile), ("supplement", "clip_"+raw))
        self.assertEqual(audit.runtime_name(target, "fragment", {target: raw}, mobile), ("guest", target))

    def test_drop_program_input_declaration_and_exports_then_rehash(self):
        required, product = fixture()
        name = f"g3_{VS}_0"
        # Simulate an internally consistent rebuild, including the ABI files.
        cache = {name: b"fixture"}
        del cache[name]
        product["compiled"]["programs"].pop(name)
        product["layouts"].pop(name)
        product["banks"]["supplement"].pop(name)
        product["banks"]["supplement"].pop("clip_"+name)
        product["catalog"].pop(VS)
        product["identity"]["input"] = inventory.canonical(cache)
        product["identity"]["section"] = inventory.canonical(product["compiled"])
        product["identity"]["library"] = inventory.canonical(product["banks"])
        result = audit.compare(required, product)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["issues"]["missing-program"], [VS])
        self.assertEqual(result["issues"]["missing-catalog-row"], [VS])

    def test_two_exports_wrong_shape_and_compatible_alias(self):
        for ident in [D2, "0000000000012345"]:
            required, product = fixture(ident, image=True)
            issues = audit.compare(required, product)["issues"]
            self.assertNotIn("missing-program", issues)
            failure, = issues["binding-mismatch"]
            self.assertEqual(failure["candidates"], ["2"])
            self.assertEqual(failure["differences"][0]["expected"], "texture2d")
            self.assertEqual(failure["differences"][0]["actual"], "texture2d_array")
            raw, physical = f"g3_{ident}_0", f"g3_{ident}_2"
            product["variants"][raw] = physical
            product["compiled"]["programs"][raw] = dict(product["programs"][raw],
                                                        sha256=product["programs"][physical]["sha256"])
            issues = audit.compare(required, product)["issues"]
            self.assertNotIn("binding-mismatch", issues)
            self.assertIn("unproven-additional-view-domain", issues)

    def test_code_twins_do_not_satisfy_required_ids_or_viewport_exports(self):
        required, product = fixture()
        original = required["programs"][VS]
        original["inputs_sha256"] = "1"*64
        twin = "0000000000000055"
        required["programs"][twin] = dict(original)
        del product["banks"]["supplement"][f"clip_g3_{VS}_0"]
        report = audit.compare(required, product)
        self.assertEqual(report["issues"]["missing-program"], [twin])
        self.assertEqual(report["issues"]["missing-viewport-export"], [f"g3_{VS}_0"])
        self.assertEqual(report["families"]["missing_by_family"]["same_code_and_header"], [twin])

    def test_dead_alias_missing_layout_and_missing_export_are_distinct(self):
        required, product = fixture()
        name = f"g3_{PS}_0"
        del product["recipes"][name]
        self.assertEqual(audit.compare(required, product)["issues"], {"missing-layout": [PS]})
        product["recipes"][name] = layout(PS)
        del product["banks"]["guest"][name]
        issues = audit.compare(required, product)["issues"]
        self.assertIn("missing-export", issues)
        self.assertNotIn("missing-program", issues)
        product["variants"][name] = f"g3_{VS}_0"
        self.assertIn("invalid-alias", audit.compare(required, product)["issues"])

    def test_unknown_cannot_pass_or_be_overridden_by_an_empty_manifest(self):
        required, product = fixture()
        required["files"][0]["gaps"] = ["unknown-format"]
        self.assertIn("input-unknown-format", audit.compare(required, product)["issues"])
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"requirements.json"
            path.write_text(json.dumps(required))
            with self.assertRaisesRegex(ValueError, "Stale"):
                requirements.load(path, requirements.SCHEMA)
            required.pop("sha256")
            required["programs"].clear()
            required["sha256"] = inventory.canonical(required)
            path.write_text(json.dumps(required))
            with self.assertRaisesRegex(ValueError, "incomplete"):
                requirements.load(path, requirements.SCHEMA)

    def test_distinct_input_and_layout_conflicts_are_not_hidden_by_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"a", Path(tmp)/"b"
            a.mkdir()
            b.mkdir()
            name = f"0x{VS}_0.spv"
            (a/name).write_bytes(b"first")
            (b/name).write_bytes(b"second")
            records = []
            self.assertEqual(supplement.programs(f"{a}:{b}", records), [a/name])
            required, product = fixture()
            product["compiled"]["duplicates"] = records
            self.assertIn("conflicting-input", audit.compare(required, product)["issues"])
            (b/name).write_bytes(b"first")
            (b/name).with_suffix(".g3l").write_bytes(b"other")
            records.clear()
            supplement.programs(f"{a}:{b}", records)
            self.assertIn("unproven-duplicate-metadata", audit.compare(required, product)["issues"])

    def test_layout_validation_and_alias_buffers(self):
        required, product = fixture()
        name = f"g3_{VS}_0"
        product["layouts"][name] = layout(PS)
        issues = audit.compare(required, product)["issues"]
        self.assertIn("invalid-layout", issues)
        self.assertIn("compiled-layout-mismatch", issues)
        bindings = dict(base=1, buffers=2, samplers=0, images=0, image_sources=[])
        sig = dict(signature("vertex"), buffers=[1, 2, 3, 25, 28],
                   buffer_names={1:"ssbo_2", 2:"ssbo_3", 3:"constant_alias_2"})
        self.assertEqual(list(audit.mismatches(dict(textures=[]), bindings, sig)), [])
        sig["buffer_names"][3] = "constant_alias_4"
        self.assertEqual(next(audit.mismatches(dict(textures=[]), bindings, sig))["descriptor"], 3)

    def test_bad_source_digest_stops_before_apple_tools(self):
        required, _ = fixture()
        with tempfile.TemporaryDirectory() as tmp, patch.object(audit.package, "inspect") as compiler:
            root = Path(tmp)
            path = root/"requirements.json"
            required["programs"].pop(VS)
            path.write_text(json.dumps(required))
            with self.assertRaises(ValueError):
                audit.verify(None, None, None, path, root/"report")
            compiler.assert_not_called()


class StaticTechnique(unittest.TestCase):
    @staticmethod
    def wad():
        # One linked technique. The stage pair is deliberately not aligned.
        payload = bytearray(201)
        struct.pack_into("<IIII", payload, 0, 0x10008, 0, 1, 16)
        struct.pack_into("<IIQQ", payload, 16, 1, 0, 16, 24)
        base = 40
        struct.pack_into("<I", payload, base+20, 0xaaaa)
        struct.pack_into("<Q", payload, base+32, 0xffffffffffffffff)
        struct.pack_into("<H", payload, base+0x44, 1)
        struct.pack_into("<i", payload, base+0x78, 180-(base+0x78))
        struct.pack_into("<I", payload, 180, 5<<9 | 17<<20)
        for pointer, stage, key in ((0x84, 1, VS), (0x88, 0, PS)):
            struct.pack_into("<i", payload, base+pointer, len(payload)-(base+pointer))
            header = bytearray(40 if stage else 64)
            struct.pack_into("<II", header, 8, len(header), 0xffffffff)
            if not stage:
                header[3] = 1
                header[60:] = bytes((0, 5, 4, 3))
            payload.extend(header + inventory.sc.TOKEN + bytes(4))
            payload.extend(struct.pack("<8sIIQI", b"OrbShdr\7", 8<<8 | stage<<2, 0, int(key, 16), 0))
        return struct.pack("<II56s", 0x770001, len(payload), b"tech") + payload + bytes(-len(payload)%16)

    def test_raw_container_to_independent_static_requirement(self):
        data = self.wad()
        raw = inventory.inventory([("other.wad", len(data), lambda: iter([data]))])
        self.assertEqual(raw["files"][0]["gaps"], [])
        self.assertEqual(set(raw["programs"]), {VS, PS})
        tech = raw["files"][0]["techniques"][0]
        self.assertEqual(tech["permutation"], "ffffffffffffffff")
        self.assertEqual(tech["textures"], [[5, 17]])
        binding = requirements.obligations(raw["programs"][PS], [tech], {"17": {"shape": "texture2d"}})
        self.assertEqual(binding["textures"], [
            {"slot": 5, "source": [255, 4], "semantic": 17, "shape": "texture2d"}])

    def test_unknown_vector_still_reports_raw_programs(self):
        data = bytearray(self.wad())
        struct.pack_into("<I", data, 64+12, len(data))
        raw = inventory.inventory([("nested.wad", len(data), lambda: iter([bytes(data)]))])
        self.assertEqual(set(raw["programs"]), {VS, PS})
        self.assertIn("unknown-package", raw["files"][0]["gaps"])
        self.assertIn("unresolved-header", raw["files"][0]["gaps"])
