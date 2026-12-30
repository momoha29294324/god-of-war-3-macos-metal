# SPDX-License-Identifier: GPL-2.0-or-later
"""Small synthetic receipts. No game assets or Metal device needed."""
import hashlib
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest

import mac_battle as battle


def recording(mode=None):
    yield "fixed anchor=3000 start=675 stride=30 count=2 groups=2"
    for job, variants in [(3675, 5), (3705, 0)]:
        yield f"VideoOut guest-eop job={job} accepted={job} slot=1 writerSlot=1 directMatch=1"
        yield f"fixed frame={job} commands=12 buffers=2 passes=3 draws=5 dispatches=1 writes=4"
        order = {"verify": "AA"*5, "isolate": "RA"*5, None: "ABABBABAAB"}[mode]
        if mode:
            variants = 0
        for i, arm in enumerate(order):
            if arm == "R":
                yield f"fixed raw={job} index={i} repeat={int(i > 0)} live=3"
                continue
            time = 77 if i < 2 else (9 if variants and arm == "B" else 10)
            yield f"fixed sample={job} index={i} arm={arm} variants={variants} ms={time}.000000 equal=921600"
        yield f"fixed end={job} sceneBindings=1"


class FixedReplay(unittest.TestCase):
    def test_prelude_uses_guest_commands_even_when_host_pass_count_changes(self):
        for low, high in ((31688, 40380), (31824, 40244)):
            control = battle.FixedController(None)
            control.stage, control.skip, control.frame = 4, 2200, 3100
            control.feed(f"GNM submit 3101 dcb=7 bytes={high}")
            control.feed("Metal 4 replay at 3120 (60 outputs): GPU 4.1 ms, worker wait 1.2 ms, 23.0 passes, 3.0 commits")
            self.assertIsNone(control.action())
            control.feed(f"GNM submit 3102 dcb=7 bytes={low}")
            self.assertIsNone(control.action())
            control.frame = 3498
            control.feed(f"GNM submit 3500 dcb=7 bytes={high}")
            self.assertEqual(control.action(), (3586, ["8000", 3, 128, 128], "prelude"))

    def test_post_coverage(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "coverage"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-I", root / "packaging/ios",
                            root / "tests/post_coverage.c", "-o", exe], check=True)
            subprocess.run([exe], check=True)

    def test_grade_requires_matched_copy_pixels_and_scene(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed grade={job} copies={n} bytes={n*3686400} colorViews=3")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        result = battle.fixed_receipt(lines, window, "grade")
        self.assertEqual(result["active"]["frames"], 1)
        self.assertEqual(result["frames"][0]["attachment_bytes"], 3686400)
        for old, new in (("copies=1", "copies=0"), ("bytes=3686400", "bytes=0"),
                         ("colorViews=3", "colorViews=2"), ("variants=1", "variants=0"),
                         ("sceneBindings=1", "sceneBindings=0")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "grade")

    def test_interleaved_quad_draws_and_plane_counts(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed quads={job} joins={2*n} bytes={n*19353600} colorViews=3 draws={4*n} dual={n}")
            lines.append(line.replace("variants=5", "variants=2"))
        window = [675, 30, 2, 2]
        result = battle.fixed_receipt(lines, window, "quads")
        self.assertEqual(result["frames"][0]["quads"], 4)
        self.assertEqual(result["frames"][0]["dual"], 1)
        for old, new in (("bytes=19353600", "bytes=14745600"), ("draws=4", "draws=1"),
                         ("draws=4", "draws=6"), ("dual=1", "dual=0"), ("draws=0 dual=0", "draws=1 dual=0")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "quads")

    def test_mesh_checks_all_stored_planes_and_visibility_counts(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed mesh={job} passes={n*2} bytes={n*240} colorViews=3 draws={n*4} "
                             f"fields={n*8} depth={n*32} color={n*16} stencil={n*32} queries={n*2}")
            lines.append(line.replace("variants=5", "variants=2"))
        window = [675, 30, 2, 2]
        result = battle.fixed_receipt(lines, window, "mesh")
        self.assertEqual(result["frames"][0]["queries"], 2)
        self.assertEqual(result["frames"][0]["fields"], 8)
        diagnostic = "\n".join(lines).replace("fixed mesh=", "fixed mesh-lod0=")
        self.assertEqual(battle.fixed_receipt(diagnostic.splitlines(), window, "mesh-lod0"), result)
        depth_only = diagnostic.replace("color=16", "color=0").replace("bytes=240", "bytes=176")
        with self.assertRaisesRegex(ValueError, "no mesh color"):
            battle.fixed_receipt(depth_only.splitlines(), window, "mesh-lod0")
        for old, new in (("queries=2", "queries=1"), ("stencil=32", "stencil=0"), ("bytes=240", "bytes=224"),
                         ("draws=4", "draws=1"), ("fields=8", "fields=3"), ("fields=8", "fields=45"),
                         ("depth=32", "depth=31"), ("color=16", "color=0"), ("fields=0", "fields=1")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "mesh")

    def test_shadow_pass_compares_each_depth_and_stencil_before_reuse(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = 2 if job == "3675" else 0
                lines.append(f"fixed shadow-pass={job} joins={n} bytes={n*2048*2048*5} colorViews=3")
            lines.append(line.replace("variants=5", "variants=2"))
        window = [675, 30, 2, 2]
        receipt = battle.fixed_receipt(lines, window, "shadow-pass")
        self.assertEqual(receipt["frames"][0]["attachment_bytes"], 41943040)
        for old, new in (("41943040", "33554432"), ("joins=2", "joins=1"), ("passes=3", "passes=1"),
                         ("draws=5", "draws=3"), ("colorViews=3", "colorViews=2")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "shadow-pass")

    def test_quad_pass_needs_a_real_split_and_all_planes(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed quad-pass={job} joins={2*n} bytes={n*19353600} colorViews=3 dual={n}")
            lines.append(line.replace("variants=5", "variants=2"))
        window = [675, 30, 2, 2]
        receipt = battle.fixed_receipt(lines, window, "quad-pass")
        self.assertEqual(receipt["frames"][0]["dual"], 1)
        for old, new in (("dual=1", "dual=3"), ("19353600", "14745600"), ("joins=2", "joins=0")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "quad-pass")

    def test_overlay_counts_whole_passes_and_ordered_switches(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed overlay={job} joins={n} bytes={n*11980800} colorViews=3 single={2*n} dual={n}")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        text = "\n".join(lines)
        receipt = battle.fixed_receipt(lines, window, "overlay")
        prefix = text.replace("fixed overlay=", "fixed overlay-prefix=").splitlines()
        self.assertEqual(receipt["frames"], battle.fixed_receipt(prefix, window, "overlay-prefix")["frames"])
        with self.assertRaises(ValueError):
            battle.fixed_receipt(lines, window, "overlay-prefix")
        self.assertEqual(receipt["active"]["frames"], 1)
        self.assertEqual(receipt["frames"][0]["single"], 2)
        self.assertEqual(receipt["frames"][0]["dual"], 1)
        for old, new in (("bytes=11980800", "bytes=11059200"), ("draws=5", "draws=3"),
                         ("single=2", "single=0"), ("dual=1", "dual=0"), ("dual=1", "dual=3"),
                         ("single=0 dual=0", "single=1 dual=1"), ("colorViews=3", "colorViews=2")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                battle.fixed_receipt(text.replace(old, new, 1).splitlines(), window, "overlay")

    def test_particle_depth_includes_stencil_and_requires_three_draws(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed particle-depth={job} joins={n} bytes={n*2995200} colorViews=3")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        r = battle.fixed_receipt(lines, window, "particle-depth")
        self.assertEqual(r["active"]["frames"], 1)
        for old, new in (("bytes=2995200", "bytes=2764800"), ("draws=5", "draws=2"),
                         ("joins=1", "joins=0"), ("colorViews=3", "colorViews=2")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "particle-depth")

    def test_particles_require_draws_and_both_colors_and_depth(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed particles={job} joins={n} bytes={n*2764800} colorViews=3 indexed={n} dual={n}")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        receipt = battle.fixed_receipt(lines, window, "particles")
        self.assertEqual([f["dual"] for f in receipt["frames"]], [1, 0])
        self.assertEqual(receipt["particle_passes"]["dual"]["frames"], 1)
        self.assertIsNone(receipt["particle_passes"]["fills_only"])
        both = "\n".join(lines).replace("dual=1", "dual=0").replace("variants=0", "variants=1")
        both = both.replace("joins=0 bytes=0", "joins=1 bytes=2764800")
        groups = battle.fixed_receipt(both.splitlines(), window, "particles")["particle_passes"]
        self.assertEqual(groups["single_only"]["frames"], 1)
        self.assertEqual(groups["fills_only"]["frames"], 1)
        self.assertIsNone(groups["dual"])
        for old, new in (("bytes=2764800", "bytes=1843200"), ("draws=5", "draws=2"),
                         ("indexed=1", "indexed=0"), ("indexed=1 dual=1", "indexed=0 dual=0"),
                         ("dual=0", "dual=1"), ("colorViews=3", "colorViews=2")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "particles")

    def test_fills_compare_both_targets(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed fills={job} joins={n} bytes={n*1843200} colorViews=3")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        self.assertEqual(battle.fixed_receipt(lines, window, "fills")["active"]["frames"], 1)
        for old, new in (("draws=5", "draws=1"),
                         ("joins=1", "joins=0"), ("bytes=1843200", "bytes=921600"), ("colorViews=3", "colorViews=1")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "fills")

    def test_exposure_requires_both_reductions_and_all_73_texels(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed exposure={job} joins={n} bytes={n*292} colorViews=3")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        self.assertEqual(battle.fixed_receipt(lines, window, "exposure")["active"]["frames"], 1)
        for old, new in (("passes=3", "passes=1"), ("draws=5", "draws=1"),
                         ("joins=1", "joins=0"), ("bytes=292", "bytes=288"), ("colorViews=3", "colorViews=1")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "exposure")

    def test_joined_output_requires_two_real_submissions(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed output={job} joins={n} bytes={n*3686400} colorViews=3")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        self.assertEqual(battle.fixed_receipt(lines, window, "output")["active"]["frames"], 1)
        for old, new in (("buffers=2", "buffers=1"), ("passes=3", "passes=1"), ("draws=5", "draws=1"),
                         ("joins=1", "joins=0"), ("bytes=3686400", "bytes=0"), ("colorViews=3", "colorViews=1")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "output")

    def test_direct_depth_checks_resolve_and_both_posts(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                n = int(job == "3675")
                lines.append(f"fixed depth={job} resolves={n} motion={n} linear={n} bytes={n*10368000} colorViews=3")
            lines.append(line.replace("variants=5", "variants=2"))
        window = [675, 30, 2, 2]
        result = battle.fixed_receipt(lines, window, "depth")
        self.assertEqual(result["active"]["frames"], 1)
        self.assertEqual(result["frames"][0]["attachment_bytes"], 10368000)
        self.assertEqual(result["frames"][1]["resolves"], 0)
        control = [line.replace("arm=B", "arm=A") for line in lines]
        aa = battle.fixed_receipt(control, window, "depth-aa")
        self.assertEqual(aa["verified_pixels"], 20*921600)
        self.assertNotIn("all_frames", aa)
        with self.assertRaises(ValueError):
            battle.fixed_receipt(lines, window, "depth-aa")
        with self.assertRaises(ValueError):
            battle.fixed_receipt(control, window, "depth")
        for old, new in [("depth=3675", "depth=3705"), ("variants=2", "variants=1"),
                         ("colorViews=3", "colorViews=2"),
                         ("resolves=1", "resolves=0"), ("resolves=1", "resolves=2"),
                         ("bytes=10368000", "bytes=2073600"), ("motion=1", "motion=0"),
                         ("linear=1", "linear=0"), ("sceneBindings=1", "sceneBindings=0")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "depth")

    def test_motion_checks_all_three_planes(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                job = line.split()[1].split("=")[1]
                joins = int(job == "3675")
                lines.append(f"fixed motion={job} joins={joins} bytes={joins*640*360*9} inputs=0,{joins},0")
            lines.append(line.replace("variants=5", "variants=1"))
        window = [675, 30, 2, 2]
        result = battle.fixed_receipt(lines, window, "motion")
        self.assertEqual(result["active"]["frames"], 1)
        self.assertEqual(result["frames"][0]["attachment_bytes"], 2073600)
        self.assertEqual(result["frames"][0]["motion_inputs"], [0, 1, 0])
        self.assertEqual(result["control"]["frames"], 1)
        for old, new in [("motion=3675", "motion=3705"), ("variants=1", "variants=0"),
                         ("joins=1", "joins=0"), ("bytes=2073600", "bytes=1843200"),
                         ("inputs=0,1,0", "inputs=1,1,0"),
                         ("sceneBindings=1", "sceneBindings=0"), ("draws=5", "draws=1")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "motion")

    def test_load_change_receipts(self):
        lines = []
        for line in recording():
            if line.startswith("fixed end="):
                lines.append(line.split()[1].replace("end=", "fixed loads=") + " fill=1 motion=0 depth=1 output=1 composite=0 rays=0 filters=0 checked=100")
            lines.append(line.replace("variants=5", "variants=3").replace("variants=0", "variants=3"))
        window = [675, 30, 2, 2]
        result = battle.fixed_receipt(lines, window, "loads")
        self.assertEqual(result["active"]["frames"], 2)
        self.assertEqual(result["frames"][0]["loads"]["depth"], 1)
        movie = [line.replace("variants=3", "variants=0").replace("sceneBindings=1", "sceneBindings=0")
                 .replace("fill=1", "fill=0").replace("depth=1", "depth=0").replace("output=1", "output=0")
                 .replace("checked=100", "checked=0") if "3705" in line else line for line in lines]
        mixed = battle.fixed_receipt(movie, window, "loads")
        self.assertEqual(mixed["frames"][1]["scene_bindings"], 0)
        self.assertEqual(mixed["control"]["frames"], 1)
        with self.assertRaises(ValueError):
            battle.fixed_receipt([line.replace("sceneBindings=1", "sceneBindings=0") for line in lines], window, "loads")
        with self.assertRaises(ValueError):
            battle.fixed_receipt([line.replace("equal=921600", "equal=921599") if "3705" in line else line
                                  for line in movie], window, "loads")
        for old, new in [("motion=0", "motion=1"), ("variants=3", "variants=2"), ("passes=3", "passes=2"),
                         ("checked=100", "checked=0"), ("output=1", "output=0"), ("loads=3675", "loads=3705")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                battle.fixed_receipt("\n".join(lines).replace(old, new, 1).splitlines(), window, "loads")

    def test_order_controls_and_excluded_warmups(self):
        r = battle.fixed_receipt(recording(), [675, 30, 2, 2])
        self.assertEqual(r["verified_pixels"], 20 * 921600)
        self.assertEqual(r["active"]["timed_per_arm"], 4)
        self.assertEqual(r["active"]["time_reduction_pct"], 10)
        self.assertAlmostEqual(r["active"]["gpu_rate_delta_pct"], 100/9)
        self.assertEqual(r["control"]["saved_ms"], 0)
        self.assertEqual(r["all_frames"]["saved_ms"], 0.5)
        self.assertEqual(r["all_frames"]["faster_frames"], 1)

    def test_only_raw_repeats_can_differ(self):
        window = [675, 30, 2, 2]
        r = battle.fixed_receipt(recording("isolate"), window, "isolate")
        self.assertEqual(r["verified_pixels"], 10 * 921600)
        self.assertEqual((r["raw_repeats"], r["changed_repeats"], r["changed_pixels"]), (8, 8, 8))
        a = battle.fixed_receipt(recording("verify"), window, "verify")
        self.assertEqual(a["verified_pixels"], 20 * 921600)
        for old, new in [("sceneBindings=1", "sceneBindings=0"), ("repeat=0", "repeat=1"), ("variants=0", "variants=5"),
                         ("live=3", "live=921601"), ("equal=921600", "equal=921599")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                lines = "\n".join(recording("isolate")).replace(old, new, 1)
                battle.fixed_receipt(lines.splitlines(), window, "isolate")
        with self.assertRaises(ValueError):
            battle.fixed_receipt(recording("isolate"), window)
        with self.assertRaises(ValueError):
            battle.fixed_receipt(recording(), window, "verify")

    def test_reject_partial_frames_instead_of_cherry_picking(self):
        rows = list(recording())
        bad = [rows[:-1], rows + rows[-1:], rows[1:], rows[:2] + rows[1:],
               rows[:6] + rows[7:], rows + ["fixed mismatch"]]
        for old, new in [("directMatch=1", "directMatch=0"), ("variants=5", "variants=4"),
                         ("equal=921600", "equal=921599"), ("arm=B", "arm=A"),
                         ("ms=10.", "ms=0."), ("buffers=2", "buffers=0"),
                         ("index=7", "index=8"), ("frame=3675", "frame=3674")]:
            bad.append("\n".join(rows).replace(old, new, 1).splitlines())
        for i, lines in enumerate(bad):
            with self.subTest(case=i), self.assertRaises(ValueError):
                battle.fixed_receipt(lines, [675, 30, 2, 2])

    def test_pair_identity_and_isolation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / "test"
            binary.write_bytes(b"G3_FIXED_REPLAY")
            a, b = root/"a", root/"b"
            for f in a, b:
                f.write_bytes(f.name.encode())
                pins = dict(native=b"n", programs=b"p", functions=123, display=b"d", library=f.name,
                            shader_image_sha256=hashlib.sha256(f.read_bytes()).digest())
                f.with_suffix(".plist").write_bytes(plistlib.dumps(pins))
            args = (binary, a, a.with_suffix(".plist"), [b, b.with_suffix(".plist")], [675, 30, 2, 2])
            env = battle.fixed_environment(*args)
            self.assertEqual(env["G3_FIXED_REPLAY"], "675:30:2:2")
            self.assertEqual(env["DM_NVN_SUB_MERGE"], "0")
            self.assertNotIn("DM_NVN_GPUPROF", env)
            b.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                battle.fixed_environment(*args)
            pins["native"] = b"different"
            b.with_suffix(".plist").write_bytes(plistlib.dumps(pins))
            with self.assertRaisesRegex(ValueError, "native"):
                battle.fixed_environment(*args)
