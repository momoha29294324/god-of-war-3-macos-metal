"""Synthetic tests for the mobile data boundary. No game or Xcode required."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
from build import HEADER, archive, info, pin
from images import game_files, pack_image
from shaders import entry_point


class MobileResources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def put(self, relative, data=b"fixture"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_game_selection(self):
        keep = {"EXEC/WAD/PS4_LE/SHELL.WAD", "ENGLISH/a", "JAPANESE/b",
                "sce_sys/param.sfo", "sce_sys/icon0.png", "sce_sys/pic0.png", "sce_sys/pic1.png"}
        for name in keep | {"eboot.bin", "sce_module/a.prx", "sce_sys/license.dat",
                            "EXEC/.DS_Store", "ENGLISH/.staging/debug.txt"}:
            self.put(name)
        self.assertEqual(dict(game_files(self.root)), {"romfs/" + n: self.root / n for n in keep})
        (self.root / "EXEC/alias").symlink_to(self.root / "eboot.bin")
        with self.assertRaises(ValueError):
            list(game_files(self.root))

    def test_directory_links(self):
        self.put("unrelated/file")
        (self.root / "EXEC").symlink_to(self.root / "unrelated", target_is_directory=True)
        with self.assertRaises(ValueError):
            list(game_files(self.root))

    def test_index_pin_and_bounds(self):
        index = bytes(24)
        image = self.put("v.img", HEADER.pack(b"DMROMFS1", 32, 24, 1) + index)
        pins = pin(image)
        self.assertEqual(pins, {"bytes": 56, "index": hashlib.sha256(index).digest()})
        self.assertEqual(plistlib.loads(plistlib.dumps(pins, fmt=plistlib.FMT_BINARY)), pins)
        image.write_bytes(image.read_bytes()[:-1] + b"x")
        self.assertNotEqual(pin(image), pins)
        for wrong in (b"", HEADER.pack(b"bad", 32, 24, 1) + index,
                      HEADER.pack(b"DMROMFS1", 32, 24, 2) + index,
                      HEADER.pack(b"DMROMFS1", 32, 24, 1) + index[:-1],
                      HEADER.pack(b"DMROMFS1", 8, 24, 1)):
            image.write_bytes(wrong)
            with self.assertRaises(ValueError):
                pin(image)

    def test_identify_metal_stage(self):
        header = struct.pack("<5I", 0x07230203, 0x10000, 0, 3, 0)
        for model, stage in ((0, "vert"), (4, "frag"), (5, "comp")):
            source = header + struct.pack("<HHII8s", 15, 5, model, 1, b"main")
            self.assertEqual(entry_point(source), (stage, "main"))
        for bad in (b"bad", header, header + bytes(4), source[:-4],
                    header + struct.pack("<HHII4s", 15, 4, 0, 1, b"abcd"),
                    header + struct.pack("<HHII4s", 15, 4, 9, 1, b"x")):
            with self.assertRaises(ValueError):
                entry_point(bad)

    def test_ipa_layout(self):
        release = self.root / "iOS"
        release.mkdir()
        self.put("GOW3.app/Info.plist", plistlib.dumps(info()))
        self.put("GOW3.app/GOW3").chmod(0o755)
        self.put("romfs.img")
        archive(self.root / "GOW3.app", release)
        with zipfile.ZipFile(release / "GOW3-CUSA01740.ipa") as z:
            self.assertEqual(set(z.namelist()), {"Payload/GOW3.app/Info.plist", "Payload/GOW3.app/GOW3"})
            meta = plistlib.loads(z.read("Payload/GOW3.app/Info.plist"))
            self.assertEqual(meta["CFBundleSupportedPlatforms"], ["iPhoneOS"])
            self.assertEqual(meta["MinimumOSVersion"], "26.0")
            self.assertTrue(meta["UIFileSharingEnabled"])
            self.assertTrue(meta["LSSupportsOpeningDocumentsInPlace"])

    @unittest.skipUnless(os.environ.get("GOW3_TOUCHNX"), "requires a local TouchNX checkout")
    def test_touch_volume_round_trip_and_reuse(self):
        tn = Path(os.environ["GOW3_TOUCHNX"])
        image = self.root / "out/romfs.img"
        work = self.root / "work"
        files = [("romfs/EXEC/TEST", self.put("source", b"payload"))]
        pack_image(tn, image, work, files)
        from tools.resource_files import dm_entries
        self.assertEqual(b"".join(dm_entries(image)["romfs/EXEC/TEST"].chunks()), b"payload")
        before = image.stat().st_ino
        pack_image(tn, image, work, files)
        self.assertEqual(image.stat().st_ino, before)
        self.assertEqual(json.loads((work / "romfs.img.inputs.json").read_text())["image"][1], before)
        self.assertEqual(list(image.parent.iterdir()), [image])
        with self.assertRaises(ValueError):
            pack_image(tn, image, work, files * 2)
