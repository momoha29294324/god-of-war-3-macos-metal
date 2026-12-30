# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded static mesh/material-to-vertex candidate extraction."""
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging/ios"))
import static_mesh


IDENT = "0123456789abcdef"
KEY = 0x12345678
DECL = [[0, 1, 10], [1, 2, 10], [14, 8, 10], [15, 10, 10]]
DECL2 = [[2, 1, 10], [3, 2, 10], [12, 8, 10], [13, 10, 10]]


def record(kind, name, data=b""):
    encoded = name.encode("ascii")
    assert len(encoded) < 56
    head = struct.pack("<II", kind, len(data)) + encoded.ljust(56, b"\0")
    return head + data + b"\0" * ((-len(data)) & 15)


def geometry(sources=(1, 8), material_index=0):
    data = bytearray(0x180)
    struct.pack_into("<I", data, 0, 0x10000)  # model geometry v1
    struct.pack_into("<H", data, 8, 1)
    struct.pack_into("<I", data, 0x18, 0x40)
    data[0x42] = 1
    struct.pack_into("<I", data, 0x44, 0x20)
    struct.pack_into("<H", data, 0x64, 1)
    struct.pack_into("<i", data, 0x70, 0x10)
    struct.pack_into("<i", data, 0x80, 0x20)
    struct.pack_into("<I", data, 0xa0, 0x17)
    struct.pack_into("<H", data, 0xa8, material_index)
    struct.pack_into("<I", data, 0xb0, 1)
    struct.pack_into("<Q", data, 0xb8, 0x30)
    struct.pack_into("<H", data, 0xd0, len(sources))
    struct.pack_into("<i", data, 0xe4, 0x3c)
    for i, source in enumerate(sources):
        data[0x120 + i * 12 + 5] = source
    return bytes(data)


def material(key=KEY, flags=0):
    data = bytearray(0xd8)
    struct.pack_into("<I", data, 0x4c, flags)
    struct.pack_into("<H", data, 0x50, 1)
    struct.pack_into("<I", data, 0x58 + 0x24, key)
    return bytes(data)


def technique(package="tech", decl=DECL, ident=IDENT, key=KEY):
    data = bytearray(0x200)
    struct.pack_into("<I", data, 8, 1)
    struct.pack_into("<I", data, 12, 0x20)
    struct.pack_into("<I", data, 0x20, 1)
    struct.pack_into("<Q", data, 0x28, 0x20)
    struct.pack_into("<Q", data, 0x40, 0x40)
    base, fields, header = 0x60, 0x100, 0x180
    struct.pack_into("<I", data, base + 0x14, key)
    struct.pack_into("<H", data, base + 0x3a, len(decl))
    struct.pack_into("<i", data, base + 0x64, fields - (base + 0x64))
    struct.pack_into("<i", data, base + 0x84, header - (base + 0x84))
    for i, (slot, source, encoding) in enumerate(decl):
        struct.pack_into("<I", data, fields + i * 4, source << 20 | slot << 9 | encoding)
    struct.pack_into("<I", data, header + 8, 40)
    data[header + 12:header + 16] = b"\xff" * 4
    code = header + 40
    struct.pack_into("<II", data, code, 0xbeeb03ff, 1)
    footer = code + 16
    data[footer:footer+8] = b"OrbShdr\x07"
    struct.pack_into("<I", data, footer + 8, (8 << 8) | (1 << 2))
    struct.pack_into("<Q", data, footer + 16, int(ident, 16))
    item = dict(package=package, key=f"{key:08x}", permutation="0000000000000000",
                vertex=ident, vertices=decl, textures=[])
    return record(0x770001, package, bytes(data)), item


def fixture(sources=(1, 8), decls=(DECL,), duplicate_geometry=False, geo=None,
            material_key=KEY, material_flags=0, referenced=True):
    parts = [record(2, "group"), record(1, "mat"), record(1, "geo" if referenced else "absent"),
             record(0x520001, "model", struct.pack("<I", 0x20000)), record(3, "end"),
             record(0x560001, "mat", material(material_key, material_flags)),
             record(0x520001, "geo", geometry(sources) if geo is None else geo)]
    if duplicate_geometry:
        parts.append(record(0x520001, "geo", geometry(sources)))
    items = []
    for i, decl in enumerate(decls):
        blob, item = technique("tech" + str(i), decl)
        parts.append(blob)
        items.append(item)
    data = b"".join(parts)
    return data, dict(size=len(data), techniques=items)


class StaticMeshTests(unittest.TestCase):
    def test_actual_model_material_edge_selects_slots_per_distinct_declaration(self):
        data, info = fixture(decls=(DECL, DECL2))
        result = static_mesh.extra_modes(data, info)
        self.assertEqual(result, {
            (IDENT, tuple(map(tuple, DECL))): {(0, 14)},
            (IDENT, tuple(map(tuple, DECL2))): {(2, 12)},
        })

    def test_full_and_rigid_are_not_repeated(self):
        for sources in ((1, 2, 8, 10), (1, 2)):
            with self.subTest(sources=sources):
                self.assertEqual(static_mesh.extra_modes(*fixture(sources=sources)), {})

    def test_only_same_wad_link_and_matching_material_key_are_used(self):
        for options in ({"referenced": False}, {"material_key": KEY + 1},
                        {"material_flags": 0x1000}, {"duplicate_geometry": True}):
            with self.subTest(options=options):
                self.assertEqual(static_mesh.extra_modes(*fixture(**options)), {})

    def test_inventory_declaration_must_match_the_raw_technique(self):
        data, info = fixture()
        fake = dict(info["techniques"][0], vertices=DECL2)
        info["techniques"] = [fake]
        self.assertEqual(static_mesh.extra_modes(data, info), {})

    def test_truncated_or_out_of_record_mesh_pointer_is_rejected(self):
        bad = bytearray(geometry())
        struct.pack_into("<i", bad, 0xe4, 0x7fffffff)
        with self.assertRaisesRegex(ValueError, "outside"):
            static_mesh.extra_modes(*fixture(geo=bytes(bad)))
        with self.assertRaisesRegex(ValueError, "outside"):
            static_mesh.extra_modes(*fixture(geo=struct.pack("<I", 0x10000)))

    def test_reject_unverified_length_invalid_declaration_and_excess_work(self):
        data, info = fixture()
        with self.assertRaisesRegex(ValueError, "verified"):
            static_mesh.extra_modes(data, dict(info, size=len(data) + 1))
        with self.assertRaisesRegex(ValueError, "declaration"):
            static_mesh.extra_modes(data, dict(info, techniques=[dict(info["techniques"][0], vertices=[[0, True, 1]])]))
        with patch.object(static_mesh, "_MAX_WORK", 1), self.assertRaisesRegex(ValueError, "work limit"):
            static_mesh.extra_modes(data, info)
        with patch.object(static_mesh, "_MAX_MASKS", 0), self.assertRaisesRegex(ValueError, "Too many"):
            static_mesh.extra_modes(data, info)

    def test_empty_streams_produce_empty_enabled_slots(self):
        data, info = fixture(sources=())
        self.assertEqual(static_mesh.extra_modes(data, info), {(IDENT, tuple(map(tuple, DECL))): {()}})


if __name__ == "__main__":
    unittest.main()
