import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import air_gaia_checkpoint as checkpoint


class GaiaPaths(unittest.TestCase):
    def test_unconfigured_or_unmounted_root_never_uses_current_directory(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(KeyError):
                checkpoint.game_root()
            for name in ("", ".", "/tmp", "/Volumes/Example", "/Volumes/Example/Game"):
                os.environ["GOW3_GAME_ROOT"] = name
                with mock.patch.object(Path, "is_mount", return_value=False):
                    with self.assertRaises(ValueError):
                        checkpoint.game_root()

    def test_stage_roots_are_scoped_to_one_game(self):
        root = Path("/Volumes/Example/My Game")
        with mock.patch.dict(os.environ, GOW3_GAME_ROOT=str(root)), \
                mock.patch.object(Path, "is_mount", return_value=True), \
                mock.patch.object(Path, "is_dir", return_value=True), \
                mock.patch.object(Path, "resolve", return_value=root):
            self.assertEqual(checkpoint.stage_dirs(), (root / "_wide-air-recovery", root / "_build"))

    def test_checkpoint_must_be_pinned_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            source = root / "original/User/savedata/1/CUSA01740"
            source.mkdir(parents=True)
            (root / "original/summary.json").write_text("{}")
            (root / "_build").mkdir()
            target = root / "_build/test"
            with mock.patch.object(checkpoint, "game_root", return_value=root), \
                    mock.patch.dict(os.environ, GOW3_AIR_CHECKPOINT=str(source)):
                with self.assertRaisesRegex(ValueError, "sandbox"):
                    checkpoint.stage(root / "other")
                with self.assertRaisesRegex(ValueError, "not authenticated"):
                    checkpoint.stage(target)
                self.assertFalse(target.exists())
