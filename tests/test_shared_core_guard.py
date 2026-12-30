"""Offline omission controls, plus actual SDK dependency/preprocess receipts."""
import copy
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import audit_shared_metal_core as guard
from compiler_deps import compile_object
from native import compiler

NAME = "g3_123456789abcdef0_0"
DIGEST = "0" * 64


def package():
    layout = struct.pack("<4sQBBBB", b"G3L2", 0x123456789abcdef0, 16, 0, 0, 1)
    return {"layouts":{NAME:layout + bytes(10)},
            "fetches":{NAME:b"G3V1\x01"+struct.pack("<IBBBBB",0,0,4,5,6,7)}}


def manifest(sdk):
    return dict(schema=1,sdk=sdk,target=guard.TARGETS[sdk][0],commit="a"*40,
                binary=DIGEST,linkmap=DIGEST,metal=DIGEST,image=DIGEST,shader_id=DIGEST,
                seed_fingerprint=DIGEST,defined=list(guard.REPLAY+guard.BACKEND),
                objects={name:{"owned":{name:DIGEST}, "preprocessed_sha256":DIGEST}
                         for name in guard.COMMON}, fetches=guard.verify_g3v1(package()),
                aot={"level":"1","guest_objects":2,"strict_math_and_aliasing":True},
                portability=[])


class SharedGuard(unittest.TestCase):
    def test_current_live_shader_entry_point_is_required(self):
        symbols = set(guard.REPLAY + guard.BACKEND)
        symbols.discard("-[G3Screen liveStage:vertex:draw:token:liveSlot:error:]")
        symbols.add("-[G3Screen liveStage:vertex:draw:token:error:]")
        with self.assertRaisesRegex(ValueError, "Missing linked common implementation.*liveSlot"):
            guard.require_symbols(symbols)

    def test_product_omissions_fail_closed(self):
        mac, ios = manifest("macosx"),manifest("iphoneos")
        self.assertEqual(guard.compare(mac,ios,[NAME])["g3v1_count"],1)
        for key in ("image", "shader_id", "seed_fingerprint", "metal"):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "External shader images differ"):
                guard.compare(mac, dict(ios, **{key:"1"*64}))
        for symbol in guard.REPLAY + guard.BACKEND:
            bad = copy.deepcopy(ios)
            bad["defined"].remove(symbol)
            with self.assertRaisesRegex(ValueError, "Missing linked common implementation"):
                guard.compare(mac,bad)
        bad = copy.deepcopy(ios)
        del bad["objects"]["LiveShader.cpp"]
        with self.assertRaisesRegex(ValueError, "required core object"):
            guard.compare(mac,bad)
        bad = copy.deepcopy(ios)
        bad["objects"]["Screen.m"]["owned"]["Screen.m"] = "1"*64
        with self.assertRaisesRegex(ValueError, "core compiler inputs differ"):
            guard.compare(mac,bad)
        del bad["objects"]["Screen.m"]["preprocessed_sha256"]
        with self.assertRaisesRegex(ValueError, "Missing preprocessing evidence"):
            guard.compare(mac,bad)
        bad = copy.deepcopy(ios)
        bad["fetches"].clear()
        with self.assertRaisesRegex(ValueError, "required core object or G3V1"):
            guard.compare(mac,bad,[NAME])

    def test_binary_symbols_do_not_hide_the_linked_object_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            link_map = Path(tmp) / "play.map"
            link_map.write_bytes("# Object files:\n[  0] linker dummy\n[  1] /tmp/战神/Screen.m.o\n".encode()
                                 + b"# Sections:\n# Symbols:\n\xda\xf0broken symbol\n")
            self.assertEqual(guard.read_link_objects(link_map), ["linker dummy", "/tmp/战神/Screen.m.o"])
            link_map.write_bytes(b"[  1] /tmp/Screen.m.o\n")
            with self.assertRaisesRegex(ValueError, "no section boundary"):
                guard.read_link_objects(link_map)

    def test_required_fetch_missing_malformed_or_unpaired(self):
        data = package()
        self.assertIn(NAME,guard.verify_g3v1(data,[NAME]))
        with self.assertRaisesRegex(ValueError, "Missing/orphan"):
            guard.verify_g3v1(data,["g3_missing"])
        with self.assertRaisesRegex(ValueError, "Missing/orphan"):
            guard.verify_g3v1({"layouts":data["layouts"]},[NAME])
        data["fetches"][NAME] = data["fetches"][NAME][:-1] + b"\x08"
        with self.assertRaisesRegex(ValueError, "Invalid G3V1 specialization"):
            guard.verify_g3v1(data,[NAME])

    def test_unknown_or_repeated_platform_branch_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p = root / guard.IOS / "Screen.m"
            p.parent.mkdir(parents=True)
            text = "#if TARGET_OS_IOS\nint i;\n#endif\n"
            p.write_text(text)
            name = str(p.relative_to(root))
            row = {"file":name,"condition":"#if TARGET_OS_IOS","max":1,"reason":"fixture"}
            self.assertEqual(guard.check_source(root,[name],[row])[0]["count"],1)
            p.write_text(text*2)
            with self.assertRaisesRegex(ValueError,"Unreviewed"):
                guard.check_source(root,[name],[row])
            p.write_text(text.replace("TARGET_OS_IOS","TARGET_OS_OSX"))
            with self.assertRaisesRegex(ValueError,"Unreviewed"):
                guard.check_source(root,[name],[row])


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("xcrun"), "requires an Apple SDK")
class RealSDKReceipt(unittest.TestCase):
    def test_preprocessed_shared_screen_requirements_on_both_sdks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            ios = root / guard.IOS
            ios.mkdir(parents=True)
            screen = ios / "Screen.m"
            (ios/"LiveShader.h").write_text("int g3LiveResolve(void);\n")
            (ios/"LiveLibrary.h").write_text('#include "LiveShader.h"\n')
            (ios/"DrawState.h").write_text("enum { testStageTextureLimit = 16 };\n")
            (ios/"ComputeShader.h").write_text("int g3ComputeResolve(void);\n")
            (ios/"ComputeBinding.h").write_text("int g3ComputeView(void);\n")
            (ios/"Compute.inc").write_text('#include "ComputeShader.h"\n#include "ComputeBinding.h"\n')
            screen.write_text('#include "LiveLibrary.h"\n#include "DrawState.h"\n#include "BindingPlan.h"\n#include "Geometry.inc"\n#include "Compute.inc"\n#include "Material.inc"\n'
                              '#include "TextureOwnership.inc"\n#include "TextureUpgrade.h"\n')
            (ios/"BindingPlan.h").write_text("int g3BindingStagePlan(void) { return 3; }\n")
            (ios/"Geometry.inc").write_text("int g3CompileLayout(void) { return 4; }\n"
                                            "int g3LoadLayout(void) { return 5; }\n")
            (ios/"Material.inc").write_text("int material(void) { return 7; }\n")
            (ios/"TextureOwnership.inc").write_text("int owner(void) { return 1; }\n")
            (ios/"TextureUpgrade.h").write_text('#include "TextureUsage.h"\n')
            (ios/"TextureUsage.h").write_text("int usage(void) { return 1; }\n")
            tracked = {str(p.relative_to(root)) for p in ios.glob("*")}
            before = {}
            for sdk in guard.TARGETS:
                obj = root / sdk / "Screen.m.o"
                obj.parent.mkdir()
                compile_object([*compiler(sdk), "-DGOW3_IOS_PLAY=1"],screen,obj)
                before[sdk] = guard.audit_object(root,sdk,obj,tracked,preprocess=True)
                wrong = "iphoneos" if sdk == "macosx" else "macosx"
                with self.assertRaisesRegex(ValueError,"target mismatch"):
                    guard.audit_object(root,wrong,obj,tracked)
            self.assertEqual(before["macosx"]["owned"],before["iphoneos"]["owned"])
            (ios/"TextureUpgrade.h").write_text("")
            obj = root / "iphoneos" / "Screen.m.o"
            compile_object([*compiler("iphoneos"), "-DGOW3_IOS_PLAY=1"],screen,obj)
            with self.assertRaisesRegex(ValueError, "Missing compiler dependency: Screen.m: TextureUsage.h"):
                guard.audit_object(root,"iphoneos",obj,tracked)
            (ios/"TextureUpgrade.h").write_text('#include "TextureUsage.h"\n')
            compile_object([*compiler("iphoneos"), "-DGOW3_IOS_PLAY=1"],screen,obj)
            (ios/"Geometry.inc").write_text("int g3CompileLayout(void) { return 4; }\n")
            obj = root / "iphoneos" / "Screen.m.o"
            with self.assertRaisesRegex(ValueError,"Stale compiler input"):
                guard.audit_object(root,"iphoneos",obj,tracked,preprocess=True)
            compile_object([*compiler("iphoneos"), "-DGOW3_IOS_PLAY=1"],screen,obj)
            with self.assertRaisesRegex(ValueError,"Missing preprocessed implementation.*g3LoadLayout"):
                guard.audit_object(root,"iphoneos",obj,tracked,preprocess=True)


if __name__ == "__main__":
    unittest.main()
