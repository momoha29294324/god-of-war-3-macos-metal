"""Small synthetic DMROMFS1 fixtures. Use GOW3_TOUCHNX on a Mac with Xcode tools."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import random
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "packaging/ios"
sys.path.insert(0, str(IOS))
import compact
import shader_image
import aux_layout
from build import IPA, pair, publish_companions, shader_pins


def fixture_pair(pins):
    # Volume-only fixture with dummy library bytes and no exported functions.
    banks = {"guest": {}}
    if pins.get("play"):
        banks["supplement"] = {}
    pins["aux_layouts"] = aux_layout.catalog(banks, pins)
    return pins


class Selection(unittest.TestCase):
    def test_only_bonus_paths_are_optional(self):
        for base, ext in (("CINEMATICS", "BSF"), ("CINEMATICS", "TXT"),
                          ("SOUNDS/STREAMS_PS4/CINEMATICS", "XVAG")):
            self.assertTrue(compact.optional(f"romfs/EXEC/{base}/BONUSVO.{ext}"))
        for path in ("romfs/EXEC/CINEMATICS/OPENINGINT.BSF", "romfs/EXEC/CINEMATICS/BONUS.WAD",
                     "romfs/EXEC/SOUNDS/STREAMS_PS4/CINEMATICS/HEPHFETCH.XVAG",
                     "romfs/JAPANESE/SOUNDS/STREAMS_PS4/CINEMATICS/BONUSVO.XVAG",
                     "romfs/ENGLISH/SOUNDS/STREAMS_PS4/BONUS.XVAG"):
            self.assertFalse(compact.optional(path))


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("GOW3_TOUCHNX"),
                     "requires Apple Compression, clang and a TouchNX checkout")
class CompactVolume(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = root = Path(cls.temp.name)
        cls.tn = Path(os.environ["GOW3_TOUCHNX"]).resolve()
        sys.path.insert(0, str(cls.tn))
        from tools import dmromfs
        from tools.resource_files import dm_entries

        def image(path, entries):
            path.parent.mkdir(parents=True, exist_ok=True)
            part = dmromfs.write(compact.rows(entries), str(path), lambda k, f: f.write(entries[k]))
            Path(part).replace(path)
            return path

        common = ["xcrun", "--sdk", "macosx", "clang", "-O2", "-I" + str(ROOT), "-I" + str(IOS),
                  "-I" + str(cls.tn / "core/resources"), IOS / "Blocks.c", "-lcompression", "-lz"]
        cls.reader = root / "reader"
        cls.volumes = root / "volumes"
        subprocess.run([*common, ROOT / "tests/ios_blocks.c", "-o", cls.reader], check=True)
        subprocess.run([*common, "-fobjc-arc", IOS / "Volumes.m", ROOT / "tests/ios_volumes.m",
                        "-framework", "Foundation", "-o", cls.volumes], check=True)
        cls.game, cls.profile = root / "game", root / "profile"
        (cls.profile / "aot").mkdir(parents=True)
        (cls.profile / "aot/functions.tsv").write_text("offset\tsize\n0\t4\n")
        cls.wad = "EXEC/WAD/PS4_LE/TEST.WAD"
        shell = "EXEC/WAD/PS4_LE/SHELL.WAD"
        block = compact.BLOCK
        # A zero-length file shares the WAD's physical offset. Include cache eviction,
        # an incompressible second block, and both exact-block and ragged file ends.
        data = {
            "EXEC/WAD/PS4_LE/SHELLA.TXT": b"",
            cls.wad: b"abcD" * (block // 4) + random.Random(42).randbytes(block)
                     + b"01234567" * block + b"tail" * 1287,
            shell: b"boot" * 65536,
            "EXEC/WAD/PS4_LE/REGION.TXT": b"region",
            "EXEC/WAD/PS4_LE/DEPENDENCYGRAPH.IFF": b"graph",
            "EXEC/WAD/PS4_LE/POS050.WAD": b"enemies",
            "EXEC/CINEMATICS/BONUSVO.BSF": b"bonus",
            "EXEC/CINEMATICS/BONUSVO.TXT": b"captions",
            "EXEC/SOUNDS/STREAMS_PS4/CINEMATICS/BONUSVO.XVAG": b"outtakes",
            "EXEC/CINEMATICS/OPENINGINT.BSF": b"opening" * 4096,
            "ENGLISH/SOUNDS/EX.XVAG": b"music!" * 23456,
            "JAPANESE/SOUNDS/EX.XVAG": b"talk" * (block // 2),
            "EXEC/WAD/PS4_LE/TINY.WAD": bytes(8192),
            "sce_sys/param.sfo": b"metadata",
            "sce_sys/pic1.png": b"image",
        }
        cls.names = [k for k in data if not compact.optional("romfs/" + k)]
        for name in (shell, "sce_sys/param.sfo", "sce_sys/pic1.png"):
            path = cls.game / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data[name])
        cls.full = image(root / "iOS/romfs.img", {"romfs/" + k: v for k, v in data.items()})
        opening = {"romfs/" + k: v for k, v in data.items()}
        opening["romfs/eboot.bin"] = b"compiled on the build host"
        cls.opening = image(root / "test/rom-part.img", opening)
        cls.lite = root / compact.LITE / "romfs.img"
        compact.pack(cls.full, cls.lite, root / "work", cls.tn)
        cls.original, cls.packed = dm_entries(cls.full), dm_entries(cls.lite)
        cls.table = compact.checked_table(cls.original, cls.packed)
        _, _, nf, _, _ = compact.HEADER.unpack_from(cls.table)
        cls.chunk_base = compact.HEADER.size + compact.FILE.size * nf
        base = cls.packed["romfs/" + cls.wad].offset
        cls.first = next(first for offset, _, first, _ in
                         compact.FILE.iter_unpack(cls.table[compact.HEADER.size:cls.chunk_base]) if offset == base)
        cls.base = base
        fake = {"graphics/guest.metallib": b"library", "graphics/display.metallib": b"display",
                "graphics/AssetIndex/programs.tsv": b"program map"}
        meta = dict(metal="4.0", minimum_os="26.0", target="iphoneos", title="CUSA01740",
                    programs=[{"function": "fixture"}], deferred=[],
                    display_sha256=hashlib.sha256(fake["graphics/display.metallib"]).hexdigest(),
                    sha256=hashlib.sha256(fake["graphics/guest.metallib"]).hexdigest())
        fake["graphics/guest.json"] = json.dumps(meta).encode()
        cls.shaders = image(root / "iOS/shaders.img", fake)
        native = root / "native.plist"
        native.write_bytes(plistlib.dumps(dict(library=b"MTLBfixture", layouts={}, variants={},
                                                 fetches={}, compiled={}), fmt=plistlib.FMT_BINARY))
        cls.play_shaders = root / "play/shaders.img"
        cls.extra = shader_image.pack(cls.tn, cls.shaders, native, cls.play_shaders)
        cls.pins = root / "Pair.plist"
        cls.pins.write_bytes(plistlib.dumps(fixture_pair(pair(cls.tn, cls.game, cls.profile, cls.full, cls.shaders, cls.lite)),
                                           fmt=plistlib.FMT_BINARY))

    @contextmanager
    def change(self, offset, value=None):
        with self.lite.open("r+b", buffering=0) as f:
            f.seek(offset)
            saved = f.read(len(value) if value is not None else 1)
            f.seek(offset)
            f.write(value if value is not None else bytes([saved[0] ^ 1]))
            try:
                yield
            finally:
                f.seek(offset)
                f.write(saved)

    def test_runtime_seek_read_and_bounds(self):
        for image in (self.full, self.lite):
            subprocess.run([self.reader, "exercise", image, self.full, *self.names], check=True)
        self.assertNotIn("romfs/EXEC/CINEMATICS/BONUSVO.BSF", self.packed)
        self.assertEqual(self.packed["romfs/EXEC/WAD/PS4_LE/SHELL.WAD"].size, 262144)
        self.assertGreater(compact.check_samples(self.original, self.packed, self.table), 0)

    def test_archive_pins_and_delivery(self):
        subprocess.run([self.volumes, self.full, self.shaders, self.pins], check=True)
        subprocess.run([self.volumes, self.lite, self.shaders, self.pins, "--compact"], check=True)
        plain = fixture_pair(pair(self.tn, self.game, self.profile, self.full, self.shaders))
        self.assertNotIn("compact", plain)
        plain_path = self.root / "Full.plist"
        plain_path.write_bytes(plistlib.dumps(plain))
        subprocess.run([self.volumes, self.full, self.shaders, plain_path], check=True)
        (self.full.parent / IPA).write_bytes(b"shared test archive")
        publish_companions(self.full.parent, self.lite.parent, self.root / "work")
        self.assertEqual({p.name for p in self.lite.parent.iterdir()}, {"romfs.img", "shaders.img", IPA})
        for name in ("shaders.img", IPA):
            self.assertEqual((self.full.parent / name).read_bytes(), (self.lite.parent / name).read_bytes())

    def test_play_requires_the_paired_external_supplement(self):
        from tools.resource_files import dm_entries
        manifest = self.root / "play-test.plist"
        pins = fixture_pair(dict(shader_pins(self.tn, self.profile, self.play_shaders), play=True, **self.extra))

        def check(image, expected, **overrides):
            manifest.write_bytes(plistlib.dumps(dict(pins, **overrides)))
            subprocess.run([self.volumes, self.full, image, manifest, "--play", expected], check=True)

        check(self.play_shaders, "full")
        check(self.shaders, "reject")
        check(self.play_shaders, "reject", native=bytes(32))
        check(self.play_shaders, "reject", aux_layouts={})
        for wrong in (dict(version=999), dict(native=bytes(32)), dict(library=bytes(32))):
            check(self.play_shaders, "reject", aux_layouts=dict(pins["aux_layouts"], **wrong))
        # Matching short numbers cannot substitute for the full fingerprint.
        check(self.play_shaders, "reject", seed_fingerprint=pins["seed_fingerprint"][:6]+"0"*58)
        for path in (shader_image.NATIVE, shader_image.FINGERPRINT, "graphics/guest.metallib"):
            with self.subTest(path=path):
                bad = self.root / "broken.img"
                payload = bytearray(self.play_shaders.read_bytes())
                payload[dm_entries(self.play_shaders)[path].offset] ^= 1
                bad.write_bytes(payload)
                check(bad, "reject")

    def test_play_accepts_renamed_and_edited_images_without_build_time_game_pins(self):
        pins = fixture_pair(dict(shader_pins(self.tn, self.profile, self.play_shaders), play=True, **self.extra))
        self.assertFalse({"part", "romfs", "compact", "sfo", "shell", "art"} & pins.keys())
        manifest = self.root / "universal.plist"

        def check(rom, kind):
            manifest.write_bytes(plistlib.dumps(pins))
            subprocess.run([self.volumes, rom, self.play_shaders, manifest, "--play", kind], check=True)

        check(self.opening, "part")
        check(self.full, "full")
        check(self.lite, "compact")
        renamed = self.root / "test/new-pack.img"
        renamed.write_bytes(self.opening.read_bytes())
        check(renamed, "part")
        with self.change(self.packed["romfs/EXEC/WAD/PS4_LE/REGION.TXT"].offset):
            check(self.lite, "compact")
        with self.change(self.packed["romfs/EXEC/WAD/PS4_LE/SHELL.WAD"].offset):
            check(self.lite, "compact")
        with self.change(self.packed[compact.TABLE].offset):
            check(self.lite, "reject")

    def test_reject_bad_table_before_reads(self):
        side = self.packed[compact.TABLE].offset
        for offset in (0, 8, 12, 16, 24, 32, 40, 48, 52, self.chunk_base):
            with self.subTest(offset=offset), self.change(side + offset):
                with self.assertRaises(ValueError):
                    compact.checked_table(self.original, self.packed)
                subprocess.run([self.reader, "reject", self.lite], check=True)
        with self.change(side + self.chunk_base + 8, struct.pack("<I", 0)):
            with self.assertRaises(ValueError):
                compact.checked_table(self.original, self.packed)
            subprocess.run([self.reader, "reject", self.lite], check=True)

    def test_reject_corrupted_data_and_crc(self):
        for i in (0, 1):
            pos = self.chunk_base + (self.first + i) * compact.CHUNK.size
            off, size, _ = compact.CHUNK.unpack_from(self.table, pos)
            self.assertEqual(size == compact.BLOCK, i == 1)
            command = [self.reader, "corrupt", self.lite, self.wad, str(i * compact.BLOCK)]
            with self.change(self.base + off):
                subprocess.run(command, check=True)
            with self.change(self.packed[compact.TABLE].offset + pos + 12):
                subprocess.run(command, check=True)
                # A changed CRC still describes valid extents but must fail the app's table pin.
                result = subprocess.run([self.volumes, self.lite, self.shaders, self.pins, "--compact"])
                self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
