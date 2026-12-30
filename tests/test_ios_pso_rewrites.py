# SPDX-License-Identifier: GPL-2.0-or-later
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import pso_rewrites as rw
import pso_seed
import update_pso_manifest as updater


def render(rt, formats, strides):
    attrs = [[0, 0, 0] for _ in range(31)]
    layouts = [[0, 1, 1] for _ in range(31)]
    for i, (fmt, stride) in enumerate(zip(formats, strides)):
        attrs[i] = [fmt, 0, rw.SLOTS[i]]
        layouts[rw.SLOTS[i]] = [stride, 1, 1]
    colors = [rw.EMPTY.copy() for _ in range(8)]
    colors[0][0] = rt
    return [[1, "clip_g3_vertex"], [0, "fragment"], [1,0,0,1,1,3,0,0,1,1,0,1],
            colors, attrs, layouts]


class Rewrites(unittest.TestCase):
    def test_depth_sharing_roundtrip_and_dedup(self):
        base = render(0, [30, 29, 31, 9, 18], [40, 8, 40, 40, 40])
        before = deepcopy(base)
        packed = dict(rw.variants(base, {}))["mesh-input"]
        self.assertEqual(base, before)
        self.assertEqual(packed[4][:5], [[30,0,16], [29,0,17], [31,0,16], [9,28,16], [18,32,16]])
        self.assertEqual(list(updater.descriptor_changes("R", packed)), [("mesh-input", base)])
        rows = [("R", ["old", base]), ("C", ["compute", ["C", [0, "c"]], "C"]),
                ("R", ["observed", packed])]
        self.assertEqual(rw.candidates(rows, {}), {})
        base[4][1][2] = 16
        self.assertFalse(list(rw.variants(base, {})))

    def test_fill_and_quad_guards(self):
        fill = render(81, [], [])
        fill[:2] = [[0, "g3_2bde139b2d7fe5be_0"], [0, "g3_2bde139bde4ef56e_0"]]
        mapped = dict(rw.variants(fill, {}))["fill-mapping"]
        self.assertEqual(list(updater.descriptor_changes("R", mapped)), [("fill-mapping", fill)])
        fill[2][0] = 2
        self.assertFalse(list(rw.variants(fill, {})))
        quad = render(80, [29,30,29,29,30,31,31], [48]*7)
        quad[:2] = [[1, "clip_g3_558438755163cc2e_0"], [0, "g3_55843875f540132a_0"]]
        variants = dict(rw.variants(quad, {}))
        self.assertEqual(len(variants), 3)
        both = variants["quad-input+overlay-rt1"]
        self.assertEqual(both[3][1], rw.RETAINED)
        self.assertEqual(both[4:], variants["quad-input"][4:])
        self.assertEqual([a[1] for a in both[4][:7]], [0,8,20,28,36,0,0])
        self.assertFalse(list(rw.variants(both, {})))
        quad[3][1][0] = 80
        self.assertFalse(list(rw.variants(quad, {})))

    def test_single_sample_specialization_requires_same_route_code_and_length(self):
        def obj(stage, lib, code=b"code", size=40):
            return (0,0,0,0,0,size,stage,code,b"",bytes([lib])*32)
        objects = [obj(3,1), obj(0,2), obj(0,3), obj(0,4,b"other"), obj(0,5,size=48), obj(1,6)]
        routes = [(8 if i == 2 else 7, i, 0) for i in range(len(objects))]
        choices = rw.multisample_libraries(routes, objects)
        base = render(81, [30, 31, 31], [28]*3)
        base[1] = [3, "01"*32]
        base[2][9] = 3
        double = dict(rw.variants(base, choices))["sample-library"]
        self.assertEqual(double[1], [3, "02"*32])
        self.assertEqual(double[2][0], 2)
        self.assertEqual(double[3:], base[3:])
        for extra in ([], [obj(0,2), obj(0,3), obj(0,4)]):
            bank = objects[:1] + extra
            choices = rw.multisample_libraries([(7,i,0) for i in range(len(bank))], bank)
            self.assertFalse(list(rw.variants(base, choices)))

    def test_probe_rejection_partial_output_image_change_and_rerun(self):
        sid = "a"*64
        base = render(80, [30, 31, 31], [28]*3)
        data = pso_seed.encode([pso_seed.canonical("R", ["base", base])], sid)
        pins = dict(shader_id=sid, shader_image_sha256=hashlib.sha256(b"image").digest())
        with tempfile.TemporaryDirectory() as temp, patch.object(rw.index, "tables", return_value=([], [])), \
                patch.object(rw, "build_probe"), patch.object(rw, "probe_descriptors") as probe:
            image = Path(temp) / "image"
            image.write_bytes(b"image")
            args = image, {rw.index.MEMBER: None}, pins
            probe.return_value = []
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                rw.expand(data, *args)
            probe.return_value = ["rejected"]
            self.assertEqual(rw.expand(data, *args), (data, {"rejected": 1}))
            probe.return_value = ["ok"]
            merged, counts = rw.expand(data, *args)
            self.assertTrue(merged.startswith(data))
            self.assertEqual(counts, {"overlay-rt1": 1})
            probe.reset_mock()
            self.assertEqual(rw.expand(merged, *args), (merged, {}))
            probe.assert_not_called()
            image.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                rw.expand(data, *args)
