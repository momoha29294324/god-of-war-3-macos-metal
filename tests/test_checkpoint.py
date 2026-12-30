# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic Play save fixtures. No game files or player data required."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import checkpoint as cp


def fixture(count=1, extra=0):
    data = bytearray(278528)
    data[:4] = bytes.fromhex("0400edc0")
    struct.pack_into("<H", data, 0x46, 16 + count * 272)
    struct.pack_into("<I", data, 0x4C, count)
    for i in range(count):
        start = 88 + 272 * i
        struct.pack_into("<56s56s", data, start, b"RCM_Test", b"WAD_Test")
        struct.pack_into("<4f", data, start + 176, 2 + i, 7, 12, 1)
    end = 88 + 272 * count
    struct.pack_into("<H", data, end, extra)
    struct.pack_into("<HH", data, end + extra, 0, 176)
    struct.pack_into("<4f", data, end + extra + 52, 1, 2, 3, 1)
    param = bytearray(1328)
    struct.pack_into("<128s128s1024s", param, 0, b"Title", b"Auto Save", b"Easy")
    return cp.Slot("AUTOSAVE", bytes(data), bytes(param), b"\x89PNG\r\n\x1a\n")


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.src = self.folder / "AUTOSAVE"
        self.out = self.folder / "out.zip"
        self.original = fixture()
        self.files = dict(zip(cp.MEMBERS, (self.original.data, self.original.param, self.original.icon)))
        for suffix, content in self.files.items():
            path = self.folder / ("AUTOSAVE" + suffix)
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(content)
        self.args = ["create", str(self.src), str(self.out), "--slot", "SD-261213020000", "--label", "战前"]

    def run_cli(self, *args):
        with redirect_stdout(io.StringIO()) as stdout:
            cp.main(args)
        return json.loads(stdout.getvalue())

    def test_preview_then_manual_slot_roundtrip(self):
        report = self.run_cli("inspect", str(self.src))
        self.assertEqual(report["xyz"], [1, 2, 3])
        self.assertEqual(report["area"], "WAD_Test")
        self.assertEqual(report["sha256"], hashlib.sha256(self.original.data).hexdigest())
        plan = self.run_cli(*self.args)
        self.assertFalse(plan["written"])
        self.assertFalse(self.out.exists())
        self.assertTrue(self.run_cli(*self.args, "--apply")["written"])
        result = cp.read_slot(self.out)
        self.assertEqual(result.name, "SD-261213020000")
        self.assertEqual(result.describe()["label"], "战前")
        self.assertEqual(result.data, self.original.data)
        self.assertEqual(result.icon, self.original.icon)
        self.assertEqual(result.param[:128] + result.param[256:],
                         self.original.param[:128] + self.original.param[256:])
        self.assertEqual(cp.read_slot(self.src), self.original)
        with zipfile.ZipFile(self.out) as z:
            self.assertEqual(set(z.namelist()), {result.name + suffix for suffix in self.files})
            self.assertIsNone(z.testzip())
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli(*self.args, "--apply")
        self.assertEqual(cp.read_slot(self.out), result)

    def test_only_xyz_changes(self):
        for count, extra, player in [(1, 0, 412), (1, 136, 548), (2, 0, 684), (2, 136, 820)]:
            with self.subTest(count=count, extra=extra):
                src = fixture(count, extra)
                edited = src.edit(src.name, None, (0, 4, -2), src.describe()["sha256"])
                expected = bytearray(src.data)
                for i in range(count):
                    struct.pack_into("<3f", expected, 264 + 272 * i, 1 + i, 9, 7)
                struct.pack_into("<3f", expected, player, 0, 4, -2)
                self.assertEqual(edited, replace(src, data=bytes(expected)))

    def test_invalid_edits(self):
        sha = self.original.describe()["sha256"]
        for name, label, at, expected in [
            ("../a", None, None, None), ("AUTOSAVE", "长" * 43, None, None),
            ("AUTOSAVE", None, (0, 1, 2), None), ("AUTOSAVE", None, (0, 1, 2), "wrong"),
            ("AUTOSAVE", None, (float("nan"), 0, 0), sha)
        ]:
            with self.assertRaises(ValueError):
                self.original.edit(name, label, at, expected)
        for offset in [0, 0x46, 0x4C, 0x58, 0x90, 360, 362, 427]:
            broken = bytearray(self.original.data)
            broken[offset] ^= 1
            with self.assertRaises(ValueError):
                replace(self.original, data=bytes(broken))

    def test_multiple_slots_and_duplicate_metadata(self):
        import warnings
        base = "folder/AUTOSAVE"
        with zipfile.ZipFile(self.out, "x") as archive:
            for slot in (base, "folder/SD-261213020000"):
                for suffix, content in self.files.items():
                    archive.writestr(slot + suffix, content)
        with self.assertRaisesRegex(ValueError, "select exactly one"):
            cp.read_slot(self.out)
        slots = self.run_cli("list", str(self.out))
        self.assertEqual([slot["path"] for slot in slots], [base, "folder/SD-261213020000"])
        self.assertEqual(cp.read_slot(self.out, base), self.original)
        with zipfile.ZipFile(self.out, "a") as archive, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            archive.writestr(base + ".sce_sys/param.bin", self.original.param)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            cp.read_slot(self.out, base)

    def test_list_backup_omits_profile(self):
        (self.folder / "USERDATA").mkdir()
        slots = self.run_cli("list", str(self.folder))
        self.assertEqual(len(slots), 1)
        self.assertEqual(slots[0]["path"], str(self.src))
        self.assertEqual(slots[0]["label"], "Auto Save")

    def test_missing_volume_and_low_space(self):
        missing = self.folder / "missing" / "out.zip"
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_cli(*self.args[:2], str(missing), *self.args[3:], "--apply")
        self.assertFalse(missing.parent.exists())
        with patch.object(cp.shutil, "disk_usage") as usage, redirect_stderr(io.StringIO()):
            usage.return_value.free = 0
            with self.assertRaises(SystemExit):
                self.run_cli(*self.args, "--apply")
        self.assertFalse(self.out.exists())

    def test_refuse_symlinks_and_missing_metadata(self):
        data = self.src / "SAVEDATA"
        actual = data.rename(self.folder / "raw")
        data.symlink_to(actual)
        with self.assertRaises(ValueError):
            cp.read_slot(self.src)
        data.unlink()
        actual.rename(data)
        (self.folder / "AUTOSAVE.sce_sys/icon0.png").unlink()
        with self.assertRaises(FileNotFoundError):
            cp.read_slot(self.src)

    def test_interrupted_and_competing_writers(self):
        before = set(self.folder.iterdir())
        with patch.object(cp.os, "link", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            cp.publish(self.original, self.out)
        self.assertEqual(set(self.folder.iterdir()), before)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(cp.publish, self.original, self.out) for _ in range(2)]
        self.assertCountEqual([type(f.exception()) for f in results], [type(None), FileExistsError])
        self.assertEqual(cp.read_slot(self.out), self.original)
        self.assertEqual(set(self.folder.iterdir()), before | {self.out})


if __name__ == "__main__":
    unittest.main()
