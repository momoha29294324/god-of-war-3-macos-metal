# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

IOS=Path(__file__).resolve().parents[1]/"packaging/ios"
sys.path.insert(0,str(IOS))
import play
import paired_profiles

class PlayImage(unittest.TestCase):
    def test_only_one_image_and_aot_build(self):
        self.assertEqual(list(paired_profiles.ROWS),["play"])
        with tempfile.TemporaryDirectory() as directory:
            work=Path(directory)
            decoder=work/"ff-iphoneos/dist/lib/libavcodec.a"
            decoder.parent.mkdir(parents=True)
            decoder.touch()
            (work/"iphoneos").mkdir()
            (work/"iphoneos/play-linked").touch()
            # The real linker hashes the live translator object before linking the AOT image.
            translator=work/"LiveShader.cpp.o"
            translator.write_bytes(b"test translator")
            pins=dict(shader_image_sha256=bytes(32),shader_id="id",seed_fingerprint="seed")
            profile=work/"profile"
            with patch.multiple(play, image_pins=lambda *_:pins, runtime=lambda *a,**k:[],
                                renderer_objects=lambda *args:[translator] if IOS/"LiveShader.cpp" in args[-1] else [],
                                shader_libraries=lambda *_:[],
                                compiler=lambda *_:[], check_graphics=lambda *_:None), \
                 patch.object(play.subprocess,"run") as link, \
                 patch.object(play,"build_objects",return_value=["game.o"]) as build, \
                 patch.dict(play.os.environ,{"G3_INCREMENTAL_COVERAGE_STORE":"","G3_IOS_FIRST_BATTLE_BUILD":""}):
                play.link("iphoneos",work,profile,work,work,1,work,work/"gfx.img")
                build.assert_called_once_with(profile,work,work,"iphoneos",1,play=True,
                                              internal_proof=False,aspect_base=profile)
                self.assertEqual(link.call_args.args[0].count("game.o"),1)
                self.assertEqual(link.call_args.args[0].count(translator),1)

    def test_version_selects_one_loader_independently_of_scene_size(self):
        current = paired_profiles.game_versions()[0]
        row = dict(current.manifest["profiles"]["play"])
        row["boot-linked.bin"] = "a"*64
        second = paired_profiles.GameVersion(current.title, "09.99", "b"*64,
                                             {"schema": 2, "profiles": {"play": row}}, 42)
        report = {"source_sha256": second.executable,
                  "sfo": {"TITLE_ID": second.title, "APP_VER": second.app_ver, "VERSION": "01.01"}}
        with patch.object(paired_profiles, "game_versions", return_value=(current, second)):
            self.assertEqual(paired_profiles.select_version(report), second)
            self.assertEqual(paired_profiles.select_version(report, second.key), second)
            self.assertEqual(paired_profiles.version_for_manifest(second.manifest), second)
            with self.assertRaisesRegex(ValueError, "Requested"):
                paired_profiles.select_version(report, current.key)
            with self.assertRaisesRegex(ValueError, "do not match"):
                paired_profiles.select_version(dict(report, source_sha256=current.executable))
            with self.assertRaisesRegex(ValueError, "Unknown"):
                paired_profiles.select_version(dict(report, source_sha256="c"*64))
            with self.assertRaisesRegex(ValueError, "do not match"):
                current.check(second.title, second.app_ver, second.executable)
