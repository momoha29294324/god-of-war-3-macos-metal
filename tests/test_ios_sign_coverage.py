"""Exercise the transaction using synthetic IPA payloads, no identity or game files."""
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import sign_coverage as coverage


def executable(signed=False):
    text, link, end = 32, 184, 256
    original_size, signing_offset, signing_length = 4359, 4368, 120
    size = signing_offset + signing_length if signed else original_size
    link_size = size - 4096
    data = bytearray(size)
    struct.pack_into("<8I", data, 0, *coverage._ARM64_EXEC, 2+signed,
                     end-32+(16 if signed else 0), 0, 0)
    struct.pack_into("<II16s4Q4I", data, text, 0x19, 152, b"__TEXT",
                     0x100000000, 0x4000, 0, 4096, 5, 5, 1, 0)
    struct.pack_into("<I", data, text+72+48, 512)
    struct.pack_into("<II16s4Q4I", data, link, 0x19, 72, b"__LINKEDIT",
                     0x100004000, 0x4000, 4096, link_size, 1, 1, 0, 0)
    data[512:519] = b"PAYLOAD"
    data[4096:4103] = b"SYMBOLS"
    if signed:
        struct.pack_into("<4I", data, end, 0x1d, 16, signing_offset, signing_length)
        data[signing_offset:] = b"s"*signing_length
    return bytes(data)


def archive(path, entries):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as out:
        for key, data in entries.items():
            out.writestr(key, data)
    return path


class SigningCoverage(unittest.TestCase):
    def setUp(self):
        self.stage = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.stage)
        self.work = self.root / "work"
        self.work.mkdir()
        self.pair = coverage.PREFIX + "Game/Pair.plist"
        self.info = coverage.PREFIX + "Info.plist"
        self.before = {coverage._BINARY: executable(), self.pair: b"pair fixture", self.info: b"metadata"}
        self.after = {**self.before, coverage._BINARY: executable(True),
                      **{key: b"signature fixture" for key in coverage._SIGNING}}
        self.unsigned = archive(self.root / "unsigned.ipa", self.before)
        self.signed = archive(self.root / "signed.ipa", self.after)
        self.image = self.root / "shaders.img"
        self.image.write_bytes(b"old image")
        self.requirements = self.root / "required"
        self.requirements.write_bytes(b"independent")
        self.report = self.root / "coverage.json"
        self.link = dict(compute_adapters={"one": 1}, checked_pairs_linked=True)
        self.digest = hashlib.sha256(self.image.read_bytes()).digest()
        self.product = {**self.link, "image": self.digest.hex()}

    def transaction(self):
        with patch("shader_coverage.verify", return_value=self.product) as self.deep:
            return coverage.CoverageTransaction(
                self.work, self.unsigned, self.image, self.root, self.requirements, self.report)

    def finish(self, transaction, *, link=None, digest=None, signed_sha256=None):
        with patch("sign_coverage.linked_package", return_value=(
            {"shader_image_sha256": self.digest if digest is None else digest},
            self.link if link is None else link,
        )):
            return transaction.postverify(
                self.signed, signed_sha256=signed_sha256 or coverage.file_digest(self.signed))

    def test_fast_gate_rechecks_signed_link_and_never_reuses_file_report(self):
        t = self.transaction()
        self.report.write_text('{"status":"pass"}')
        with self.assertRaisesRegex(ValueError, "Missing successful unsigned"):
            self.finish(t)
        t.preverify()
        self.assertEqual(self.deep.call_count, 1)
        self.assertEqual(self.finish(t), "same audited image and signing-only executable delta")
        self.assertEqual(self.deep.call_count, 1)
        for change in (dict(link={**self.link, "checked_pairs_linked": False}),
                       dict(digest=bytes(32))):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "pairing changed"):
                self.finish(t, **change)

    def test_different_image_same_length_rejects_even_when_stat_looks_fresh(self):
        t = self.transaction()
        t.preverify()
        import os
        stamp = self.image.stat()
        self.image.write_bytes(b"new image")
        os.utime(self.image, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.assertEqual(t.audited_image.read_bytes(), b"old image")
        self.assertEqual(self.image.stat().st_size, stamp.st_size)
        self.assertEqual(self.image.stat().st_mtime_ns, stamp.st_mtime_ns)
        with self.assertRaisesRegex(ValueError, "image changed"):
            self.finish(t)

    def test_stale_requirements_and_unsigned_rejected(self):
        for file in (self.requirements, self.unsigned):
            with tempfile.TemporaryDirectory(dir=self.root) as work_source:
                original = file.read_bytes()
                self.work = Path(work_source)
                t = self.transaction()
                t.preverify()
                file.write_bytes(b"other bytes")
                with self.subTest(file=file.name), self.assertRaisesRegex(ValueError, "requirements changed"):
                    self.finish(t)
                file.write_bytes(original)

    def test_changed_pair_unexpected_member_and_corrupt_crc(self):
        t = self.transaction()
        t.preverify()
        for changed in ({self.pair: b"PAIR fixture"}, {coverage.PREFIX + "extra": b"x"}):
            with self.subTest(changed=changed):
                archive(self.signed, self.after | changed)
                with self.assertRaisesRegex(ValueError, "IPA member"):
                    self.finish(t)
        archive(self.signed, self.after)
        data = self.signed.read_bytes()
        marker = self.before[self.pair]
        self.assertEqual(data.count(marker), 1)
        self.signed.write_bytes(data.replace(marker, b"PAIR fixture"))
        with self.assertRaisesRegex(zipfile.BadZipFile, "Bad CRC"):
            self.finish(t)

    def test_rejects_another_signature_for_the_same_executable_payload(self):
        t = self.transaction()
        t.preverify()
        pinned = coverage.file_digest(self.signed)
        data = self.after[coverage._BINARY]
        changed_signature = data[:-1] + b"t"
        archive(self.signed, self.after | {coverage._BINARY: changed_signature})
        self.assertTrue(coverage._only_appended_signature(executable(), changed_signature))
        with self.assertRaisesRegex(ValueError, "Signed IPA changed"):
            self.finish(t, signed_sha256=pinned)

    def test_machine_code_linkedit_symbols_and_padding_are_preserved(self):
        before, signed = executable(), executable(True)
        self.assertTrue(coverage._only_appended_signature(before, signed))
        for location in (512, 4096, 4359):
            changed = bytearray(signed)
            changed[location] ^= 1
            with self.subTest(location=location), self.assertRaisesRegex(ValueError, "changed while signing"):
                coverage._only_appended_signature(before, changed)

    def test_unknown_signing_layout_repeats_complete_audit(self):
        before = self.before | {coverage._BINARY: b"previously unrecognized Mach-O"}
        archive(self.unsigned, before)
        t = self.transaction()
        t.preverify()
        self.assertIn("full post-sign audit", self.finish(t))
        self.assertEqual(self.deep.call_count, 2)
        self.deep.return_value = self.product | {"checked_pairs_linked": False}
        with self.assertRaisesRegex(ValueError, "pairing changed"):
            self.finish(t)
