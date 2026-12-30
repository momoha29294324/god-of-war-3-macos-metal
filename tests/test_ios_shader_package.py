# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise real iPhoneOS AIR, paired images, and rejected embedded shader data."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import aux_layout
from build import SHADERS, info, pin
from images import pack_image
from shader_image import image_pins, pack
from shader_package import PREFIX, digest, indexed_first_use_linked, inspect, reject_embedded
from shader_coverage import compare
from test_ios_shader_coverage import fixture, VS, PS


class RuntimeLoaderSymbolTest(unittest.TestCase):
    def test_reviewed_old_and_live_slot_entry_points(self):
        required = {"_g3LiveResolve", "_gcn_compile", "_gcn_shader_is_compatible"}
        old = "-[G3Screen liveStage:vertex:draw:token:error:]"
        current = "-[G3Screen liveStage:vertex:draw:token:liveSlot:error:]"
        self.assertTrue(indexed_first_use_linked(required | {old}))
        self.assertTrue(indexed_first_use_linked(required | {current}))
        self.assertFalse(indexed_first_use_linked(required))
        self.assertFalse(indexed_first_use_linked(required | {
            "-[G3Screen liveStage:vertex:draw:token:unrecognized:error:]",
        }))
        for sym in required:
            with self.subTest(missing=sym):
                self.assertFalse(indexed_first_use_linked((required - {sym}) | {current}))


@unittest.skipUnless(os.environ.get("GOW3_TOUCHNX") and shutil.which("xcrun"),
                     "needs Apple iPhoneOS tools and GOW3_TOUCHNX")
class OfflineArtifactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.storage = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.storage.cleanup)
        cls.tn = Path(os.environ["GOW3_TOUCHNX"])
        root = Path(cls.storage.name)
        cls.good = cls.package(root / "complete", omit=False)
        cls.missing = cls.package(root / "missing", omit=True)

    @staticmethod
    def library(root, key, code):
        source = root / (key + ".metal")
        source.write_text("#include <metal_stdlib>\nusing namespace metal;\n" + code)
        air, lib = source.with_suffix(".air"), source.with_suffix(".metallib")
        subprocess.run(["xcrun", "--sdk", "iphoneos", "metal", "-target", "air64-apple-ios26.0",
                        "-std=metal4.0", "-c", source, "-o", air], check=True)
        subprocess.run(["xcrun", "--sdk", "iphoneos", "metallib", air, "-o", lib], check=True)
        return lib.read_bytes()

    @classmethod
    def package(cls, root, omit):
        root.mkdir()
        required, model = fixture()
        display = cls.library(root, "display", """
            vertex float4 g3_screen_vertex() { return float4(1); }
            fragment float4 g3_screen_fragment() { return float4(0); }
            kernel void g3_read_depth() {}
        """)
        guest = cls.library(root, "guest", f"fragment float4 g3_{PS}_0() {{ return float4(0); }}")
        name = f"g3_{VS}_0"
        inputs = {name: (f"vertex float4 {name}() {{ return float4(1); }}\n"
                         f"vertex float4 clip_{name}() {{ return float4(2); }}")}
        if omit:
            del inputs[name]
            model["compiled"]["programs"].pop(name)
            model["layouts"].pop(name)
            # Even the conventional source index is regenerated without the ID.
            model["catalog"].pop(VS)
        library = cls.library(root, "extra", "kernel void g3_video_gamma() {}\n"
                              "kernel void g3_ps4_material_detile() {}\n" + "\n".join(inputs.values()))
        native = root / "native.plist"
        native.write_bytes(plistlib.dumps(dict(library=library, compiled=model["compiled"],
                                              layouts=model["layouts"], variants={}, fetches={}),
                                         fmt=plistlib.FMT_BINARY))
        binary = root / "GOW3"
        subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-target", "arm64-apple-ios26.0",
                        "-Wl,-no_adhoc_codesign", "-x", "c", "-", "-o", binary],
                       input=b"void bb_recomp_init(void) {} int main(void) {return 0;}", check=True)
        meta = dict(target="iphoneos", title="CUSA01740", metal="4.0", minimum_os="26.0", deferred=[],
                    programs=[dict(function=k, **v) for k, v in model["programs"].items()],
                    sha256=digest(guest), display_sha256=digest(display))
        rows = [f"{k}\t{offset}\t{length}\t{stage}\t{sha}\t{path}\n"
                for k, (stage, sha, path, offset, length) in model["catalog"].items()]
        data = dict(library=guest, display=display, meta=json.dumps(meta).encode(),
                    programs="".join(rows).encode())
        files = {SHADERS[k]: v for k, v in data.items()}
        recipe = "ShaderCatalog/" + PS + "_0.recipe"
        files[recipe] = model["recipes"][f"g3_{PS}_0"]
        entries = []
        for i, (key, blob) in enumerate(files.items()):
            path = root / str(i)
            path.write_bytes(blob)
            entries.append(("graphics/" + key, path))
        base = root / "base.img"
        pack_image(cls.tn, base, root / "work", entries)
        before = digest(base.read_bytes())
        image = root / "shaders.img"
        pack(cls.tn, base, native, image)
        if digest(base.read_bytes()) != before:
            raise AssertionError("packing changed the source image")
        pair = dict(play=True, shaders=pin(image), **image_pins(cls.tn, image),
                    **{k: bytes.fromhex(digest(v)) for k, v in data.items()})
        from tools.resource_files import dm_entries
        pair["aux_layouts"] = aux_layout.from_entries(dm_entries(image), pair)
        ipa = root / "audit.ipa"
        with zipfile.ZipFile(ipa, "w") as z:
            z.write(binary, PREFIX + "GOW3")
            z.writestr(PREFIX + "Info.plist", plistlib.dumps(info(play=True) | {"CFBundleVersion":"20"}))
            z.writestr(PREFIX + "Game/Pair.plist", plistlib.dumps(pair))
        return dict(required=required, image=image, ipa=ipa, binary=binary,
                    native=native, library=library, pair=pair, recipe=recipe)

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)

    @staticmethod
    def inspect(ipa, image, tn):
        # The tiny synthetic main has no game renderer class symbols. Keep CPU,
        # iOS deployment, Mach-O section, image identity and AIR checks enabled.
        with patch("metal_guard.check_graphics"):
            return inspect(ipa, image, tn)

    def repack_ipa(self, name, replacements=None, additions=()):
        replacements = replacements or {}
        out = self.scratch / name
        with zipfile.ZipFile(self.good["ipa"]) as old, zipfile.ZipFile(out, "w") as new:
            for entry in old.infolist():
                data = replacements[entry.filename] if entry.filename in replacements else old.read(entry)
                new.writestr(entry, data)
            for member, data in additions:
                new.writestr(member, data)
        return out

    def test_reject_missing_or_incorrect_layout_table(self):
        pair = self.good["pair"]
        table = pair["aux_layouts"]
        for i, wrong in enumerate(({}, dict(table, version=999), dict(table, guest={}),
                                   dict(table, supplement=table["guest"]))):
            changed = dict(pair, aux_layouts=wrong)
            ipa = self.repack_ipa(f"wrong-aux-{i}.ipa", {PREFIX+"Game/Pair.plist": plistlib.dumps(changed)})
            with self.assertRaisesRegex(ValueError, "AUX layouts"):
                self.inspect(ipa, self.good["image"], self.tn)

    def test_real_rebuild_and_repin_cannot_hide_omission(self):
        reports = [compare(self.good["required"], self.inspect(case["ipa"], case["image"], self.tn))
                   for case in (self.good, self.missing)]
        good, bad = reports
        self.assertEqual(good["status"], "pass", good["issues"])
        self.assertEqual(good["product"]["native"], digest(self.good["native"].read_bytes()))
        self.assertEqual(good["product"]["shader_id"], self.good["pair"]["shader_id"])
        self.assertEqual(good["product"]["seed_fingerprint"], self.good["pair"]["seed_fingerprint"])
        self.assertNotIn("section", good["product"])
        for field in ("pair", "native", "shader_id", "seed_fingerprint"):
            self.assertNotEqual(good["product"][field], bad["product"][field], field)
        self.assertEqual(bad["status"], "blocked")
        self.assertEqual(bad["issues"]["missing-program"], [VS])
        self.assertEqual(bad["issues"]["missing-catalog-row"], [VS])

    def test_wrong_and_same_index_corrupted_images_are_rejected(self):
        with self.assertRaises(ValueError):
            self.inspect(self.good["ipa"], self.missing["image"], self.tn)

        # Flip data bytes without changing the image size or index. Both the
        # combined native table and an ordinary recipe are fingerprinted.
        from tools.resource_files import dm_entries
        for number, member in enumerate(("graphics/native.plist", "graphics/" + self.good["recipe"],
                                         "graphics/fingerprint.txt")):
            with self.subTest(member=member):
                image = self.scratch / (str(number) + ".img")
                shutil.copyfile(self.good["image"], image)
                span = dm_entries(image)[member]
                with image.open("r+b") as stream:
                    stream.seek(span.offset + span.size // 2)
                    original = stream.read(1)
                    self.assertEqual(len(original), 1)
                    stream.seek(-1, 1)
                    stream.write(bytes([original[0] ^ 1]))
                self.assertEqual(pin(image), self.good["pair"]["shaders"])
                with self.assertRaises(ValueError):
                    self.inspect(self.good["ipa"], image, self.tn)

    def test_pair_fingerprint_fields_are_all_required(self):
        for field in ("native", "shader_id", "seed_fingerprint", "shader_image_sha256"):
            with self.subTest(field=field):
                pair = dict(self.good["pair"])
                pair[field] = b"\0" * 32 if isinstance(pair[field], bytes) else "0" * 64
                ipa = self.repack_ipa(field + ".ipa", {PREFIX + "Game/Pair.plist": plistlib.dumps(pair)})
                with self.assertRaises(ValueError):
                    self.inspect(ipa, self.good["image"], self.tn)

    def test_runtime_member_pins_are_bound_to_the_offline_audited_image(self):
        from graphics_integrity import runtime_pins
        from shader_image import resources
        original = runtime_pins(resources(self.tn).dm_entries(self.good["image"]))
        pair = dict(self.good["pair"], graphics_integrity=original)
        self.assertEqual(original["version"], 1)
        valid = self.repack_ipa("valid-pins.ipa", {PREFIX+"Game/Pair.plist": plistlib.dumps(pair)})
        self.inspect(valid, self.good["image"], self.tn)
        info20 = info(play=True) | {"CFBundleVersion": "23"}
        missing = self.repack_ipa("missing-pins.ipa", {
            PREFIX+"Info.plist": plistlib.dumps(info20),
            PREFIX+"Game/Pair.plist": plistlib.dumps(self.good["pair"]),
        })
        with self.assertRaisesRegex(ValueError, "Missing signed runtime member pins"):
            self.inspect(missing, self.good["image"], self.tn)
        recipes = dict(original["recipes"])
        member = next(iter(recipes))
        recipes[member] = bytes(32)
        for anchors in ({"version": 1}, dict(original, recipes=recipes),
                        dict(original, version=True), dict(original, seed=bytes(32)),
                        dict(original, prebake_index=bytes(32))):
            with self.subTest(anchors=anchors.keys()):
                ipa = self.repack_ipa("invalid-pins.ipa", {
                    PREFIX+"Game/Pair.plist": plistlib.dumps(dict(pair, graphics_integrity=anchors)),
                })
                with self.assertRaisesRegex(ValueError, "runtime member pins"):
                    self.inspect(ipa, self.good["image"], self.tn)

    def test_bundled_manifest_is_an_exact_audited_ipa_resource(self):
        from graphics_integrity import runtime_pins
        from shader_image import resources
        from pso_seed import SEED_MAGIC
        entries=resources(self.tn).dm_entries(self.good["image"])
        if "graphics/pso_manifest.tsv" in entries:
            self.fail("new packer produced an external PSO manifest")
        pair = dict(self.good["pair"], graphics_integrity=runtime_pins(entries))
        name=PREFIX+"Game/pso_manifest.tsv"
        seed=(SEED_MAGIC+"\t"+pair["shader_id"]+"\n").encode()
        pair["bundled_pso"]=dict(version=1,bytes=len(seed),sha256=hashlib.sha256(seed).digest())
        pairs={PREFIX+"Game/Pair.plist":plistlib.dumps(pair)}
        missing=self.repack_ipa("app-seed-missing.ipa",pairs)
        with self.assertRaisesRegex(ValueError,"bundled PSO seed"):
            self.inspect(missing,self.good["image"],self.tn)
        good=self.repack_ipa("app-seed-ok.ipa",pairs,[(name,seed)])
        self.inspect(good,self.good["image"],self.tn)
        stale=seed.replace(pair["shader_id"].encode(),b"0"*64,1)
        corrupted=self.repack_ipa("app-seed-corrupt.ipa",pairs,[(name,stale)])
        with self.assertRaisesRegex(ValueError,"Bundled PSO seed"):
            self.inspect(corrupted,self.good["image"],self.tn)
        pair["bundled_pso"]=dict(version=1,bytes=len(stale),sha256=hashlib.sha256(stale).digest())
        wrong=self.repack_ipa("app-seed-wrong-shader.ipa",{PREFIX+"Game/Pair.plist":plistlib.dumps(pair)},[(name,stale)])
        with self.assertRaisesRegex(ValueError,"exact paired shader ID"):
            self.inspect(wrong,self.good["image"],self.tn)

    def test_old_macho_shader_section_is_rejected(self):
        for segment in ("__TEXT", "__DATA"):
            with self.subTest(segment=segment):
                binary = self.scratch / ("legacy-" + segment)
                subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-target", "arm64-apple-ios26.0",
                                "-Wl,-no_adhoc_codesign",
                                "-Wl,-sectcreate," + segment + ",__g3metal," + str(self.good["native"]),
                                "-x", "c", "-", "-o", binary],
                               input=b"void bb_recomp_init(void) {} int main(void) {return 0;}", check=True)
                with self.assertRaisesRegex(ValueError, "__g3metal"):
                    reject_embedded(binary)
                ipa = self.repack_ipa(segment + ".ipa", {PREFIX + "GOW3": binary.read_bytes()})
                with self.assertRaisesRegex(ValueError, "__g3metal"):
                    self.inspect(ipa, self.good["image"], self.tn)

    def test_loose_ipa_shader_data_is_rejected(self):
        hidden = (("nested/Extras.METALLIB", self.good["library"]),
                  ("nested/Native.PLIsT", self.good["native"].read_bytes()),
                  ("nested/shader.air", b"AIR"), ("nested/program.g3l", b"layout"),
                  ("nested/program.g3v", b"fetch"), ("nested/other.recipe", b"recipe"),
                  ("nested/shaders.img", b"graphics"))
        for number, (name, data) in enumerate(hidden):
            with self.subTest(name=name):
                member = PREFIX + name
                with self.assertRaisesRegex(ValueError, "shaders.img"):
                    reject_embedded(self.good["binary"], [member])
                ipa = self.repack_ipa(str(number) + ".ipa", additions=[(member, data)])
                with self.assertRaisesRegex(ValueError, "shaders.img"):
                    self.inspect(ipa, self.good["image"], self.tn)
