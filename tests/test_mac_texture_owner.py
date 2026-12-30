# SPDX-License-Identifier: GPL-2.0-or-later
"""Offscreen integration of the production ownership methods with MetalReplay."""
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import unittest

ROOT = Path(os.environ.get("G3_OWNER_SOURCE_ROOT", Path(__file__).resolve().parents[1]))
IOS = ROOT / "packaging/ios"
FIXTURE = Path(__file__).with_name("mac_texture_owner.m")


def part(text, start, stop):
    i = text.index(start)
    return text[i:text.index(stop, i)]


@unittest.skipUnless(platform.system() == "Darwin" and platform.machine() == "arm64"
                     and int(platform.mac_ver()[0].split(".")[0]) >= 26, "Metal 4 requires Apple Silicon and macOS 26")
class MacTextureOwner(unittest.TestCase):
    def test_real_owner_and_replay(self):
        with tempfile.TemporaryDirectory(prefix="g3-owner-") as tmp:
            temp = Path(tmp)
            screen = (IOS / "Screen.m").read_text()
            geo = (IOS / "Geometry.inc").read_text()
            submit = (IOS / "Submit.c").read_text()
            (temp / "OwnerHelpers.inc").write_text(
                part(screen, "static id<MTLTexture> g3BGR(", "static void requestDraw("))
            (temp / "OwnerFinish.inc").write_text(part(
                geo, "static BOOL g3LandParticleDepth(", "// Start a new encoder"))
            (temp / "OwnerCopy.inc").write_text(part(
                (IOS / "Material.inc").read_text(), "- (id<MTLTexture>)readableCopy:", "- (id<MTLTexture>)groupMaterial:"))
            (temp / "OwnerResolve.inc").write_text(part(
                geo, "- (BOOL)needsResolve:", "static BOOL g3ReadsOutput("))
            (temp / "OwnerPublish.inc").write_text(part(
                submit, "static int publishStockRelease(G3Release event,uint64_t *physical,uint64_t exactEpoch) {", "static int finish_event("))
            binary = temp / "owner"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang++", "-arch", "arm64",
                            "-mmacosx-version-min=26.0", "-std=c++17", "-c", IOS / "TileLayout.mm",
                            "-o", temp / "tile.o"], check=True, timeout=60)
            cmd = ["xcrun","--sdk","macosx","clang","-arch","arm64","-mmacosx-version-min=26.0",
                   "-fobjc-arc","-fblocks","-DG3_PLAY_ASPECT=1","-I",IOS,"-I",temp,"-I",ROOT, FIXTURE,
                   *(IOS / name for name in ("MetalReplay.m","Timeline.m","MobileLifecycle.c","MobileLog.c")),
                   temp/"tile.o","-lc++","-framework","Foundation","-framework","Metal","-o",binary]
            run = subprocess.run(cmd,text=True,capture_output=True,timeout=60)
            self.assertEqual(run.returncode,0,run.stdout+run.stderr)
            env = dict(os.environ, MTL_DEBUG_LAYER="1")
            # Each ownership case gets a fresh process because recording mode
            # and the Metal thread claim are cached process-wide.
            for key in ("DM_NVN_SUB_MERGE", "DM_NVN_GPUPROF", "G3_TEXTURE_USAGE_TRACE"):
                env.pop(key, None)

            def execute(args, recording, reuse=1):
                case_env = dict(env, DM_NVN_ENC_THREAD=str(recording), G3_EXPOSURE_REUSE=str(reuse))
                run = subprocess.run([binary, *args], text=True, capture_output=True,
                                     timeout=30, env=case_env)
                if run.returncode == 77:
                    self.skipTest("Metal 4 and Apple5 required")
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertNotIn("Validation Error", run.stderr)
                return run.stdout

            baseline = execute([], 1)
            for recording in (0, 1):
                self.assertIn(f"PASS: actual texture owner and in-flight readbacks recording={recording}",
                              baseline)
            for mode, name in enumerate(("legacy", "exact-color", "adaptive")):
                for recording in (0, 1):
                    with self.subTest(mode=name, recording=recording):
                        output = execute(["ownership", name, str(recording)], recording)
                        suffix = f"mode={mode} recording={recording}"
                        self.assertIn(f"PASS: 193 surfaces and scaled readback {suffix}", output)
                        self.assertIn(f"PASS: label invalidates overlap {suffix}", output)
                        self.assertIn(f"PASS: remapped label follows publication {suffix}", output)
                        self.assertIn(f"PASS: same root and disjoint hits {suffix}", output)
                        for kind in ("bgra", "rg16", "depth", "remap", "mapping"):
                            self.assertIn(f"PASS: independent {kind} invalidates overlap {suffix}", output)
            self.assertIn("PASS: exposure reuse disabled", execute(["ownership", "adaptive", "1"], 1, reuse=0))
