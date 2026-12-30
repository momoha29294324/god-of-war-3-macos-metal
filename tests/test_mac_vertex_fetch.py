"""Offline vertex-specialization tests; game data is never copied into the tree."""

from pathlib import Path
import os
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from supplement import layout
from vertex_fetch import descriptor_specialization, vertex_fetch


def fixture(attrs):
    """Create a minimal v33 cache fixture from test-only values."""
    shader = 0x123456789ABCDEF0
    marker = 7200
    meta = bytearray(marker + 256)
    struct.pack_into("<II", meta, 0, 0x41520011, 33)
    key = shader ^ ((0x9e3779b9 + (shader << 12) + (shader >> 4)) & 0xffffffffffffffff)
    struct.pack_into("<Q", meta, 8, key)
    struct.pack_into("<I", meta, 36, 3)
    meta[332:336] = b"0000"
    struct.pack_into("<Q", meta, marker, shader)
    struct.pack_into("<Q", meta, marker + 32, 16)
    struct.pack_into("<Q", meta, 460, 40)
    struct.pack_into("<IbbQ", meta, 468, 16, -1, -1, len(attrs))
    for i in range(len(attrs)):
        meta[482 + 9 * i:491 + 9 * i] = bytes((i, i * 4, 4, 2, i * 4, 0, 0, 0, 0))
    special = 482 + 9 * len(attrs)
    struct.pack_into("<Q", meta, special, len(attrs))
    for i, (divisor, number_class, selectors) in enumerate(attrs):
        struct.pack_into("<IBBBBB", meta, special + 8 + 12 * i,
                         divisor, number_class, *selectors)
        # Legacy v33 trailing bytes are alignment padding, not a fetchable flag.
        meta[special + 17 + 12 * i:special + 20 + 12 * i] = b"\xfe\xab\xcd"
    return meta, shader, layout(meta, shader)


def dword(data_format, number_format, selectors=(4, 5, 6, 7)):
    return ((data_format << 15) | (number_format << 12) |
            sum(component << (3 * i) for i, component in enumerate(selectors)))


class VertexFetchExtraction(unittest.TestCase):
    def setUp(self):
        self.attrs = [(0, 0, (4, 5, 6, 1)), (0x10203040, 2, (7, 6, 5, 4))]
        self.meta, self.shader, self.recipe = fixture(self.attrs)

    def test_exact_table_is_compact_and_omits_padding(self):
        expected = b"G3V1\x02" + b"".join(
            struct.pack("<IBBBBB", divisor, number_class, *selectors)
            for divisor, number_class, selectors in self.attrs
        )
        self.assertEqual(vertex_fetch(self.meta, self.shader, self.recipe), expected)
        self.assertEqual(len(expected), 5 + 9 * len(self.attrs))

    def test_class_equal_variants_still_keep_different_selectors(self):
        meta2, shader2, recipe2 = fixture([(0, 0, (0, 0, 0, 0)), self.attrs[1]])
        self.assertEqual(self.shader, shader2)
        self.assertEqual(self.recipe, recipe2)  # G3L2 alone cannot distinguish them.
        self.assertNotEqual(vertex_fetch(self.meta, self.shader, self.recipe),
                            vertex_fetch(meta2, shader2, recipe2))

    def test_rejects_bad_or_mismatched_source_and_layout(self):
        corruptions = []
        for offset, value in ((0, 0), (4, 0), (332, ord("1")), (460, 41),
                              (474, 3), (482 + 9 * 2, 3),
                              (482 + 9 * 2 + 8 + 4, 3),
                              (482 + 9 * 2 + 8 + 5, 8),
                              (482 + 9 * 2 + 8 + 12 + 4, 1),
                              (7200 + 32, 17)):
            bad = bytearray(self.meta)
            bad[offset] = value
            corruptions.append(bad)
        corruptions.extend((self.meta[:481], self.meta[:7201], bytearray(len(self.meta))))
        for index, bad in enumerate(corruptions):
            with self.subTest(index=index):
                self.assertIsNone(vertex_fetch(bad, self.shader, self.recipe))
        for bad_recipe in (b"", b"G3P2" + self.recipe[4:], self.recipe[:-1],
                           self.recipe[:16] + bytes([255]) + self.recipe[17:]):
            with self.subTest(recipe=bad_recipe[:16]):
                self.assertIsNone(vertex_fetch(self.meta, self.shader, bad_recipe))
        self.assertIsNone(vertex_fetch(self.meta, self.shader + 1, self.recipe))
        self.assertIsNone(vertex_fetch(self.meta, True, self.recipe))
        self.assertIsNone(vertex_fetch(None, self.shader, self.recipe))
        self.assertIsNone(vertex_fetch(self.meta, self.shader, None))

    def test_zero_or_too_many_attributes_return_none(self):
        meta, shader, recipe = fixture([])
        self.assertIsNone(vertex_fetch(meta, shader, recipe))
        meta, shader, recipe = fixture([(0, 0, (4, 5, 6, 7))] * 12)
        bad_recipe = bytearray(recipe)
        bad_recipe[15] = 13
        self.assertIsNone(vertex_fetch(meta, shader, bad_recipe))

    def test_twelve_attributes_are_supported(self):
        attrs = [(i, i % 3, (4, 5, 6, 7)) for i in range(12)]
        meta, shader, recipe = fixture(attrs)
        value = vertex_fetch(meta, shader, recipe)
        self.assertEqual(value[:5], b"G3V1\x0c")
        self.assertEqual(len(value), 113)


class GcnVertexMapping(unittest.TestCase):
    def test_number_class_uses_remapped_number_format(self):
        self.assertEqual([descriptor_specialization(dword(10, nf))[0] for nf in range(8)],
                         [0, 0, 2, 1, 2, 1, 1, 0])
        for fmt in (4, 11, 13, 14):
            with self.subTest(fmt=fmt):
                self.assertEqual(descriptor_specialization(dword(fmt, 0))[0], 2)
        self.assertEqual(descriptor_specialization(dword(1, 7))[0], 2)
        self.assertEqual(descriptor_specialization(dword(2, 7))[0], 0)

    def test_component_remapping(self):
        self.assertEqual(descriptor_specialization(dword(7, 7))[1], (6, 5, 4, 7))
        self.assertEqual(descriptor_specialization(dword(8, 7))[1], (7, 6, 5, 4))
        for fmt in (1, 2, 4):
            with self.subTest(fmt=fmt):
                self.assertEqual(descriptor_specialization(dword(fmt, 7))[1], (4, 5, 6, 4))
        self.assertEqual(descriptor_specialization(dword(10, 7))[1], (4, 5, 6, 7))

    def test_invalid_descriptor(self):
        for value in (-1, 1 << 32, True, None):
            with self.subTest(value=value):
                self.assertIsNone(descriptor_specialization(value))

    def test_reserved_selector_values_are_preserved_for_equality(self):
        self.assertEqual(descriptor_specialization(dword(10, 7, (2, 3, 0, 1)))[1],
                         (2, 3, 0, 1))
        meta, shader, recipe = fixture([(0, 0, (2, 3, 0, 1))])
        self.assertEqual(vertex_fetch(meta, shader, recipe)[10:14], bytes((2, 3, 0, 1)))


class LocalCache(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("GOW3_VERTEX_TEST_CACHE"),
                         "set GOW3_VERTEX_TEST_CACHE to a local shader-cache directory")
    def test_each_local_vertex_recipe_extracts(self):
        from shaders import entry_point

        paths = os.environ["GOW3_VERTEX_TEST_CACHE"].split(os.pathsep)
        selected = {}
        for folder in paths:
            for path in Path(folder).glob("0x????????????????_[0-9]*.spv"):
                selected.setdefault(path.name, path)
        seen = 0
        for path in selected.values():
            if entry_point(path.read_bytes())[0] != "vert":
                continue
            shader = int(path.name[2:18], 16)
            perm = int(path.stem[19:])
            key = shader ^ ((perm + 0x9E3779B9 + (shader << 12) + (shader >> 4)) &
                            0xFFFFFFFFFFFFFFFF)
            meta_path = path.with_name(f"0x{key:016x}.meta")
            if not meta_path.is_file():
                continue
            meta = meta_path.read_bytes()
            recipe = layout(meta, shader)
            if not recipe or recipe[15] == 0:
                continue
            with self.subTest(shader=path.name):
                table = vertex_fetch(meta, shader, recipe)
                self.assertIsNotNone(table)
                self.assertEqual(table[4], recipe[15])
                seen += 1
        self.assertGreater(seen, 0, "no local vertex samples with a matching .meta found")


if __name__ == "__main__":
    unittest.main()
