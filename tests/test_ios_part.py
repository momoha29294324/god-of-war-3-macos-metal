"""Exercise the isolated opening build without any proprietary data."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import compact
import part
from build import info


class Opening(unittest.TestCase):
    def test_opening_prefers_extended_chinese_even_with_short_sample(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("rom-part.img", "rom-opening-extended.img", "rom-opening-extended-zh.img"):
                image = root / name
                image.touch()
                self.assertEqual(part.opening_volume(root), image)

    def test_never_overwrite_an_existing_install(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "GOW3/GOW3/eboot.bin"
            source.parent.mkdir(parents=True)
            source.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                part.workspace(root)
            self.assertEqual(source.read_bytes(), b"keep")
            self.assertFalse((root / ".gow3-part").exists())

    def test_test_app_has_its_own_container(self):
        self.assertNotEqual(info(True)["CFBundleIdentifier"], info()["CFBundleIdentifier"])
        self.assertEqual(info(True)["MinimumOSVersion"], "26.0")

    @unittest.skipUnless(sys.platform == "darwin" and os.environ.get("GOW3_TOUCHNX"),
                         "requires Apple Compression and TouchNX")
    def test_build_and_play_subsets(self):
        tn = Path(os.environ["GOW3_TOUCHNX"]).resolve()
        sys.path.insert(0, str(tn))
        from tools import dmromfs
        from tools.resource_files import dm_entries
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            files = {"romfs/" + name: name.encode() for name in part.REQUIRED}
            scene = "EXEC/WAD/PS4_LE/POS050.WAD"
            files["romfs/" + scene] = (b"section" * 100000) + b"end"
            plain = root / "unpacked.img"
            packed = root / "rom-part.img"
            Path(dmromfs.write(compact.rows(files), str(plain), lambda k, f: f.write(files[k]))).replace(plain)
            compact.pack(plain, packed, root / "work", tn)
            for image in (plain, packed):
                target = root / image.stem
                part.extract(image, target / "compile", False)
                self.assertFalse((target / "compile" / scene).exists())
                part.extract(image, target / "desktop", True)
                for k, data in files.items():
                    self.assertEqual((target / "desktop" / k[6:]).read_bytes(), data)
            span = dm_entries(packed)["romfs/" + scene]
            with packed.open("r+b") as stream:
                stream.seek(span.offset)
                stream.write(bytes(8))
            with self.assertRaises(ValueError):
                part.extract(packed, root / "bad", True)
