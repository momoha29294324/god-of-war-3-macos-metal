# SPDX-License-Identifier: GPL-2.0-or-later
from copy import deepcopy
import hashlib
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import pso_seed
import shader_image
import update_pso_manifest as updater

SID = "1"*64
BANKS = ({"v": "vertex", "f": "fragment", "c": "compute"}, {})
R = ["opaque-render-key", [[0, "v"], [0, "f"], [1,0,0,1,1,3,0,0,0,0,0,0], [[0]*9]*8, [], []]]
C = ["opaque-compute-key", ["C", [0, "c"]], "C"]


def capture(*rows, sid=SID):
    return ("\n".join([pso_seed.CAPTURE_MAGIC + "\t" + sid,
                       *(pso_seed.canonical(k, row) for k, row in rows)])+"\n").encode()


class PsoSeed(unittest.TestCase):
    def test_large_envelope_and_stage_bound_immutable_prebake(self):
        key = "a"*64
        row = ["kernel", ["C", [3, key]], "C"]
        banks = (*BANKS, {key: "compute"})
        data = capture(("C", row))
        self.assertEqual(pso_seed.parse(data, pso_seed.CAPTURE_MAGIC, SID, banks), [("C", row)])
        for exports in (BANKS, (*BANKS, {}), (*BANKS, {key: "fragment"})):
            with self.assertRaises(ValueError):
                pso_seed.parse(data, pso_seed.CAPTURE_MAGIC, SID, exports)
        with self.assertRaises(ValueError):
            pso_seed.parse(data.replace(key.encode(), b"A"*64), pso_seed.CAPTURE_MAGIC, SID)
        line = pso_seed.canonical("C", row)
        encoded = pso_seed.encode([line]*16341, SID)
        self.assertEqual(len(pso_seed.parse(encoded, pso_seed.SEED_MAGIC, SID, banks)), 16341)
        with self.assertRaisesRegex(ValueError, "row limit"):
            pso_seed.encode([line]*(pso_seed.MAX_ROWS+1), SID)

    def test_merge_uses_full_descriptor_and_keeps_first_label(self):
        variant = deepcopy(R)
        variant[1][2][0] = 2  # Same label, different sample count.
        original = [("R", R), ("C", C)]
        later = [("R", ["renamed", R[1]]), ("C", ["another", C[1], "C"]), ("R", variant)]
        self.assertEqual(pso_seed.merge_rows([original, later]),
                         [pso_seed.canonical(k, row) for k, row in original + [("R", variant)]])

    def test_image_specific_seeds_are_bound_nonempty_and_unique(self):
        manifests = sorted((shader_image.SOURCE_SEED.parent / "pso_seeds").glob("*.tsv"))
        self.assertTrue(manifests)
        for path in manifests:
            with self.subTest(image=path.stem):
                data = shader_image.repository_seed(path.stem)
                rows = pso_seed.parse(data, pso_seed.SEED_MAGIC, path.stem)
                self.assertTrue(rows)
                self.assertEqual(pso_seed.encode(pso_seed.merge_rows([rows]), path.stem), data)

    def test_repository_seed_requires_exact_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp) / "pso_manifest.tsv"
            keyed = base.parent / "pso_seeds" / (SID + ".tsv")
            keyed.parent.mkdir()
            rows = [pso_seed.canonical("C", C)]
            base.write_bytes(pso_seed.encode(rows, "2"*64))
            with patch.object(shader_image, "SOURCE_SEED", base):
                keyed.write_bytes(pso_seed.encode(rows, SID))
                self.assertEqual(shader_image.repository_seed(SID), keyed.read_bytes())
                self.assertEqual(shader_image.repository_seed("2"*64), base.read_bytes())
                self.assertEqual(shader_image.repository_seed("3"*64), pso_seed.encode([], SID))
                with self.assertRaises(ValueError):
                    shader_image.repository_seed("../" + SID)
                for bad in (base.read_bytes(), pso_seed.encode([], SID), b"x" * (pso_seed.LIMIT + 1)):
                    keyed.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        shader_image.repository_seed(SID)

    def test_checked_in_seed_and_strict_rows(self):
        data = shader_image.SOURCE_SEED.read_bytes()
        header = data.splitlines()[0].decode().split("\t")
        self.assertEqual(header[0], pso_seed.SEED_MAGIC)
        pso_seed.parse(data, pso_seed.SEED_MAGIC, SID if header[1] == "-" else header[1])
        self.assertEqual(pso_seed.parse(pso_seed.encode([], SID), pso_seed.SEED_MAGIC, SID, BANKS), [])
        self.assertEqual(pso_seed.parse(capture(("R", R), ("C", C)), pso_seed.CAPTURE_MAGIC, SID, BANKS),
                         [("R", R), ("C", C)])
        for data in (capture(("C", C), sid="2"*64), capture(("C", ["bad", ["C", [0, "f"]], "C"])),
                     capture(("C", ["dynamic", ["C", [2, "c"]], "C"])),
                     capture(("C", ["bool", ["C", [False, "c"]], "C"])),
                     capture(("R", R)) + b"junk\n"):
            with self.assertRaises(ValueError):
                pso_seed.parse(data, pso_seed.CAPTURE_MAGIC, SID, BANKS)

    def test_review_exact_package_for_atomic_update_and_preserve_order(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            image, pair, run1, run2, out, base = [d/name for name in
                ("shaders.img", "Pair.plist", "a.tsv", "b.tsv", "out.tsv", "base.tsv")]
            unrelated = pso_seed.encode([pso_seed.canonical("R", R)], "2"*64)
            base.write_bytes(unrelated)
            self.assertEqual(pso_seed.skip_unrelated_default(unrelated, SID), pso_seed.encode([], SID))
            with self.assertRaises(ValueError):
                pso_seed.skip_unrelated_default(unrelated + b"invalid\n", SID)
            image.write_bytes(b"graphics")
            pair.write_bytes(plistlib.dumps(dict(play=True, shader_id=SID,
               shader_image_sha256=hashlib.sha256(image.read_bytes()).digest())))
            run1.write_bytes(capture(("C", C), ("R", R)))
            run2.write_bytes(capture(("R", R)))
            class Span:
                size = 5
                def chunks(self):
                    return [b"guest"]
            class Resource:
                @staticmethod
                def dm_entries(path):
                    assert path == image
                    return {"graphics/guest.metallib": Span()}
            with patch.object(shader_image, "read_native", return_value=b"fixture"), \
                 patch.object(shader_image, "native_payload", return_value={"library": b"supplement"}), \
                 patch.object(shader_image, "resources", return_value=Resource()), \
                 patch.object(updater, "exports", side_effect=lambda b: BANKS[b == b"supplement"]), \
                 patch.object(shader_image, "SOURCE_SEED", base):
                with self.assertRaisesRegex(ValueError, "matching shader-image identity"):
                    updater.update(d, image, pair, base, [run1, run2])
                args = (d, image, pair, None, [run1, run2])
                self.assertEqual(updater.update(*args)["duplicates"], 1)
                self.assertFalse(out.exists())
                updater.update(*args, output=out)
                before = out.read_bytes()
                self.assertEqual(pso_seed.parse(before, pso_seed.SEED_MAGIC, SID, BANKS), [("C", C), ("R", R)])
                keyed = d / "pso_seeds" / (SID + ".tsv")
                keyed.parent.mkdir()
                keyed.write_bytes(before)
                self.assertEqual(updater.update(*args)["duplicates"], 3)
                shipped = d / "pso_manifest.tsv"
                seed = pso_seed.encode([pso_seed.canonical("C", C)], SID)
                shipped.write_bytes(seed)
                pins = plistlib.loads(pair.read_bytes())
                pins["bundled_pso"] = dict(version=1, bytes=len(seed), sha256=hashlib.sha256(seed).digest())
                pair.write_bytes(plistlib.dumps(pins))
                with patch("shader_package.graphics_pins_for_inspection", return_value=pins):
                    self.assertEqual(updater.update(*args)["coverage"]["missing"], 1)
                    self.assertEqual(updater.update(d, image, pair, keyed, [run1])["coverage"]["missing"], 0)
                    with self.assertRaisesRegex(ValueError, "cannot replace"):
                        updater.update(*args, output=shipped)
                    report = updater.update(*args, paired_output=d / "patched")
                    self.assertEqual(report["coverage"]["missing"], 1)
                    self.assertEqual(report["base_sha256"], hashlib.sha256(seed).hexdigest())
                    self.assertEqual((d / "patched/pso_manifest.tsv").read_bytes(), before)
                    self.assertEqual(shipped.read_bytes(), seed)
                    shipped.write_bytes(before)
                    with self.assertRaisesRegex(ValueError, "metadata"):
                        updater.update(*args)
                    with self.assertRaisesRegex(ValueError, "metadata"):
                        updater.update(*args, paired_output=d / "wrong")
                    self.assertFalse((d / "wrong").exists())
                del pins["bundled_pso"]
                pair.write_bytes(plistlib.dumps(pins))
                run2.write_bytes(capture(("R", R), sid="3"*64))
                with self.assertRaises(ValueError):
                    updater.update(*args, output=out)
                self.assertEqual(out.read_bytes(), before)

    def test_coverage_counts_layouts_per_capture_and_unique_additions(self):
        grouped = deepcopy(R)
        grouped[1][3][0] = [80, 0, 1, 0, 0, 1, 0, 0, 15]
        grouped[1][2][-1] = 1
        grouped[1][4] = [[30, 0, 16], [9, 28, 16]] + [[0, 0, 0]] * 29
        grouped[1][5] = [[0, 1, 1]] * 31
        grouped[1][5][16] = [40, 1, 1]
        split = deepcopy(grouped)
        split[1][4][1] = [9, 0, 17]
        split[1][5][17] = [40, 1, 1]
        base = [("R", split)]
        a = [("R", ["alias", split[1]]), ("R", grouped), ("R", grouped)]
        b = [("R", grouped), ("C", C)]
        audit = updater.coverage([base, a, b])
        self.assertEqual(audit, dict(base=1, requested=3, covered=1, missing=2, added={"R": 1, "C": 1},
            captures=[dict(requested=2, covered=1, missing=1, added=1),
                      dict(requested=2, covered=0, missing=2, added=1)]))
        self.assertEqual(updater.coverage([base + a + b, b, a])["missing"], 0)
        with self.assertRaisesRegex(ValueError, "empty"):
            updater.coverage([base, []])
        depth = deepcopy([base, a, b])
        for group in depth:
            for kind, row in group:
                if kind == "R":
                    row[1][3][0][0] = 0
        records = updater.attribution(depth)["records"]
        self.assertEqual(records[0]["matches"], [dict(change="mesh-input", base_record=1)])
        self.assertEqual(records[0]["record"], 2)
        self.assertEqual(records[0]["captures"], [1, 2])
        self.assertEqual(records[1]["label"], "unmatched")
        self.assertEqual(updater.attribution([base, a])["counts"], {"unmatched": 1})

    def test_attribution_requires_exact_descriptor_after_removing_one_change(self):
        original = deepcopy(R)
        original[1][1][1] = "g3_2bde139bde4ef56e_0"
        original[1][3][0][0] = 80
        original[1][3][1] = [0, 0, 1, 0, 0, 1, 0, 0, 15]
        mapped, overlay, msaa, both = [deepcopy(original) for _ in range(4)]
        mapped[1][2][6] = 1
        overlay[1][3][1] = [80, 0, 1, 0, 0, 1, 0, 0, 0]
        msaa[1][2][0] = 2
        both[1][2][6] = 1
        both[1][2][0] = 2
        groups = [[("R", original)], [("R", r) for r in (mapped, overlay, msaa, both)]]
        before = deepcopy(groups)
        self.assertEqual([r["label"] for r in updater.attribution(groups)["records"]],
                         ["fill-mapping", "overlay-rt1", "sample-count", "unmatched"])
        self.assertEqual(groups, before)

    def test_paired_patch_preserves_other_pins_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "Game"
            pins = dict(shader_id=SID, play=True, functions=10, bundled_pso={})
            data = pso_seed.encode(pso_seed.merge_rows([[("R", R)]]), SID)
            updater.write_pair(dest, pins, data)
            receipt = plistlib.loads((dest / "Pair.plist").read_bytes())
            self.assertEqual(dict(receipt, bundled_pso={}), pins)
            self.assertEqual(pso_seed.bundled_bytes((dest / "pso_manifest.tsv").read_bytes(), receipt)["rows"], 1)
            with self.assertRaisesRegex(ValueError, "new directory"):
                updater.write_pair(dest, pins, data)
            with self.assertRaisesRegex(ValueError, "exact paired"):
                updater.write_pair(dest / "bad", dict(pins, shader_id="2"*64), data)
            self.assertFalse((dest / "bad").exists())


if __name__ == "__main__":
    unittest.main()
