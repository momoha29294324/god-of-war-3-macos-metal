# SPDX-License-Identifier: GPL-2.0-or-later
"""Static fetch sidecars are tied to their shader and layout without game assets."""
import hashlib
from pathlib import Path
import plistlib
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import supplement


class StaticFetch(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "0x0000000000000001_0.spv"
        self.path.write_bytes(b"synthetic shader")
        self.layout = struct.pack("<4sQBBBB", b"G3L2", 1, 16, 0, 0, 1) + bytes(10)
        self.table = b"G3V1\1" + struct.pack("<IBBBBB", 0, 0, 4, 5, 6, 7)
        self.path.with_suffix(".g3l").write_bytes(self.digest(self.path.read_bytes()) + self.layout)
        self.put_fetch()

    @staticmethod
    def digest(data):
        return hashlib.sha256(data).digest()

    def put_fetch(self, shader=None, layout=None, table=None):
        self.path.with_suffix(".g3v").write_bytes(
            self.digest(self.path.read_bytes() if shader is None else shader)
            + self.digest(self.layout if layout is None else layout)
            + (self.table if table is None else table))

    def test_valid_fetch_and_identity(self):
        self.assertEqual(supplement.fetch_sidecar(self.path, self.layout, "vert"), self.table)
        with patch.object(supplement, "entry_point", return_value=("vert", "main")):
            self.assertEqual(supplement.cache_identity(self.path), {
                "sha256": self.digest(self.path.read_bytes()).hex(),
                "layout": self.digest(self.layout).hex(),
                "fetch": self.digest(self.table).hex(),
            })

    def test_bad_fetches_rejected_and_identity_marked_unsupported(self):
        for kwargs in ({"shader": b"old"}, {"layout": b"wrong"}, {"table": b"G3V1\1"}):
            with self.subTest(kwargs=kwargs):
                self.put_fetch(**kwargs)
                with self.assertRaises(ValueError):
                    supplement.fetch_sidecar(self.path, self.layout, "vert")
                with patch.object(supplement, "entry_point", return_value=("vert", "main")):
                    self.assertTrue(supplement.cache_identity(self.path)["unsupported"])
        self.put_fetch()
        with self.assertRaises(ValueError):
            supplement.fetch_sidecar(self.path, self.layout, "frag")

    def test_fetch_class_must_match_the_layout(self):
        self.put_fetch(table=self.table[:9]+bytes([1])+self.table[10:])
        with self.assertRaisesRegex(ValueError, "fetch class"):
            supplement.fetch_sidecar(self.path, self.layout, "vert")

    def test_absent_fetch(self):
        self.path.with_suffix(".g3v").unlink()
        self.assertIsNone(supplement.fetch_sidecar(self.path, self.layout, "vert"))

    def compile(self, stage="vert"):
        class Pool:
            def __init__(self, **kwargs): pass
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def map(self, fn, paths):
                return [(p.stem, "key", p) for p in paths]
        def run(args, **kwargs):
            Path(args[-1]).write_bytes(b"library")
        with patch.object(supplement.shutil, "which", return_value="cross"), \
             patch.object(supplement, "shader_toolchain", return_value=("metal", "link", [], {})), \
             patch.object(supplement, "entry_point", return_value=(stage, "main")), \
             patch.object(supplement, "ThreadPoolExecutor", Pool), \
             patch.object(supplement, "linked_key", return_value="key"), \
             patch.object(supplement, "receipt_matches", return_value=False), \
             patch.object(supplement, "publish_receipt"), \
             patch.object(supplement.subprocess, "run", side_effect=run):
            return supplement.compile_extra(self.root / "work", "iphoneos", 1, str(self.root))

    def test_compile_embeds_valid_fetch(self):
        output = self.compile()
        data = plistlib.loads(output.read_bytes())
        name = "g3_0000000000000001_0"
        self.assertEqual(data["layouts"][name], self.layout)
        self.assertEqual(data["fetches"][name], self.table)
        self.assertEqual(data["compiled"]["programs"][name]["fetch"], self.digest(self.table).hex())

    def test_compile_rejects_orphan_fragment_and_invalid_fetch(self):
        self.path.with_suffix(".g3l").unlink()
        with self.assertRaisesRegex(ValueError, "Orphan"):
            self.compile()
        fragment = struct.pack("<4sQBBBB", b"G3P2", 1, 16, 0, 0, 0)
        self.path.with_suffix(".g3l").write_bytes(self.digest(self.path.read_bytes()) + fragment)
        self.put_fetch(layout=fragment)
        with self.assertRaisesRegex(ValueError, "Stale vertex fetch"):
            self.compile("frag")
        self.path.with_suffix(".g3l").write_bytes(self.digest(self.path.read_bytes()) + self.layout)
        self.put_fetch(table=b"bad")
        with self.assertRaisesRegex(ValueError, "G3V1"):
            self.compile()


if __name__ == "__main__":
    unittest.main()
