# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/"packaging/ios"
sys.path.insert(0,str(IOS))
import aux_layout
from build import pin
from images import pack_image


def mock_layouts(pins):
    return aux_layout.catalog({"guest": {"g3_0102_0": {"stage": "fragment", "buffers": []}},
                               "supplement": {}}, pins)


class LauncherWiring(unittest.TestCase):
    def test_filename_is_not_an_authority(self):
        app=(IOS/"App.m").read_text()
        self.assertNotIn("shaderVariantName",app)
        self.assertIn("G3ProbeVolume(url,self->_pins)",app)
        self.assertIn("G3VerifyGraphicsCandidate",app)
        self.assertIn("stableURLOrder",app)
        self.assertIn("NSURLIsSymbolicLinkKey",app)
        self.assertIn("shortShaderFingerprint(_pins",app)
        self.assertNotIn("G3GraphicsImageSHA256",app)
        launch=(IOS/"Volumes.m").read_text().split("NSDictionary *G3ReadVolumes",1)[1]
        self.assertIn("pairCandidate(gpu,pins,trust,bundled ? NULL : &seed)",launch)
        self.assertIn("G3ReadVolumesWithBundle",app)

    def test_alias_reuses_inode_and_never_overwrites_existing(self):
        from play import graphics_filename_alias
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp); image=d/"shaders.img"; image.write_bytes(b"old")
            pins={"seed_fingerprint":"2c5209"+"0"*58}
            alias=graphics_filename_alias(image,pins)
            self.assertEqual(alias.name,"shaders-2c5209.img")
            self.assertTrue(alias.samefile(image))
            self.assertEqual(graphics_filename_alias(image,pins),alias)
            fresh=d/"new"; fresh.write_bytes(b"old")
            fresh.replace(image)
            pins["shader_image_sha256"]=hashlib.sha256(b"old").digest()
            self.assertEqual(graphics_filename_alias(image,pins),alias)
            self.assertFalse(alias.samefile(image))
            fresh.write_bytes(b"new")
            fresh.replace(image)
            pins["shader_image_sha256"]=hashlib.sha256(b"new").digest()
            with self.assertRaisesRegex(FileExistsError, "Different graphics"):
                graphics_filename_alias(image,pins)
            self.assertEqual(alias.read_bytes(),b"old")
            self.assertEqual(image.read_bytes(),b"new")
            alias.unlink()
            alias.symlink_to(image)
            with self.assertRaises(FileExistsError):
                graphics_filename_alias(image,pins)
            self.assertTrue(alias.is_symlink())


@unittest.skipUnless(os.environ.get("GOW3_TOUCHNX") and shutil.which("xcrun"),"requires TouchNX image builder and Xcode")
class VolumeDiscovery(unittest.TestCase):
    def test_real_format_detection_full_identity_and_no_symlink(self):
        tn=Path(os.environ["GOW3_TOUCHNX"])
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            stamp=d/"stamp";stamp.write_bytes(b"5"*64+b"\n")
            blob=d/"data";blob.write_bytes(b"TEST_UNCHANGED_IMAGE_INDEX")
            other=d/"other";other.write_bytes(b"old seed shape")
            renamed=d/"任意名称.dat"
            pack_image(tn,renamed,d/"a",[("graphics/fingerprint.txt",stamp),("graphics/native.plist",blob)])
            changed=d/"copy.img"
            raw=renamed.read_bytes().replace(blob.read_bytes(),b"X"+blob.read_bytes()[1:],1)
            changed.write_bytes(raw)
            self.assertEqual(pin(renamed),pin(changed))
            game=d/"shaders-558866e1.img"
            pack_image(tn,game,d/"b",[("romfs/EXEC/WAD/PS4_LE/SHELL.WAD",blob)])
            wrong=d/"another.img"
            pack_image(tn,wrong,d/"c",[("graphics/fingerprint.txt",stamp),("graphics/native.plist",other)])
            symlink=d/"external.img"; symlink.symlink_to(renamed)
            info=d/"Pair.plist"
            info.write_bytes(plistlib.dumps(dict(shaders=pin(renamed),seed_fingerprint="5"*64,
                                                  shader_image_sha256=hashlib.sha256(renamed.read_bytes()).digest())))
            exe=d/"probe"
            subprocess.run(["xcrun","clang","-Wno-deprecated-declarations","-fobjc-arc","-I",str(IOS),
                            "-I",str(tn/"core/resources"), str(ROOT/"tests/ios_volume_discovery.m"),
                            str(IOS/"Volumes.m"),str(IOS/"Blocks.c"),"-framework","Foundation","-lcompression","-lz","-o",str(exe)],check=True)
            subprocess.run([exe,info,renamed,changed,game,wrong,symlink],check=True)

    def test_signed_member_anchors_and_legacy_boot_scan(self):
        from graphics_integrity import runtime_pins
        from tools.resource_files import dm_entries
        import json
        tn=Path(os.environ["GOW3_TOUCHNX"])
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            entries={
               "graphics/fingerprint.txt":b"5"*64+b"\n",
               "graphics/native.plist":b"native-mock",
               "graphics/guest.metallib":b"guest-mock",
               "graphics/display.metallib":b"display-mock",
               "graphics/AssetIndex/programs.tsv":b"programs-mock",
               "graphics/pso_manifest.tsv":b"seed-mock",
               "graphics/ShaderCatalog/0102_0.recipe":b"recipe-mock",
               "graphics/guest.json":json.dumps(dict(metal="4.0",minimum_os="26.0",target="iphoneos",
                                                   title="CUSA01740",programs=[{"function":"g3_0102_0"}])).encode(),
            }
            files=[]
            for idx,(name,data) in enumerate(entries.items()):
                path=d/str(idx); path.write_bytes(data); files.append((name,path))
            game=d/"game.img"; pack_image(tn,game,d/"rom",[("romfs/EXEC/WAD/PS4_LE/SHELL.WAD",files[-1][1])])
            good=d/"data.img"; pack_image(tn,good,d/"work",files)
            original=good.read_bytes()
            info=d/"Pair.plist"
            sha=lambda data:hashlib.sha256(data).digest()
            pins=dict(play=True,shaders=pin(good),seed_fingerprint="5"*64,shader_image_sha256=sha(original),
              graphics_integrity=runtime_pins(dm_entries(good)))
            for key,path in dict(native="native.plist",library="guest.metallib",display="display.metallib",
                    programs="AssetIndex/programs.tsv",meta="guest.json").items():pins[key]=sha(entries["graphics/"+path])
            pins["aux_layouts"]=mock_layouts(pins)
            pins["resource_bindings"]=dict(version=1,layouts={},fetches={},live=["g3_0102_0"],
                **{key:pins[key] for key in ("library","native","meta")})
            info.write_bytes(plistlib.dumps(pins))
            variants=[]
            for n in (b"native-mock",b"recipe-mock",b"seed-mock"):
                changed=d/(n.decode()+".img");changed.write_bytes(original.replace(n,b"X"+n[1:],1));variants.append(changed)
            corrupt=d/"index.img"; corrupt.write_bytes(original[:-1]+bytes([original[-1]^1]))
            exe=d/"check"
            subprocess.run(["xcrun","clang","-Wno-deprecated-declarations","-fobjc-arc","-I",str(IOS),
                            "-I",str(tn/"core/resources"),str(ROOT/"tests/ios_graphics_members.m"),
                            str(IOS/"Volumes.m"),str(IOS/"Blocks.c"),"-framework","Foundation","-lcompression","-lz","-o",str(exe)],check=True)
            subprocess.run([exe,info,game,good,*variants,corrupt,variants[0]],check=True)

    def test_app_seed_and_explicit_migrated_external_graphics(self):
        from graphics_integrity import runtime_pins
        from shader_image import resources
        import json
        tn=Path(os.environ["GOW3_TOUCHNX"])
        dm_entries=resources(tn).dm_entries
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            entries={
               "graphics/fingerprint.txt":b"5"*64+b"\n",
               "graphics/native.plist":b"native-mock",
               "graphics/guest.metallib":b"guest-mock",
               "graphics/display.metallib":b"display-mock",
               "graphics/AssetIndex/programs.tsv":b"programs-mock",
               "graphics/ShaderCatalog/0102_0.recipe":b"recipe-mock",
               "graphics/guest.json":json.dumps(dict(metal="4.0",minimum_os="26.0",target="iphoneos",
                                                   title="CUSA01740",programs=[{"function":"g3_0102_0"}])).encode(),
            }
            files=[]
            for idx,(name,data) in enumerate(entries.items()):
                path=d/str(idx); path.write_bytes(data); files.append((name,path))
            game=d/"game.img"; pack_image(tn,game,d/"rom",[("romfs/EXEC/WAD/PS4_LE/SHELL.WAD",files[-1][1])])
            canonical=d/"seedless.img"; pack_image(tn,canonical,d/"canonical",files)
            obsolete=d/"old.tsv"; obsolete.write_bytes(b"old-external-seed")
            compatible=d/"legacy.img"
            pack_image(tn,compatible,d/"legacy",files+[("graphics/pso_manifest.tsv",obsolete)])
            other=d/"other.img"
            # Same prefilter identity and layout. Altering bytes in the old
            # external leaf cannot land in the signed overlay or pass mounts.
            other.write_bytes(compatible.read_bytes().replace(b"old-external-seed",b"bad-external-seed",1))
            self.assertEqual(pin(compatible),pin(other))
            info=d/"Pair.plist"
            sha=lambda data:hashlib.sha256(data).digest()
            shader="1"*64; seed=("# GOW3-PSO-SEED-1\t"+shader+"\n").encode()
            shared=d/"Game"; shared.mkdir(); (shared/"pso_manifest.tsv").write_bytes(seed)
            bad=d/"corrupt"; bad.mkdir(); (bad/"pso_manifest.tsv").write_bytes(seed[:-1]+b"x")
            pins=dict(play=True,shaders=pin(canonical),seed_fingerprint="5"*64,shader_id=shader,
                shader_image_sha256=sha(canonical.read_bytes()),graphics_integrity=runtime_pins(dm_entries(canonical)),
                bundled_pso=dict(version=1,bytes=len(seed),sha256=sha(seed)),
                legacy_graphics=dict(shaders=pin(compatible),shader_image_sha256=sha(compatible.read_bytes()),
                                     seed=sha(obsolete.read_bytes())))
            for key,path in dict(native="native.plist",library="guest.metallib",display="display.metallib",
                    programs="AssetIndex/programs.tsv",meta="guest.json").items(): pins[key]=sha(entries["graphics/"+path])
            pins["aux_layouts"]=mock_layouts(pins)
            pins["resource_bindings"]=dict(version=1,layouts={},fetches={},live=["g3_0102_0"],
                **{key:pins[key] for key in ("library","native","meta")})
            info.write_bytes(plistlib.dumps(pins))
            exe=d/"bundle-check"
            subprocess.run(["xcrun","clang","-Wno-deprecated-declarations","-fobjc-arc","-I",str(IOS),
                            "-I",str(tn/"core/resources"),str(ROOT/"tests/ios_bundled_pso.m"),
                            str(IOS/"Volumes.m"),str(IOS/"Blocks.c"),"-framework","Foundation","-lcompression","-lz","-o",str(exe)],check=True)
            subprocess.run([exe,info,game,canonical,compatible,other,shared,bad],check=True)

    def test_trusted_prebake_copies_reject_offset_and_payload_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/"check"
            subprocess.run(["xcrun","clang++","-std=c++20","-Wno-deprecated-declarations","-I",str(IOS),
                            str(ROOT/"tests/ios_prebake_integrity.cpp"),"-lz","-o",str(exe)],check=True)
            subprocess.run([exe],check=True)
