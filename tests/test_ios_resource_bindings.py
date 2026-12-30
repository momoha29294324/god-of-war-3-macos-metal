# SPDX-License-Identifier: GPL-2.0-or-later
"""Two texture2d inputs with independent sampler order, no game data."""
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"packaging/ios"))
import resource_bindings as rb
from supplement import metadata_path


class Span:
    def __init__(self, data):
        self.data = data
        self.size = len(data)

    def chunks(self):
        yield self.data


class BindingTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        shader, variant, marker = 0x123456789abcde01, 1, 7200
        name = self.name = f"g3_{shader:016x}_{variant}"
        path = self.cache/f"0x{shader:016x}_{variant}.spv"
        path.write_bytes(b"fixture")
        self.row = dict(function=name, source=path.name, stage="frag",
                        sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        self.meta = metadata_path(path, shader, variant)
        # Map a sparse table through SGPR 6. The first image is external,
        # the first sampler is inline. Their order cannot be inferred by type.
        walker = bytearray(b"SRTB"+struct.pack("<II", 1, 6))
        for i in range(12):
            walker += struct.pack("<III", 4, i+40, i+16)
        walker += struct.pack("<II", 3, 0)
        meta = bytearray(marker+40+28*4+32)
        struct.pack_into("<IIQQ", meta, 0, 0x41520011, 33, int(self.meta.stem, 16), variant)
        meta[332:336] = b"0000"
        struct.pack_into("<Q", meta, marker, shader)
        struct.pack_into("<Q", meta, marker+32, 28)
        struct.pack_into("<Q", meta, len(meta)-16, len(walker))
        for count_at, first, stride, width, offsets in ((632, 4696, 64, 8, (16, 4)), (48, 608, 36, 4, (12, 24))):
            struct.pack_into("<Q", meta, marker-count_at, 2)
            for i, offset in enumerate(offsets):
                struct.pack_into(f"<{width}HB", meta, marker-first+i*stride,
                                 *range(offset, offset+width), (1<<width)-1)
        self.meta.write_bytes(meta+walker)
        data = (struct.pack("<4sIIIQIIQQ", b"GSR2", 2, 288, 352, shader, 0, 0, variant, 28)
                + bytes(28*4) + struct.pack("<QQ", len(walker), rb.fingerprint(walker)) + meta[24:marker-6496])
        self.recipe = bytes(data) + hashlib.sha256(data).digest()
        self.record = rb.capture(path, self.row)

    def inputs(self):
        raw = json.dumps(dict(programs=[self.row])).encode()
        self.entries = {"graphics/guest.json": Span(raw),
                        "graphics/ShaderCatalog/"+self.name[3:]+".recipe": Span(self.recipe)}
        self.pins = dict(meta=hashlib.sha256(raw).digest(), library=b"library", native=b"native")

    def test_exact_order_and_signed_ownership(self):
        self.row["bindings"] = self.record
        self.inputs()
        table = rb.from_entries(self.entries, self.pins, {"layouts": {}})
        plan = table["layouts"][self.name]
        self.assertEqual(list(struct.iter_unpack("<BBH", plan[16:])),
                         [(1, 6, 40), (1, 255, 4), (2, 255, 12), (2, 6, 48)])
        self.pins["resource_bindings"] = table

        def validate():
            rb.validate(self.pins, {self.name: self.row}, {self.name: self.recipe}, {})

        validate()
        table["layouts"][self.name] = plan[:16]+plan[20:24]+plan[16:20]+plan[24:]
        with self.assertRaisesRegex(ValueError, "compiler order"):
            validate()
        table["layouts"][self.name] = plan
        self.pins["native"] = b"other"
        with self.assertRaisesRegex(ValueError, "stale"):
            validate()

    def test_missing_and_shadowed(self):
        self.inputs()
        table = rb.from_entries(self.entries, self.pins, {"layouts": {}}, self.cache)
        self.assertIn(self.name, table["layouts"])
        self.meta.unlink()
        table = rb.from_entries(self.entries, self.pins, {"layouts": {}}, self.cache)
        self.assertEqual(table["live"], [self.name])
        self.assertFalse(table["layouts"])
        table = rb.from_entries(self.entries, self.pins, {"layouts": {self.name: b"owned"}}, self.cache)
        self.assertFalse(table["layouts"] or table["live"])

    def test_ambiguous_and_unterminated_table(self):
        data = bytearray(self.meta.read_bytes())
        start = data.index(b"SRTB")
        path = self.cache / self.row["source"]
        struct.pack_into("<I", data, start+32, 16)  # second load overwrites the first
        self.meta.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            rb.capture(path, self.row)
        struct.pack_into("<I", data, start+32, 17)
        struct.pack_into("<Q", data, start-16, len(data)-start-4)
        self.meta.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "Unterminated"):
            rb.capture(path, self.row)

    def test_stale_variant_specialization_and_walker(self):
        for at in (32, 48+28*4+8, 48+28*4+16):
            data = bytearray(self.recipe[:-32])
            data[at] ^= 1
            with self.subTest(at=at), self.assertRaisesRegex(ValueError, "mismatch"):
                rb.resolve(self.row, bytes(data)+hashlib.sha256(data).digest(), self.record)
        self.row["sha256"] = "0"*64
        self.inputs()
        with self.assertRaisesRegex(ValueError, "differs"):
            rb.from_entries(self.entries, self.pins, {"layouts": {}}, self.cache)
