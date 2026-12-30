"""Static shader-layout summaries use synthetic fixtures and no game assets."""

import hashlib
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from shader_layout import describe


PROGRAM = 0x0123456789ABCDEF
NAME = "g3_0123456789abcdef_0"


def attributes(count):
    return b"".join(bytes((i, 0, 4, 2, 4 * i, 0, 0, 0, 0)) for i in range(count))


def compact(rows=(), count=0, magic=b"G3L2", words=16, program=PROGRAM):
    head = struct.pack("<4sQBBBB", magic, program, words, len(rows), 0, count)
    return head + b"".join(struct.pack("<BBH", *row) for row in rows) + attributes(count) + bytes(count)


def fetch(count, divisor=0):
    return b"G3V1" + bytes([count]) + b"".join(
        struct.pack("<IBBBBB", divisor, 0, 4, 5, 6, 7) for _ in range(count))


def gsr2(stage="fragment", count=0, words=16):
    hw, sw = {"fragment": (0, 0), "vertex": (1, 3), "compute": (6, 5)}[stage]
    raw = bytearray(struct.pack("<4sIIIQIIQQ", b"GSR2", 2, 288, 352, PROGRAM,
                                hw, sw, 0, words))
    raw.extend(bytes(words * 4 + 16 + 12 + 288))
    raw.extend(struct.pack("<Q", 128) + bytes(128))
    if count:
        raw.extend(struct.pack("<QIbbQ", 40, 16, -1, -1, count))
        raw.extend(attributes(count))
        raw.extend(struct.pack("<Q", count))
        raw.extend(bytes(12 * count))
    else:
        raw.extend(struct.pack("<Q", 0))
    return bytes(raw)


class ShaderLayout(unittest.TestCase):
    def test_compact_resources_and_vertex_fetch(self):
        recipe = compact([(0, 255, 12), (1, 255, 8), (2, 2, 24)], count=2)
        table = fetch(2)
        result = describe(NAME, "vertex", recipe, table)
        self.assertEqual(result, {
            "name": NAME, "stage": "vertex", "format": "G3L2", "base": 0,
            "sha256": hashlib.sha256(recipe).hexdigest(),
            "buffers": 1, "images": 1, "samplers": 1, "attributes": 2,
            "template_types": None, "image_sources": [[255, 8]],
            "fetch_sha256": hashlib.sha256(table).hexdigest(),
        })
        self.assertIsNone(describe(NAME, "vertex", recipe)["fetch_sha256"])

    def test_fragment_and_compute_compact_layouts(self):
        frag = compact([(1, 0, 44), (1, 0, 52), (2, 255, 0)], magic=b"G3P2")
        summary = describe(NAME, "fragment", frag)
        self.assertEqual((summary["buffers"], summary["images"], summary["samplers"],
                          summary["attributes"]), (0, 2, 1, 0))
        compute = describe(NAME, "compute", compact([(0, 0, 0)]))
        self.assertEqual((compute["buffers"], compute["attributes"]), (1, 0))
        with self.assertRaises(ValueError):
            describe(NAME, "vertex", frag)

    def test_gsr2_reports_only_template_resources(self):
        raw = bytearray(gsr2("vertex", count=2, words=24))
        struct.pack_into("<4I", raw, 48, 0, 0, 0, 0x90000000)  # image, 8 words
        struct.pack_into("<4I", raw, 48 + 8 * 4, 0, 0, 0, 0xA0000000)  # second image
        struct.pack_into("<4I", raw, 48 + 16 * 4, 1, 0, 0, 1)  # buffer
        struct.pack_into("<4I", raw, 48 + 20 * 4, 2, 0, 0, 1)  # sampler
        raw = bytes(raw)
        table = fetch(2)
        summary = describe(NAME, "vertex", raw, table)
        self.assertEqual((summary["buffers"], summary["images"], summary["samplers"]),
                         (1, 2, 1))
        self.assertEqual(summary["template_types"], {0: 9, 1: 10})
        self.assertEqual(summary["attributes"], 2)
        self.assertEqual(summary["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(describe(NAME, "fragment", gsr2())["attributes"], 0)
        self.assertEqual(describe(NAME, "fragment", gsr2())["template_types"], {})
        self.assertEqual(describe(NAME, "compute", gsr2("compute"))["stage"], "compute")
        with self.assertRaises(ValueError):
            describe(NAME, "fragment", raw)

    def test_all_truncated_required_bytes_are_rejected(self):
        for raw, stage in ((compact([(1, 2, 0)], count=2), "vertex"),
                           (gsr2("vertex", count=2), "vertex")):
            for end in range(len(raw)):
                with self.subTest(format=raw[:4], end=end), self.assertRaises(ValueError):
                    describe(NAME, stage, raw[:end])

    def test_invalid_names_stages_and_types(self):
        raw = compact()
        for name in ("", "g3_123456789abcdef_0", "g3_0123456789ABCDEF_0",
                     "g3_0123456789abcdef_00", "g3_0123456789abcdef_32",
                     "g3_0123456789abcdef_0_extra", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                describe(name, "vertex", raw)
        for stage in (None, "vert", "Fragment", "geometry"):
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                describe(NAME, stage, raw)
        for recipe, table in ((None, None), (bytearray(raw), None), (raw, "not bytes")):
            with self.subTest(recipe=type(recipe), table=type(table)), self.assertRaises(ValueError):
                describe(NAME, "vertex", recipe, table)
        with self.assertRaises(ValueError):
            describe(NAME, "vertex", compact(program=PROGRAM + 1))

    def test_invalid_compact_resources_and_attributes(self):
        bad = [compact([(3, 2, 0)]), compact([(0, 15, 0)]),
               compact([(0, 255, 13)]), compact([(1, 255, 9)]),
               compact([(0, 2, 0)] * 13), compact(words=15), compact(count=13)]
        bad.append(compact([(1, 2, 0)] * 13 + [(0, 2, 0)] * 12 + [(2, 2, 0)] * 12))
        bad.append(compact() + b"\0")
        for offset, value in ((0, 7), (3, 15), (5, 1)):
            row = bytearray(compact(count=1))
            row[16 + offset] = value
            bad.append(bytes(row))
        for raw in bad:
            with self.subTest(raw=raw[:20]), self.assertRaises(ValueError):
                describe(NAME, "vertex", raw)

    def test_invalid_gsr2_static_fields_and_descriptor_bounds(self):
        raw = gsr2("vertex", count=1)
        cases = []
        for offset, value in ((4, 3), (8, 0), (12, 0), (16, 0), (28, 0), (40, 15)):
            bad = bytearray(raw)
            bad[offset] = value
            cases.append(bytes(bad))
        bad = bytearray(raw)
        struct.pack_into("<I", bad, 48 + 15 * 4, 0x80000000)
        cases.append(bytes(bad))  # image starts in the last four words
        bad = bytearray(raw)
        attr = 48 + 16 * 4 + 16 + 12 + 288 + 8 + 128 + 22
        bad[attr + 3] = 15
        cases.append(bytes(bad))
        bad = bytearray(raw)
        struct.pack_into("<Q", bad, attr + 9, 2)
        cases.append(bytes(bad))
        for item in cases:
            with self.subTest(item=item[:48]), self.assertRaises(ValueError):
                describe(NAME, "vertex", item)
        excessive = bytearray(gsr2(words=104))
        for i in range(13):
            struct.pack_into("<4I", excessive, 48 + i * 8 * 4, 0, 0, 0, 0x90000000)
        with self.assertRaises(ValueError):
            describe(NAME, "fragment", bytes(excessive))

    def test_fetch_checks_shape_values_and_pairing(self):
        raw = compact(count=1)
        table = fetch(1)
        bad = [b"G3V2" + table[4:], table[:-1], table + b"x", fetch(2)]
        for offset, value in ((9, 3), (10, 8)):
            changed = bytearray(table)
            changed[offset] = value
            bad.append(bytes(changed))
        for item in bad:
            with self.subTest(fetch=item), self.assertRaises(ValueError):
                describe(NAME, "vertex", raw, item)
        with self.assertRaises(ValueError):
            describe(NAME, "fragment", compact(), fetch(0))
        # A nonzero divisor is structurally valid, although runtime currently
        # cannot match it. This validator must not claim a live match.
        self.assertEqual(describe(NAME, "vertex", raw, fetch(1, divisor=1))["attributes"], 1)
        reserved = b"G3V1\x01" + struct.pack("<IBBBBB", 0, 0, 2, 3, 0, 1)
        self.assertEqual(describe(NAME, "vertex", raw, reserved)["attributes"], 1)


if __name__ == "__main__":
    unittest.main()
