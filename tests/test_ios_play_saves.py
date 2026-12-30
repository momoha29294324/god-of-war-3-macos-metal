# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "darwin", "Requires Foundation")
class PlaySaves(unittest.TestCase):
    def test_save_locations_and_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            fixture = base / "play-saves"
            subprocess.run(["cc", "-DGOW3_HOST_COMPONENT_TEST", "-fobjc-arc", "-framework", "Foundation",
                            ROOT / "tests/ios_play_saves.m", ROOT / "src/runtime_file.c", "-o", fixture], check=True)
            docs, user, opening = base / "Documents", base / "User", base / "OpeningUser"
            old = user / "savedata/1/CUSA01740"
            full, part = docs / "save", docs / "opening/save"
            slot = "AUTOSAVE/SAVEDATA"

            def boot(edition, *, fails=False):
                directory = opening if edition == "opening" else user
                result = subprocess.run([fixture, directory, docs, edition], capture_output=True, text=True)
                self.assertEqual(result.returncode, int(fails), result.stderr)

            boot("private")  # Existing desktop / isolated replay layout
            self.assertFalse(docs.exists())
            meta = (old / "AUTOSAVE.sce_sys/param.bin").stat().st_ino
            boot("opening")
            boot("full")
            self.assertFalse(old.exists())
            self.assertFalse(old.with_suffix(".memory").exists())
            self.assertEqual((full / "AUTOSAVE.sce_sys/param.bin").stat().st_ino, meta)
            boot("full")
            boot("opening")
            self.assertEqual((full / slot).read_bytes(), b"F")
            self.assertEqual((part / slot).read_bytes(), b"O")
            self.assertTrue((user / "temp0").is_dir())
            self.assertFalse((full / "temp0").exists())

            # Resume an opening migration interrupted after staging the memory blob.
            staged = opening / "savedata/1/CUSA01740"
            staged.parent.mkdir(parents=True)
            part.rename(staged)
            boot("opening")
            self.assertFalse(staged.exists())
            self.assertEqual((part / slot).read_bytes(), b"O")

            (old / "AUTOSAVE").mkdir(parents=True)
            (old / slot).write_bytes(b"older")
            boot("full", fails=True)
            self.assertEqual((old / slot).read_bytes(), b"older")
            self.assertEqual((full / slot).read_bytes(), b"F")
            part.rename(docs / "backup")
            part.symlink_to(full)
            boot("opening", fails=True)
