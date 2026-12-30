"""Offline shader stage, specialization and resource-map checks without game assets."""
import hashlib
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from compile_missing import source
from supplement import programs, sidecar


class OfflineImport(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.path = self.root / "0x0000000000000001_0.spv"
        self.path.write_bytes(b"fixture")

    def put(self, desc, magic=b"G3P2"):
        row = struct.pack("<4sQBBBB", magic, 1, 16, len(desc), 0, 0)
        row += b"".join(struct.pack("<BBH", *d) for d in desc)
        self.path.with_suffix(".g3l").write_bytes(hashlib.sha256(b"fixture").digest()+row)
        return row

    def test_descriptor_table(self):
        row = self.put([(0, 2, 24), (1, 255, 4), (1, 2, 0), (2, 255, 12)])
        self.assertEqual(sidecar(self.path, 1, "frag"), row)
        for desc in [[(1, 255, 9)], [(2, 15, 1)], [(3, 0, 0)], [(0, 2, 0)] * 13]:
            self.put(desc)
            with self.assertRaises(ValueError):
                sidecar(self.path, 1, "frag")

    def test_program_pairing(self):
        self.put([], b"G3L2")
        self.assertEqual(sidecar(self.path, 1, "vert")[:4], b"G3L2")
        with self.assertRaises(ValueError):
            sidecar(self.path, 2, "vert")
        with self.assertRaises(ValueError):
            sidecar(self.path, 1, "frag")
        self.path.write_bytes(b"another")
        with self.assertRaises(ValueError):
            sidecar(self.path, 1, "vert")

    def test_orbshdr_link_with_usage_gap(self):
        code = struct.pack("<II", 0xbeeb03ff, 1)
        footer = struct.pack("<8sI4xQ", b"OrbShdr\x07", 8 << 8, 1)
        wad = self.root / "sample.wad"
        wad.write_bytes(b"prefix" + code + bytes(8) + footer)
        entry = (6, 8, 0, hashlib.sha256(code).hexdigest(), wad.name)
        self.assertEqual(source({1: entry}, self.root, 1, 0), code)
        with self.assertRaises(ValueError):
            source({1: entry}, self.root, 1, 1)
        with self.assertRaises(ValueError):
            source({2: entry}, self.root, 2, 0)

    def test_captures_with_swapped_vertex_permutations_keep_both_identities(self):
        first, second = self.root / "first", self.root / "second"
        first.mkdir()
        second.mkdir()
        shader = 0x1234567890abcdef

        def capture(folder, part, variant):
            path = folder / f"0x{shader:016x}_{part}.spv"
            # A minimal entry-point record is sufficient for input identity;
            # these fixtures are never passed to the Metal compiler.
            spv = (struct.pack("<5I", 0x07230203, 0x10000, variant, 2, 0)
                   + struct.pack("<3I", (5 << 16) | 15, 0, 1) + b"main\0\0\0\0")
            row = (struct.pack("<4sQBBBB", b"G3L2", shader, 16, 0, 0, 1)
                   + bytes((0, 0, 0, 2, variant, 0, 0, 0, 0, 0)))
            fetch = b"G3V1\1" + struct.pack("<IBBBBB", 0, 0, 4, 5, 6, 7)
            path.write_bytes(spv)
            path.with_suffix(".g3l").write_bytes(hashlib.sha256(spv).digest() + row)
            path.with_suffix(".g3v").write_bytes(hashlib.sha256(spv).digest()
                                                       + hashlib.sha256(row).digest() + fetch)
            return path

        a0, a1 = capture(first, 0, 1), capture(first, 1, 2)
        b0, b1 = capture(second, 0, 2), capture(second, 1, 1)
        records = []
        self.assertEqual(programs(f"{first}:{second}", records), [a0, a1])
        self.assertEqual({p["name"]: p["equivalent_selected"] for p in records},
                         {b0.name: a1.name, b1.name: a0.name})
        for pair in records:
            self.assertEqual(set(pair["shadowed"]), {"sha256", "layout", "fetch"})

        # Exact code alone is insufficient: stale fetch or layout metadata
        # must remain an unresolved conflict rather than a reindexed capture.
        b0.with_suffix(".g3v").write_bytes(b"stale")
        records.clear()
        programs(f"{first}:{second}", records)
        broken = next(p for p in records if p["name"] == b0.name)
        self.assertTrue(broken["shadowed"]["unsupported"])
        self.assertNotIn("equivalent_selected", broken)

        capture(second, 0, 2)
        b0.with_suffix(".g3v").unlink()
        records.clear()
        programs(f"{first}:{second}", records)
        missing = next(p for p in records if p["name"] == b0.name)
        self.assertNotIn("equivalent_selected", missing)
