# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the actual AIR metadata reader without game files or a Metal device."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import aux_layout
from metal_exports import _reflect


def fixture(key):
    constants, layouts = aux_layout.schema()
    size = constants[key+"_SIZE"]
    members = ", ".join(f'i32 {offset}, i32 {width}, i32 {length}, !"{typ}", !"{name}"'
                        for offset, width, length, typ, name in layouts[key])
    return f'''target triple = "air64-apple-ios26.0"
define void @chosen() {{ ret void }}
!air.fragment = !{{!0}}
!0 = !{{ptr @chosen, !1, !2}}
!1 = !{{}}
!2 = !{{!3}}
!3 = !{{i32 0, !"air.buffer", !"air.buffer_size", i32 {size}, !"air.location_index", i32 0, i32 1, !"air.read", !"air.address_space", i32 2, !"air.struct_type_info", !4, !"air.arg_type_size", i32 {size}, !"air.arg_type_align_size", i32 16, !"air.arg_type_name", !"AuxData", !"air.arg_name", !"push_data"}}
!4 = !{{{members}}}
'''


def reflect(text):
    return _reflect(text, "chosen", "fragment", True)


class AuxLayoutTest(unittest.TestCase):
    def test_same_name_and_slot_distinct_layouts(self):
        scene, gcn = reflect(fixture("SCENE")), reflect(fixture("GCN"))
        none = reflect(fixture("SCENE").replace("!2 = !{!3}", "!2 = !{}"))
        pins = {"library": b'a'*32, "native": b'b'*32}
        table = aux_layout.catalog({"guest": {"chosen": scene, "plain": none},
                                    "supplement": {"chosen": gcn}}, pins)
        self.assertEqual(table["guest"]["fragment"], {"chosen": 1, "plain": 0})
        self.assertEqual(table["supplement"]["fragment"], {"chosen": 2})
        self.assertEqual(table["library"], pins["library"])
        self.assertEqual(table["native"], pins["native"])
        with self.assertRaisesRegex(ValueError, "unknown constant block"):
            aux_layout.catalog({"guest": {"chosen": dict(none, buffers=[0])}}, pins)

    def test_in_bounds_miswrites_and_missing_metadata_are_rejected(self):
        scene = fixture("SCENE")
        for before, after, error in (
            ("i32 124,", "i32 116,", "scene_size"),
            ("i32 128, i32 4,", "i32 120, i32 4,", "logical_scene_size"),
            ("i32 132, i32 4,", "i32 132, i32 8,", "logical_image_sizes"),
            ("i32 132, i32 4, i32 128", "i32 132, i32 4, i32 127", "logical_image_sizes"),
            ('!"uint", !"scene_size"', '!"float", !"scene_size"', "scene_size"),
            ('!"motion_param"', '!"other"', 'motion_param'),
            ('!"air.arg_type_align_size", i32 16', '!"air.arg_type_align_size", i32 8', "alignment"),
            ('!"air.buffer_size", i32 656', '!"air.buffer_size", i32 768', "size"),
            ('!"air.struct_type_info", !4', '!"air.struct_type_info", !9', "member"),
            ('!"air.location_index", i32 0', '!"air.location_index", i32 1', "buffer 0"),
            ('!"AuxData"', '!"Other"', "missing AuxData"),
        ):
            with self.subTest(before=before), self.assertRaisesRegex(ValueError, error):
                reflect(scene.replace(before, after))
        with self.assertRaisesRegex(ValueError, "buf_sizes"):
            reflect(fixture("GCN").replace("i32 56, i32 4", "i32 52, i32 4"))

    def test_source_overlap_and_unsupported_syntax_fail(self):
        source = aux_layout.HEADER.read_text()
        for invalid in (source.replace("uint, 124,", "uint, 116,"),
                        source.replace("uint, 124,", "int, 124,"), source+"invalid\n"):
            with self.assertRaises(ValueError):
                aux_layout.parse_schema(invalid)
