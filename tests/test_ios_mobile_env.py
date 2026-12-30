# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TESTS = Path(__file__).resolve().parent


@unittest.skipUnless(sys.platform == "darwin", "Darwin iOS console pattern")
class MobileEnv(unittest.TestCase):
    def test_file_launch_defaults_and_fixed_diagnostic_sink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ios = TESTS.parent / "packaging/ios"
            fixture = root / "mobile-env"
            subprocess.run(["cc", "-std=gnu11", "-DG3_MOBILE_TEST", "-Wall", "-Wextra", "-Werror",
                            "-I", ios, TESTS / "ios_mobile_env.c", ios / "MobileEnv.c",
                            ios / "MobileLog.c", "-o", fixture], check=True)
            doc = root / "Documents"
            doc.mkdir()
            opt = doc / "env.txt"
            base = {k: v for k, v in os.environ.items() if not k.startswith("G3_") and k not in ("DM_NVN_ENC_THREAD", "GOW3_NO_MSAA")}

            def run(expected, origin=None, recorder=1, writer=-1, snapshot=-1, texture_storage="unset", pso_archive=0, pso_manifest=0, readback_probe=0, color=1, output=1, fills=1, particles=1, particle_depth=1, shadow_pass=0, mesh_color=0, exposure=1, reuse=1, single=0, uniform=-1, choice=None, **overrides):
                args = [fixture, doc] + ([] if choice is None else [str(choice)])
                result = subprocess.run(args, env=base | overrides, capture_output=True,
                                        text=True, timeout=3, check=True)
                self.assertEqual(result.stdout.strip(), f"{expected} recorder={recorder} writer={writer} snapshot={snapshot} texture_storage={texture_storage} pso_archive={pso_archive} pso_manifest={pso_manifest} readback_probe={readback_probe} color={color} output={output} fills={fills} particles={particles} particle_depth={particle_depth} shadow_pass={shadow_pass} mesh_color={mesh_color} exposure={exposure} reuse={reuse} single={single} uniform={uniform}")
                log = (doc / "log.txt").read_text()
                if origin:
                    self.assertIn(f"Metal 4 replay diagnostics enabled ({origin})", log)
                    self.assertIn("GNM worker CPU 3.50 ms/job over last 60 submissions", log)
                    self.assertIn("target=1.0/60.00", log)
                    self.assertIn("wait-tail", log)
                else:
                    self.assertEqual(log, "")
                for suppressed in ("forged", "/private", "spoof", "test-token", "secret-value"):
                    self.assertNotIn(suppressed, log)

            off = "source=0 stats=0 waits=0 barriers=0 trace=0 arbitrary=0"
            run(off)
            opt.write_text("G3_UNIFORM_SNAPSHOTS=0\n")
            run(off, uniform=0)
            run(off, uniform=1, G3_UNIFORM_SNAPSHOTS="1")
            opt.write_text("G3_UNIFORM_SNAPSHOTS=01\n")
            run(off)
            opt.write_text("DM_NVN_ENC_THREAD=0\nG3_EOP_SNAPSHOT=0\nG3_MAC_WRITER_EXPERIMENT=0\n")
            run(off, recorder=0, writer=0, snapshot=0)
            run(off, writer=1, snapshot=0, DM_NVN_ENC_THREAD="1", G3_MAC_WRITER_EXPERIMENT="1")
            opt.write_text("GOW3_NO_MSAA=1\nG3_COMMON_COLOR_LOAD=0\nG3_STRICT_BARRIERS=0\n")
            run(off, color=0, single=1)
            run(off, G3_COMMON_COLOR_LOAD="1", GOW3_NO_MSAA="0")
            run(off, G3_COMMON_COLOR_LOAD="garbage", GOW3_NO_MSAA="garbage")
            opt.write_text("G3_OUTPUT_PASS=0\n")
            run(off, output=0)
            run(off, G3_OUTPUT_PASS="1")
            opt.write_text("G3_FILL_PAIR=0\n")
            run(off, fills=0)
            run(off, G3_FILL_PAIR="1")
            opt.write_text("G3_PARTICLE_PASS=0\n")
            run(off, particles=0)
            run(off, G3_PARTICLE_PASS="1")
            opt.write_text("G3_PARTICLE_DEPTH=0\n")
            run(off, particle_depth=0)
            run(off, G3_PARTICLE_DEPTH="1")
            opt.write_text("G3_SHADOW_PASS=1\n")
            run(off, shadow_pass=1)
            run(off, G3_SHADOW_PASS="0")
            opt.write_text("G3_MESH_COLOR=1\n")
            run(off, mesh_color=1)
            run(off, G3_MESH_COLOR="0")
            opt.write_text("G3_EXPOSURE_TAIL=0\n")
            run(off, exposure=0)
            run(off, G3_EXPOSURE_TAIL="1")
            opt.write_text("G3_EXPOSURE_REUSE=0\n")
            run(off, reuse=0)
            run(off, G3_EXPOSURE_REUSE="1")
            opt.write_text("G3_PRIVATE_GPU_SURFACES=1\n")
            run(off, texture_storage="1")
            run(off, texture_storage="0", G3_PRIVATE_GPU_SURFACES="0")
            opt.write_text("G3_PRIVATE_GPU_SURFACES=0\n")
            run(off, texture_storage="0")
            opt.write_text("G3_RENDER_READBACK_PROBE=1\nG3_PSO_ARCHIVE=1\n")
            run(off, pso_archive=1, readback_probe=1)
            run(off, G3_PSO_ARCHIVE="0", G3_RENDER_READBACK_PROBE="0")
            opt.write_text("G3_PSO_ARCHIVE=1\n")
            run(off, pso_archive=1)
            run(off, G3_PSO_ARCHIVE="0")
            opt.write_text("G3_PSO_ARCHIVE=0\nG3_PSO_MANIFEST=1\n")
            run(off, pso_manifest=1)
            run(off, G3_PSO_MANIFEST="0")
            opt.write_text("G3_PSO_ARCHIVE=0\nG3_PSO_MANIFEST=0\n")
            run(off, pso_manifest=1, G3_PSO_MANIFEST="1")
            run(off)
            run(off, pso_archive=1, G3_PSO_ARCHIVE="1")
            opt.write_text("DM_NVN_ENC_THREAD=bogus\nG3_PRIVATE_GPU_SURFACES=01\n"
                           "G3_PSO_ARCHIVE=yes\nG3_MAC_PSO_ARCHIVE=1\n")
            run(off)
            opt.write_bytes(b" # comment\r\n unknown=yes\r G3_METAL_STATS=1 \r\n"
                            b"G3_METAL_STATS=0\nG3_STRICT_WAITS=1\n"
                            b"G3_STRICT_BARRIERS=1 # no inline comment\nG3_STRICT_BARRIERS=1\n"
                            b"G3_GNM_TRACE=1\nG3_TEST_SECRET=secret-value\n")
            run("source=1 stats=1 waits=1 barriers=1 trace=0 arbitrary=0", "Documents/env.txt")
            run("source=0 stats=0 waits=0 barriers=1 trace=0 arbitrary=0",
                G3_METAL_STATS="0", G3_STRICT_WAITS="0")
            run("source=2 stats=1 waits=1 barriers=1 trace=0 arbitrary=0", "launch environment",
                G3_METAL_STATS="1")
            opt.write_text("G3_METAL_STATS=1\nG3_STRICT_WAITS=1\n")
            run("source=1 stats=0 waits=1 barriers=0 trace=0 arbitrary=0", choice=0)
            run("source=2 stats=0 waits=1 barriers=0 trace=0 arbitrary=0", choice=0, G3_METAL_STATS="1")
            opt.write_text("G3_METAL_STATS=0\nG3_STRICT_WAITS=1\n")
            original = opt.read_bytes()
            run("source=0 stats=1 waits=1 barriers=0 trace=0 arbitrary=0", "graphics settings", choice=1,
                G3_METAL_STATS="0")
            self.assertEqual(opt.read_bytes(), original)
            opt.write_bytes(b"G3_METAL_STATS=1\n" + b"#" * 4079)  # exactly 4096 bytes
            self.assertEqual(opt.stat().st_size, 4096)
            run("source=1 stats=1 waits=0 barriers=0 trace=0 arbitrary=0", "Documents/env.txt")
            opt.write_bytes(opt.read_bytes() + b"x")
            run(off)
            opt.write_bytes(b"G3_METAL_STATS=1\n\0")
            run(off)
            opt.unlink()
            external = root / "external"
            external.write_text("G3_METAL_STATS=1\n")
            os.symlink(external, opt)
            run(off)
            opt.unlink()
            os.link(external, opt)
            run(off)
            opt.unlink()
            os.mkfifo(opt)
            run(off)
