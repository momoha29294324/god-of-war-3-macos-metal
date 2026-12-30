"""Compile and exercise the isolated native Metal 4 pipeline cache."""
from pathlib import Path
import fcntl
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "packaging/ios/MetalPipelines.m"
MOBILE_ENV = ROOT / "packaging/ios/MobileEnv.c"
ARCHIVE = ROOT / "packaging/ios/MetalArchive.m"
HEADER_DIR = ROOT / "packaging/ios"
HARNESS = ROOT / "tests/ios_pipelines.m"
SHADER = """\
#include <metal_stdlib>
using namespace metal;
struct VertexIn { float4 position [[attribute(0)]]; };
vertex float4 g3_test_vertex(VertexIn v [[stage_in]]) { return v.position; }
fragment float4 g3_test_fragment() { return float4(0.2, 0.4, 0.6, 1.0); }
fragment float4 g3_test_other() { return float4(0.6, 0.4, 0.2, 1.0); }
kernel void g3_live(device uint *out [[buffer(0)]], uint id [[thread_position_in_grid]]) {
    out[id] = id + 7;
}
kernel void g3_test_compute(device uint *out [[buffer(0)]], uint id [[thread_position_in_grid]]) {
    out[id] = id + 7;
}
"""


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("xcrun"), "requires Xcode")
class MetalPipelineCache(unittest.TestCase):
    def run_command(self, *args, env=None):
        result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_ios_arm64_sdk_build(self):
        with tempfile.TemporaryDirectory() as folder:
            for mode in (('-DG3_TRANSLATOR_ID="' + 'a'*64 + '"',), ("-DG3_IOS_FIRST_BATTLE=1",)):
                for source in (SOURCE, ARCHIVE, MOBILE_ENV):
                    self.run_command(
                        "xcrun", "--sdk", "iphoneos", "clang", "-fobjc-arc", "-fblocks",
                        "-Wall", "-Wextra", "-Werror", "-arch", "arm64", "-miphoneos-version-min=26.0",
                        "-DGOW3_IOS_PLAY=1", *mode, "-c", str(source), "-o", str(Path(folder) / (source.stem + ".o")),
                    )

    def test_shared_archive_policy_build_modes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            source = path / "policy.c"
            source.write_text('#include "PsoArchivePolicy.h"\n#include <stdio.h>\n'
                              'int main(void) { puts(g3PsoArchiveRequested() ? "on" : "off"); '
                              'puts(g3PsoManifestRequested() ? "on" : "off"); }\n')
            for mode, default in (((), "off"), (("-DGOW3_IOS_PLAY=1",), "on"),
                                  (("-DGOW3_IOS_PLAY=1", "-DG3_IOS_FIRST_BATTLE=1"), "off")):
                app = path / "policy"
                self.run_command("xcrun", "--sdk", "macosx", "clang", "-Wall", "-Wextra", "-Werror",
                                 "-I", str(HEADER_DIR), *mode, str(source), "-o", str(app))
                for choice, benchmark, expected in ((None, None, default), (None, "1", "off"),
                                                      ("0", None, "off"), ("0", "1", "off"),
                                                      ("1", None, "on"), ("1", "1", "on"),
                                                      ("yes", None, "off"), ("", None, "off")):
                    env = {k: v for k, v in os.environ.items()
                           if k not in ("G3_PSO_ARCHIVE", "G3_PSO_MANIFEST", "G3_BENCH_NO_AUTO_CAPTURE")}
                    if benchmark is not None:
                        env["G3_BENCH_NO_AUTO_CAPTURE"] = benchmark
                    for key in ("G3_PSO_ARCHIVE", "G3_PSO_MANIFEST"):
                        selected = dict(env)
                        if choice is not None:
                            selected[key] = choice
                        default_now = "off" if benchmark is not None else default
                        pair = (expected, default_now) if key.endswith("ARCHIVE") else (default_now, expected)
                        self.assertEqual(self.run_command(str(app), env=selected).stdout.splitlines(), list(pair))


    @unittest.skipUnless(platform.machine() == "arm64", "requires native Apple Silicon")
    def test_macos_split_archive_cold_warm_corrupt(self):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder)
            shader=base/"fixture.metal"; shader.write_text(SHADER)
            air,lib,app=base/"fixture.air",base/"fixture.metallib",base/"fixture"
            self.run_command("xcrun","-sdk","macosx","metal","-std=metal4.0","-c",str(shader),"-o",str(air))
            self.run_command("xcrun","-sdk","macosx","metallib",str(air),"-o",str(lib))
            self.run_command("xcrun","--sdk","macosx","clang","-fobjc-arc","-fblocks",
                             "-Wall","-Wextra","-Werror","-arch","arm64","-mmacosx-version-min=26.0",
                             "-DGOW3_IOS_PLAY=1","-DG3_TEST_STARTUP_WARMUP=1","-DG3_PLAY_ASPECT=1","-I",str(HEADER_DIR),
                             str(HARNESS),str(SOURCE),str(ARCHIVE),
                             "-framework","Foundation","-framework","Metal","-o",str(app))
            # Only complete, app-scoped GPU compiler folders and verified
            # driver pairs are disposable. No test touches a system cache.
            gpu = base / "gpu"
            scratch = gpu / "com.apple.gpuarchiver"
            old, linked, shared = (scratch / ("gpuarchiver-" + name) for name in ("12ab34", "00ff00", "ffee00"))
            external = base / "unrelated"
            external.write_bytes(b"outside")
            for directory in (old, linked, shared):
                (directory / "descriptor").mkdir(parents=True)
                for name in ("PersistentState", "PersistentState-lock", "descriptor/example.airp"):
                    (directory / name).write_bytes(b"fixture")
            (linked / "link").symlink_to(external)
            (shared / "hard").hardlink_to(external)
            (scratch / "gpuarchiver-000111").symlink_to(old, target_is_directory=True)
            driver = gpu / "com.apple.metal"
            for parent, label in ((driver, "functions"), (driver / "32024", "libraries"),
                                  (driver / "16777235_402", "functions"), (driver / "unrelated", "functions")):
                parent.mkdir()
                for ext in ("data", "list"):
                    (parent / (label + "." + ext)).write_bytes(b"fixture")
            for expected in ("work=1 pairs=3", "work=0 pairs=0"):
                result = self.run_command(str(app), str(lib), str(gpu), "maintenance")
                self.assertEqual(result.stdout.strip(), expected)
            self.assertFalse(old.exists())
            self.assertTrue((linked / "PersistentState").is_file() and (shared / "PersistentState").is_file())
            self.assertTrue((scratch / "gpuarchiver-000111").is_symlink())
            self.assertEqual(external.read_bytes(), b"outside")
            self.assertTrue((driver / "unrelated/functions.list").is_file())
            cache=base/"isolated"
            expected={"split-cold":"archived=2 persisted=1","split-warm":"archived=0 persisted=0",
                      "split-corrupt":"archived=2 persisted=1"}
            for mode,prefix in expected.items():
                if mode=="split-corrupt":
                    archive,=list((cache/"Documents/shader-cache/pso_archive").glob("*.mtl4a"))
                    archive.write_bytes(b"damaged fixture bytes under original receipt")
                env={**os.environ,"MTL_DEBUG_LAYER":"1"}
                result=subprocess.run([app,lib,cache,mode],capture_output=True,text=True,timeout=30,env=env)
                if result.returncode==77: self.skipTest("Metal 4 GPU unavailable")
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn(prefix+" exact-reimports=2 no-stage1-residency live-count=2",result.stdout)
                print(result.stdout.strip())
            self.assertEqual((cache/"split-cold.gpu").read_bytes(),(cache/"split-warm.gpu").read_bytes())
            self.assertEqual((cache/"split-cold.gpu").read_bytes(),(cache/"split-corrupt.gpu").read_bytes())
            self.run_command(str(app), str(lib), str(base / "paused"), "paused-writer", env=env)
            result = self.run_command(str(app), str(lib), str(base / "progress"), "startup-progress", env=env)
            self.assertIn("coalesces at 50 ms and waits for publication", result.stdout)
            large = base / "large-archive"
            generations = []
            for phase in ("large-cold", "large-warm", "large-warm"):
                result = self.run_command(str(app), str(lib), str(large), phase,
                                          env={**env, "G3_PSO_ARCHIVE": "1", "G3_PSO_MANIFEST": "1"})
                print(result.stdout.strip())
                generations.append(len(list(large.rglob("*.mtl4a"))))
            self.assertGreater(generations[0], 96)
            self.assertEqual(generations[0], generations[1])
            self.assertEqual(generations[1], generations[2])
            env = {**env, "G3_PSO_ARCHIVE": "1", "G3_PSO_MANIFEST": "1"}
            for phase in ("overflow-cold", "overflow-warm"):
                result = self.run_command(str(app), str(lib), str(base / "overflow"), phase, env=env)
                print(result.stdout.strip())
            campaign = base / "campaign"
            self.run_command(str(app), str(lib), str(base / "spartan"), "spartan",
                             env=env)
            self.run_command(str(app), str(lib), str(base / "samples"), "samples",
                             env=env)
            self.run_command(str(app), str(lib), str(campaign), "campaign",
                             env={**env, "G3_PSO_CAPTURE_SEED": "1"})
            for name in ("pso_user.tsv", "pso_seed_capture.tsv"):
                manifest, = campaign.rglob(name)
                rows = [json.loads(line[2:]) for line in manifest.read_text().splitlines()[1:]]
                self.assertEqual(len(rows), 552)
                self.assertEqual([r[0] for r in rows[:2]], ["real", "tail"])
                self.assertEqual(set(r[0] for r in rows), {"real", "tail"})
            # Lose just the 44-key tail. All other verified batches must
            # survive, including the 96 sparse captures from ordinary draws.
            index, = large.rglob("pipeline-index.plist")
            original = plistlib.loads(index.read_bytes())
            tail, = (name for name, row in original.items() if len(row["keys"]) == 44)
            archive, = large.rglob(tail)
            archive.unlink()
            self.run_command(str(app), str(lib), str(large), "large-repair", env=env)
            updated = plistlib.loads(index.read_bytes())
            self.assertEqual(set(original) - set(updated), {tail})
            self.assertEqual(len(set(updated) - set(original)), 1)
            # Losing private routing metadata cannot invalidate verified archives.
            index.write_bytes(b"truncated directory")
            self.run_command(str(app), str(lib), str(large), "large-recover", env=env)
            self.run_command(str(app), str(lib), str(large), "large-warm", env=env)
            embedded = base / "embedded"
            embedded.mkdir()
            shader.write_text("#include <metal_stdlib>\nusing namespace metal;\n"
                              "fragment float4 g3_live() { return float4(0.2, 0.4, 0.6, 1.0); }")
            self.run_command("xcrun","-sdk","macosx","metal","-std=metal4.0","-c",str(shader),"-o",str(air))
            self.run_command("xcrun","-sdk","macosx","metallib",str(air),"-o",str(embedded/"fragment.metallib"))
            for phase in ("embedded-cold", "embedded-seed", "embedded-warm", "embedded-damaged"):
                self.run_command(str(app), str(lib), str(embedded), phase,
                                 env={**env, "G3_PSO_CAPTURE_SEED": "1" if phase == "embedded-cold" else "0"})
                if phase == "embedded-cold":
                    captured, = embedded.rglob("pso_seed_capture.tsv")
                    data = captured.read_bytes()
                    self.assertEqual(data.count(b'[3,"'), 2)
                    (embedded/"seed.tsv").write_bytes(data.replace(b"PSO-CAPTURE-1", b"PSO-SEED-1"))
            self.assertEqual((embedded/"embedded-cold.gpu").read_bytes(), (embedded/"embedded-seed.gpu").read_bytes())
            self.assertEqual((embedded/"embedded-cold.gpu").read_bytes(), (embedded/"embedded-warm.gpu").read_bytes())
            root=base/"stalled-writer"
            root.mkdir()
            stopped=self.run_command(str(app),str(lib),str(root),"split-cancel")
            self.assertIn("cancelled before capture without false completion",stopped.stdout)
            race=self.run_command(str(app),str(lib),str(base/"independent"),"split-writer-race")
            self.assertIn("live writes before release, prior manifest preserved, startup waited for archive",
                          race.stdout)
            print(race.stdout.strip())

    @unittest.skipUnless(platform.machine() == "arm64", "requires native Apple Silicon")
    def test_macos_checked_live_pipeline_identity(self):
        # One archive namespace throughout. A second process must restore the
        # same exact PSO, not quietly compile through the normal Metal compiler.
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            shader = temp / "fixture.metal"
            shader.write_text(SHADER)
            air, library = temp / "fixture.air", temp / "fixture.metallib"
            self.run_command("xcrun", "-sdk", "macosx", "metal", "-std=metal4.0", "-c",
                             str(shader), "-o", str(air))
            self.run_command("xcrun", "-sdk", "macosx", "metallib", str(air), "-o", str(library))
            app = temp / "checked-pipelines"
            def build(extra=()):
                self.run_command("xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-fblocks",
                    "-Wall", "-Wextra", "-Werror", "-arch", "arm64", "-mmacosx-version-min=26.0",
                    "-DGOW3_IOS_PLAY=1", '-DG3_TRANSLATOR_ID="' + 'a'*64 + '"', *extra,
                    "-I", str(HEADER_DIR), str(HARNESS), str(SOURCE), str(ARCHIVE),
                    "-framework", "Foundation", "-framework", "Metal", "-o", str(app))
            build()
            env = {**os.environ, "G3_PSO_ARCHIVE": "1", "G3_PSO_MANIFEST": "0", "MTL_DEBUG_LAYER": "1"}
            root = temp / "isolated"
            def one(phase, variant):
                outcome = subprocess.run(
                    [str(app), str(library), str(root), "checked-" + phase, str(variant)],
                    cwd=ROOT, capture_output=True, text=True, timeout=120,
                    env={**env, "G3_PSO_MANIFEST": "1"} if phase=="warm-prefetch" else env)
                if outcome.returncode == 77:
                    self.skipTest("Metal 4 GPU unavailable")
                self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
                return outcome.stdout

            companion_dir = root / "Caches/GOW3Metal4/live-variants-v1"
            cold0 = one("cold", 0)
            aliases = root / "Independent/GOW3Metal4/live-variants-v1"
            self.assertEqual(len(list(aliases.glob("*.g3v"))), 2)
            self.assertIn("hit=0 compiled=1", cold0)
            first_records = set(companion_dir.glob("*.g3v"))
            self.assertEqual(len(first_records), 1)
            # The same historical g3_live spelling cannot hit variant 0.
            cold1 = one("cold", 1)
            self.assertIn("hit=0 compiled=1", cold1)
            self.assertNotEqual(cold0.rsplit("entry=", 1)[1].strip(), cold1.rsplit("entry=", 1)[1].strip())
            self.assertEqual(len(list(companion_dir.glob("*.g3v"))), 2)
            # Relink different executable bytes with the same translator.
            prior = app.read_bytes()
            build(("-O2",))
            self.assertNotEqual(prior, app.read_bytes())
            for i in range(2):
                self.assertIn("hit=1 compiled=0", one("warm", i))
                self.assertEqual((root / f"checked-cold-{i}.gpu").read_bytes(),
                                 (root / f"checked-warm-{i}.gpu").read_bytes())
            self.assertNotEqual((root / "checked-warm-0.gpu").read_bytes(),
                                (root / "checked-warm-1.gpu").read_bytes())

            for i in range(2):
                proof = one("warm-prefetch", i)
                self.assertRegex(proof, r"hit=1 compiled=0")
                self.assertRegex(proof, r"beforeDemand=0")
                self.assertEqual((root / f"checked-cold-{i}.gpu").read_bytes(),
                                 (root / f"checked-warm-prefetch-{i}.gpu").read_bytes())

            # Invalidate record 0 by swapping in syntactically valid but wrong
            # variant bytes. The independent 1 record remains usable.
            first = next(iter(first_records))
            second, = set(companion_dir.glob("*.g3v")) - first_records
            first.write_bytes(second.read_bytes())
            one("corrupt", 0)
            self.assertEqual((root / "checked-warm-0.gpu").read_bytes(),
                             (root / "checked-corrupt-0.gpu").read_bytes())
            self.assertIn("hit=1 compiled=0", one("warm", 1))

    @unittest.skipUnless(platform.machine() == "arm64", "requires native Apple Silicon")
    def test_macos_arm64_pipeline_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            shader = temp / "fixture.metal"
            shader.write_text(SHADER)
            self.run_command("xcrun", "-sdk", "macosx", "metal", "-c", str(shader), "-o", str(temp / "fixture.air"))
            self.run_command("xcrun", "-sdk", "macosx", "metallib", str(temp / "fixture.air"), "-o", str(temp / "fixture.metallib"))
            self.run_command(
                "xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-fblocks",
                "-Wall", "-Wextra", "-Werror", "-arch", "arm64", "-mmacosx-version-min=26.0", "-DGOW3_IOS_PLAY=1",
                "-DG3_TEST_STARTUP_WARMUP=1", "-I", str(HEADER_DIR), str(HARNESS), str(SOURCE), str(ARCHIVE), "-framework", "Foundation",
                "-framework", "Metal", "-o", str(temp / "pipelines"),
            )
            result = subprocess.run(
                [str(temp / "pipelines"), str(temp / "fixture.metallib"), str(temp / "manifest.tsv")],
                cwd=ROOT, capture_output=True, text=True, timeout=120,
            )
            if result.returncode == 77:
                self.skipTest("Metal 4 GPU unavailable")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Metal 4 pipeline cache checks passed", result.stdout)

            seed_root = temp / "seed-manifest"
            seed_env = {**os.environ, "G3_PSO_ARCHIVE": "0", "G3_PSO_MANIFEST": "1",
                        "G3_PSO_CAPTURE_SEED": "1"}
            def seed_round(root, mode, env):
                return self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"),
                                        str(root), "seed-" + mode, env=env).stdout
            seed_round(seed_root, "capture", seed_env)
            folder = seed_root / "Caches/GOW3Metal4/mac-metal4-pso-v1/shader-cache"
            actual = (folder / "pso_seed_capture.tsv").read_bytes()
            self.assertTrue(actual.startswith(b"# GOW3-PSO-CAPTURE-1\t"+b"1"*64+b"\n"))
            self.assertEqual([line[:1] for line in actual.splitlines()[1:]], [b"R", b"C"])
            (seed_root / "captured.tsv").write_bytes(actual)
            seed_env.pop("G3_PSO_CAPTURE_SEED")
            diagnostics = {**seed_env, "G3_METAL_STATS": "1"}
            for name, extra in (("stats", {}), ("opt-out", {"G3_PSO_CAPTURE_SEED": "0"}),
                                ("benchmark", {"G3_BENCH_NO_AUTO_CAPTURE": "1"})):
                target = temp / name
                seed_round(target, "capture", {**diagnostics, **extra})
                cache = target / folder.relative_to(seed_root)
                self.assertFalse((cache / "pso_seed_capture.tsv").exists())
                capture = cache / "pso_diagnostic_capture.tsv"
                if name == "stats":
                    self.assertEqual(capture.read_bytes(), actual)
                else:
                    self.assertFalse(capture.exists())
            self.assertIn("startup done=2 total=2 failed=0",
                          seed_round(seed_root, "warm", seed_env))  # Dedupes seed/user.
            self.assertIn("startup done=2 total=2 failed=1",
                          seed_round(seed_root, "startup-fail", seed_env))
            self.assertIn("claimed owner waited for actual terminal failure 2/2",
                          seed_round(seed_root, "startup-claim", seed_env))
            self.assertIn("startup cancellation ends observation without false completion",
                          seed_round(seed_root, "startup-cancel", seed_env))
            self.assertIn("startup done=0 total=0 failed=0",
                          seed_round(seed_root, "startup-disabled",
                                     {**seed_env, "G3_PSO_MANIFEST": "0"}))
            original_pixels = (seed_root / "seed-capture.gpu").read_bytes()
            self.assertEqual(original_pixels, (seed_root / "seed-warm.gpu").read_bytes())
            old_user = (folder / "pso_user.tsv").read_bytes()
            for mode in ("user-stale", "user-malformed"):
                seed_round(seed_root, mode, seed_env)
                self.assertEqual(original_pixels, (seed_root / ("seed-" + mode + ".gpu")).read_bytes())
                self.assertEqual(old_user, (folder / "pso_user.tsv").read_bytes())
                self.assertEqual(actual, (folder / "pso_seed_capture.tsv").read_bytes())
            fresh = temp / "seed-only"
            fresh.mkdir()
            (fresh / "captured.tsv").write_bytes(actual)
            for mode in ("stale", "empty", "stage"):
                run = self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"),
                                       str(fresh), "seed-" + mode, env=seed_env)
                if mode == "stage":
                    self.assertIn("invalidSeed=1 invalidUser=0", run.stderr)
            seed_round(fresh, "warm", seed_env)  # Works without a user TSV.
            self.assertEqual((seed_root / "seed-capture.gpu").read_bytes(), (fresh / "seed-warm.gpu").read_bytes())
            # The two seed hits were demanded by the fixture, so retain both.
            self.assertEqual(len((fresh / "Caches/GOW3Metal4/mac-metal4-pso-v1/shader-cache/pso_user.tsv")
                                 .read_text().splitlines()), 3)

            archive = temp / "archive-test"
            outputs = {}
            for mode in ("seed", "append", "reload", "mismatch"):
                result = self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"), str(archive), mode)
                outputs[mode] = result.stdout
            self.assertIn("renderHits=0 computeHits=0 compiled=2 writes=1", outputs["seed"])
            self.assertIn("renderHits=1 computeHits=1 compiled=1 writes=1", outputs["append"])
            self.assertIn("renderHits=2 computeHits=1 compiled=0 writes=0", outputs["reload"])
            self.assertEqual(len(list((archive / "pso_archive").glob("*.mtl4a"))), 2)
            manifest = (archive / "pso_user.tsv").read_text()
            self.assertTrue(manifest.startswith("# GOW3-PSO-1\t"))
            self.assertEqual(manifest.count("\nR\t"), 2)
            self.assertEqual(manifest.count("\nC\t"), 1)

            visible = temp / "visible"
            for phase in ("seed", "append", "reload"):
                self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"), str(visible), "visible-" + phase)
            user_cache = visible / "Documents/shader-cache"
            archive_files = sorted((user_cache / "pso_archive").glob("*.mtl4a"))
            self.assertEqual(len(archive_files), 2)
            self.assertTrue((user_cache / "pso_user.tsv").is_file())
            self.assertTrue((visible / "private/receipts.plist").is_file())
            self.assertFalse((user_cache / "receipts.plist").exists())
            untouched = temp / "visible-untouched"
            shutil.copytree(user_cache, untouched / "shader-cache")
            shutil.copytree(visible / "private", untouched / "integrity")
            external = temp / "not-an-archive"
            external.write_bytes(b"ordinary user data")
            first, second = archive_files
            first.unlink()
            first.symlink_to(external)
            second.write_bytes(b"corrupt bytes under known receipt")
            imported = second.with_name(second.name.replace(second.name.split(".")[2], "a" * 36))
            imported.write_bytes(b"unknown file must never reach Metal")
            self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"), str(visible), "visible-rebuild-tampered")
            self.assertEqual(external.read_bytes(), b"ordinary user data")
            self.assertTrue(first.is_symlink())
            self.assertEqual(second.read_bytes(), b"corrupt bytes under known receipt")
            self.assertEqual(imported.read_bytes(), b"unknown file must never reach Metal")

            blocked = temp / "blocked"
            outside = temp / "unrelated"
            outside.mkdir()
            (outside / "marker").write_text("unrelated")
            (blocked / "Documents").mkdir(parents=True)
            (blocked / "Documents/shader-cache").symlink_to(outside, target_is_directory=True)
            self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"), str(blocked), "visible-blocked")
            self.assertEqual([p.name for p in outside.iterdir()], ["marker"])

            def mac_round(path, phase, choice=None, manifest_choice=None, benchmark=False, obsolete=None):
                path.mkdir(parents=True, exist_ok=True)
                env = dict(os.environ)
                env.pop("G3_PSO_ARCHIVE", None)
                env.pop("G3_PSO_MANIFEST", None)
                env.pop("G3_MAC_PSO_ARCHIVE", None)
                env.pop("G3_BENCH_NO_AUTO_CAPTURE", None)
                if obsolete is not None:
                    env["G3_MAC_PSO_ARCHIVE"] = obsolete
                env["MTL_DEBUG_LAYER"] = "1"
                if choice is not None:
                    env["G3_PSO_ARCHIVE"] = choice
                if manifest_choice is not None:
                    env["G3_PSO_MANIFEST"] = manifest_choice
                if benchmark:
                    env["G3_BENCH_NO_AUTO_CAPTURE"] = "1"
                result = self.run_command(str(temp / "pipelines"), str(temp / "fixture.metallib"),
                                          str(path), "mac-" + phase, env=env)
                print(result.stdout.strip())
                return (path / (phase + ".gpu")).read_bytes()

            local = temp / "mac"
            base = local / "Caches/GOW3Metal4"
            scope = base / "mac-metal4-pso-v1"
            store = scope / "shader-cache/pso_archive"
            manifest = scope / "shader-cache/pso_user.tsv"
            base.mkdir(parents=True)
            legacy = base / "pipeline-manifest-v1.json"
            # Valid old JSON with exactly the old no-salt shader/device identity.
            # Using it would increment the direct compiler before demand.
            header, first = (temp / "real-manifest.tsv").read_text().splitlines()[:2]
            old_bytes = json.dumps({"version": 1, "identity": header.split("\t")[1],
                                    "records": [json.loads(first.split("\t", 1)[1])]}).encode()
            legacy.write_bytes(old_bytes)
            os.utime(legacy, ns=(946684800_000000000, 946684800_000000000))
            legacy_before = legacy.stat()
            old = mac_round(local, "off", choice="0", manifest_choice="0")
            self.assertFalse(store.exists())
            header_runtime, row_r, row_c = manifest.read_text().splitlines()
            self.assertTrue(row_r.startswith("R\t") and row_c.startswith("C\t"))
            kind, body = row_r.split("\t", 1)
            unrelated = json.loads(body)
            unrelated[0] = "preserve-undemanded"
            unrelated[1][5][16][0] = 32
            supplied = "\n".join((header_runtime, row_r, row_c, kind + "\t" + json.dumps(unrelated), ""))
            manifest.write_text(supplied)
            self.assertEqual(mac_round(local, "no-prewarm", choice="0", manifest_choice="0"), old)
            self.assertIn("preserve-undemanded", manifest.read_text())
            manifest.write_text("\n".join((header_runtime, row_r, row_c, "")))
            self.assertEqual(mac_round(local, "manifest-only", choice="0", manifest_choice="1"), old)
            self.assertFalse(store.exists())
            self.assertEqual(legacy.stat().st_atime_ns, legacy_before.st_atime_ns)
            self.assertEqual(legacy.stat().st_mtime_ns, legacy_before.st_mtime_ns)
            self.assertEqual(legacy.stat().st_ino, legacy_before.st_ino)
            self.assertEqual(legacy.read_bytes(), old_bytes)

            # Different clean scope for the ordinary default cold path.
            local = temp / "mac-cold"
            scope = local / "Caches/GOW3Metal4/mac-metal4-pso-v1"
            store = scope / "shader-cache/pso_archive"
            cold = mac_round(local, "cold")
            self.assertEqual(cold, old)
            self.assertEqual(mac_round(local, "warm"), cold)
            self.assertEqual(mac_round(local, "binary-only", choice="1", manifest_choice="0"), cold)
            bench = temp / "mac-benchmark"
            self.assertEqual(mac_round(bench, "off", benchmark=True), old)
            self.assertFalse((bench / "Caches").exists())
            self.assertEqual(mac_round(temp / "mac-invalid", "off", choice="yes", manifest_choice=""), old)
            self.assertEqual(mac_round(temp / "mac-legacy-only", "off", benchmark=True, obsolete="1"), old)
            self.assertEqual(mac_round(local, "binary-only", choice="1", benchmark=True, obsolete="0"), cold)
            archived_before={f.name: f.read_bytes() for f in store.glob("*.mtl4a")}
            self.assertEqual(mac_round(local, "off", choice="0", manifest_choice="0", obsolete="1"), cold)
            self.assertEqual({f.name: f.read_bytes() for f in store.glob("*.mtl4a")}, archived_before)
            self.assertEqual(len(list(store.glob("*.mtl4a"))), 1)
            self.assertTrue((scope / "integrity/receipts.plist").is_file())
            self.assertTrue((scope / "shader-cache/pso_user.tsv").is_file())
            # Test both archive and its receipts, not merely a copied file
            # with no receipt. Re-tagged shader bytes must reject the key.
            self.assertEqual(mac_round(local, "shader-mismatch"), cold)
            self.assertFalse({f.name for f in store.glob("*.mtl4a")} & set(archived_before))
            self.assertEqual(len(list(store.glob("*.mtl4a"))), 1)
            with (scope / "integrity/lease").open("r+") as lease:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(mac_round(local, "busy"), cold)
            for file in store.glob("*.mtl4a"):
                file.write_bytes(b"not Metal archive bytes")
            self.assertEqual(mac_round(local, "corrupt"), cold)
            self.assertEqual(mac_round(local, "warm"), cold)

            transferred = temp / "mac-phone-copy"
            transferred_scope = transferred / "Caches/GOW3Metal4/mac-metal4-pso-v1"
            transferred_scope.mkdir(parents=True)
            # 'visible' receipt namespace is the one used by iPhone.
            # The synthetic inputs are identical Mac SDK bytes here, so the
            # platform namespace alone must force a native rebuild.
            shutil.copytree(untouched / "shader-cache", transferred_scope / "shader-cache")
            shutil.copytree(untouched / "integrity", transferred_scope / "integrity")
            self.assertEqual(mac_round(transferred, "phone-namespace"), cold)

            unusable = temp / "mac-blocked"
            unusable_scope = unusable / "Caches/GOW3Metal4/mac-metal4-pso-v1"
            unusable_scope.mkdir(parents=True)
            (unusable_scope / "shader-cache").symlink_to(outside, target_is_directory=True)
            self.assertEqual(mac_round(unusable, "blocked"), cold)
            self.assertEqual([p.name for p in outside.iterdir()], ["marker"])


if __name__ == "__main__":
    unittest.main()
