"""Offline benchmark tests without a game or player inputs."""
import contextlib
import hashlib
import copy
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import mac_battle as battle


class PipelineAudit(unittest.TestCase):
    def test_cold_archive_and_exact_output_evidence(self):
        sid = "1"*64
        row = 'C\t["k",["C",[0,"fn"]],"C"]\n'
        seed = ("# GOW3-PSO-SEED-1\t" + sid + "\n" + row).encode()
        capture = ("# GOW3-PSO-CAPTURE-1\t" + sid + "\n" + row).encode()
        pins = dict(shader_id=sid, bundled_pso=dict(version=1, bytes=len(seed), sha256=hashlib.sha256(seed).digest()))
        report = dict(anchor=0, raw_720=dict(frames=[1380], complete=True, precise_intervals=dict(complete=True)))
        startup = dict(prep_s=5, first_flip_s=6)
        lines = ["pso-archive-plan seed=1 user=0 unique=1 invalid=0 indexed=0 pending=1 archive=1",
                 "pso-archive-prep missing=1 recovered=0 compiled=1 verified=1 failed=0",
                 "shader-live-session translatedVS=1 translatedPS=0",
                 "pso-compile-session prep=1 warm=0 demand=1 unkeyed=5"]
        lines += ["GNM flip 660 index=0", "pso-audit-stage kind=archive warm=0 ok=1 ns=200000000"]
        for i in range(1,1381):
            dt = {660: 200000000, 661: 16666667, 662: 33333334, 663: 50000001}.get(i, 15000000)
            lines.append(f"Mac exact output {i}: {dt} ns, drawn=1, changed=1, generated=0")
        def read(log):
            return battle.pso_audit_receipt(log, report, startup, seed, capture, pins)
        result = read(lines)
        self.assertEqual(result["coverage"]["missing"], 0)
        self.assertEqual(result["sessions"]["pso-compile-session"]["demand"], 1)
        self.assertEqual(result["slow_stages"][0]["last_logged_flip"], 660)
        self.assertEqual(result["entry"]["longest_ms"], 200)
        self.assertEqual([result["battle"][k] for k in ("over_60hz", "over_30hz", "over_50ms")], [3,2,1])
        for old,new in [("user=0", "user=1"), ("verified=1", "verified=0"), ("failed=0", "failed=1"),
                        ("generated=0","generated=1"), ("output 2:", "output 1:"), ("unkeyed=", "other=")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                read("\n".join(lines).replace(old,new,1).splitlines())
        with self.assertRaises(ValueError):
            read(lines[:-1])


class FrameGraphTrigger(unittest.TestCase):
    def test_only_take_complete_jobs_after_one_matching_draw(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            program = "55843875f540132a"
            marker = f"[graph-trigger] ps={program} job=4200\n"
            trace = "".join(f"job {i}\nseal {i+3}\n" for i in range(4201, 4207))
            (folder/"play.log").write_text(marker)
            (folder/"frame-graph.trace").write_text(trace)
            self.assertEqual(battle.graph_trigger_job(folder, 4000, program), 4201)
            for log, data in [("", trace), (marker*2, trace), (marker.replace("4200", "3100"), trace),
                              (marker.replace("5584", "5583"), trace), (marker, trace.replace("4201", "4200")),
                              (marker, trace.removesuffix("seal 4209\n"))]:
                (folder/"play.log").write_text(log)
                (folder/"frame-graph.trace").write_text(data)
                with self.assertRaises(ValueError):
                    battle.graph_trigger_job(folder, 4000, program)


class PassSplitPolicy(unittest.TestCase):
    def test_replay_must_match_the_m2_host_setting(self):
        ready = "2026-12-24 play-test[5:6] Mac Metal 4 ready on Apple M2, split threshold "
        for host, actual in ((64, 256), (64, 64), (0, 0), (128, 128), (0, 256)):
            with self.subTest(host=host, actual=actual):
                result = battle.summarize([f"G3 core policy flight=512 cut=64 split={actual} split_limit=2\n",
                                           f"{ready}{host}\n"], anchor=3101)
                self.assertEqual(result["pass_split_policy"],
                                 {"device":"Apple M2", "host":host, "effective":actual, "match":host==actual})
                self.assertEqual(bool(result["failures_entire_log"]), host != actual)

    def test_do_not_invent_an_effective_threshold_for_historical_logs(self):
        legacy = battle.pass_split_policy(["Mac Metal 4 ready on Apple M2, split threshold 64"])
        self.assertEqual(legacy, {"device":"Apple M2", "host":64, "effective":None, "match":None})
        other = battle.pass_split_policy(["Mac Metal 4 ready on Apple M3, split threshold upstream",
                                          "G3 core policy cut=64 split=256 split_limit=2"])
        self.assertEqual(other, {"device":"Apple M3", "host":None, "effective":256, "match":None})


class FullIntro(unittest.TestCase):
    def test_extra_movie_confirmation_does_not_consume_menu_or_battle_inputs(self):
        c = battle.Controller(None, credits_movie=True)
        with mock.patch.object(battle, "write_pad"):
            for frame, phase in ((1082, "intro"), (1285, "credits"), (1488, "intro"), (1608, "intro")):
                c.feed(f"GNM flip {frame} index=1 arg=0")
                self.assertEqual(c.pending[2], phase)
                c.feed(f"Pad at frame {frame}: buttons=2000 left=128,128 hold=6")
                if frame == 1082:
                    self.assertIsNone(c.action())
                    c.feed("Starting video stream /OPENINGCREDITS.XVAG")
            self.assertIsNone(c.action())
            c.feed("Starting video stream /OPENINGINT.XVAG")
            c.feed("GNM flip 2160 index=2 arg=0")
            c.feed("Pad at frame 2160: buttons=4000 left=128,128 hold=6")
            self.assertEqual(c.skip, 2160)
            self.assertEqual(c.action()[2], "prelude")
            self.assertIsNone(c.error)


class ScanoutStatistics(unittest.TestCase):
    def test_only_complete_copy_intervals_inside_battle(self):
        frames = sorted(battle.expected_frames(4413))
        lines = [f"Metal 4 scanout at {n}: 60 samples, 0.120 ms queued, 0.140 ms GPU, 0.180 ms wakeup, 60 independent\n"
                 for n in frames]
        lines[0] = lines[0].replace("60 independent", "4 independent").replace("0.120", "0.450")
        lines.append("Metal 4 scanout at 60: 60 samples, 9.000 ms queued, 8.000 ms GPU, 7.000 ms wakeup, 0 independent")
        report = battle.summarize(lines, 4413)
        stats = report["scanout"]
        self.assertTrue(stats["complete"])
        self.assertEqual(stats["copies"], 60 * len(frames))
        self.assertEqual(stats["independent_copies"], stats["copies"] - 56)
        self.assertEqual(stats["queued_ms_per_copy"], round(.120 + .330 / len(frames), 3))
        self.assertEqual(stats["gpu_ms_per_copy"], .140)
        self.assertEqual(stats["wakeup_ms_per_copy"], .180)
        self.assertIsNone(report["display"])

    def test_partial_timestamps_duplicates_and_bad_counts_are_not_zero_waits(self):
        line = "Metal 4 scanout at 120: 60 samples, 0.120 ms queued, 0.140 ms GPU, 0.180 ms wakeup, 60 independent"
        for rows in ([line, line], [line.replace("60 samples", "59 samples")],
                     [line.replace("60 independent", "61 independent")], [line.split(", 60 independent")[0]]):
            with self.subTest(rows=rows):
                stats = battle.scanout_statistics(rows, {120, 180})
                self.assertFalse(stats["complete"])
                self.assertEqual(stats["invalid_windows"], [120])
                self.assertEqual(stats["missing_windows"], [180])
                self.assertIsNone(stats["queued_ms_per_copy"])
                self.assertIsNone(stats["independent_copies"])


class EncoderTimestamps(unittest.TestCase):
    def test_pass_ranking_uses_all_sampled_jobs_and_physical_sizes(self):
        def render(job, idx, us, width=1280):
            return (f"[gpuprof] F{job} {idx} {us}.0 us render pass 1 {width}x720 colors 0 "
                    "depth 1 loads 0 draws 10 start +1.0 seg 0 fmt 0/260")

        def label(job, idx):
            return f"[gnm-program] F{job} {idx} first-ps 123456789abcdef0 512 512 1"

        lines = ["GNM flip 61 index=0 arg=0", "GNM submit 70 dcb=4 bytes=100",
                 "GNM submit 71 dcb=4 bytes=100", "GNM flip 121 index=0 arg=0",
                 "GNM submit 72 dcb=4 bytes=100", label(70, 0), label(70, 1), label(70, 2),
                 label(71, 1), label(71, 1), label(72, 1), render(70, 0, 200),
                 render(70, 1, 150), render(70, 2, 300, 640), render(71, 0, 500),
                 render(71, 1, 800), render(72, 1, 900)]
        result = battle.segment_statistics(lines, [120])["render_pass_costs"]
        self.assertEqual(result["sampled_jobs"], 2)
        self.assertEqual(result["unmatched_render_passes"], 2)
        a, b = result["by_program"]
        self.assertEqual((a["width"], a["jobs_with_pass"], a["passes"]), (1280, 1, 2))
        self.assertEqual((a["draws_per_job"], a["us_per_job"]), (10, 175))
        self.assertEqual((b["width"], b["us_per_job"]), (640, 150))
        self.assertEqual(result["by_target"][0]["us_per_job"], 825)
        dup = battle.segment_statistics(lines + [render(70, 0, 200)], [120])["render_pass_costs"]
        self.assertEqual(dup["excluded_ambiguous_render_records"], 2)
        self.assertEqual(dup["by_program"][0]["width"], 640)

    def test_timestamp_pairs_use_submit_window_and_segment_adjacency(self):
        def sample(job, next_index=7):
            return [
                f"[gpuprof] F{job} 6 420.6 us render pass 1 1280x720 colors 0 depth 1 loads 1 draws 526 start +1679.3 seg 0 fmt 0/260",
                f"[gpuprof] F{job} {next_index} 189.5 us compute / copy after pass 1 start +6989.6 seg 1 copies 0 (uniform updates 0) dispatches 1",
                f"[gpuprof] F{job} 8 100.0 us render pass 2 640x360 colors 1 depth 1 loads 1 draws 1 start +7219.1 seg 2 fmt 80/260",
            ]
        lines = ["GNM flip 61 index=0 arg=0", "GNM submit 70 dcb=4 bytes=100",
                 "GNM submit 71 dcb=3 bytes=300", "GNM flip 121 index=1 arg=0",
                 "GNM submit 72 dcb=3 bytes=200", *sample(70), *sample(71, 8), *sample(72)]
        result = battle.segment_statistics(lines, [120])
        self.assertEqual(result["after_initial_depth"], {"samples": 1, "median_ms": 4.89})
        self.assertEqual(result["later_boundaries"], {"samples": 1, "median_ms": 0.04})
        self.assertIsNone(battle.segment_statistics(lines[:4], [120]))
        self.assertIsNone(battle.segment_statistics(lines, []))


def reference_path(name):
    root = os.environ.get("GOW3_BATTLE_ROOT")
    if not root:
        raise unittest.SkipTest("set GOW3_BATTLE_ROOT to run local trace checks")
    return Path(root).expanduser() / name


class Reference(unittest.TestCase):
    def test_real_reference_includes_inputs_before_anchor(self):
        log = reference_path("logs/replay13.log")
        if not log.is_file():
            self.skipTest("local replay13 reference not installed")
        lines = log.read_text(errors="replace").splitlines()
        self.assertEqual(battle.anchor_from_lines(lines), 2911)
        pads = {}
        for line in lines:
            m = battle.PAD.search(line)
            if m:
                pads[int(m.group(1))] = (m.group(2).lower(), int(m.group(5)), int(m.group(3)), int(m.group(4)))
        for delta, *command in battle.PRELUDE:
            self.assertEqual(pads[1957 + delta], tuple(command))
        for delta, *command in battle.BATTLE:
            self.assertEqual(pads[2911 + delta], tuple(command))
        result = battle.summarize(lines)
        self.assertEqual(result["window"]["first_output"], 3571)
        self.assertTrue(result["valid_window"])
        self.assertEqual(result["replay"]["windows"], 11)
        self.assertIsNone(result["sampled_texture_cache"])  # old log predates these counters
        self.assertIsNone(result["result_waits"]["reasons"])  # missing logs are not zero waits
        self.assertTrue(any("indexed triangles" in x["message"] for x in result["failures_entire_log"]))
        control = battle.Controller(None)
        with mock.patch.object(battle, "write_pad"):
            for line in lines:
                control.feed(line)
                self.assertIsNone(control.error)
                if control.battle == len(battle.BATTLE):
                    break
        self.assertEqual(control.anchor, 2911)
        self.assertEqual(len(control.issued), 44)  # intro, both pre-anchor presses, all window inputs
        self.assertEqual(control.issued[-1]["actual"], 4281)

    def test_battle19_first_complete_interval_and_missing_gpu_feedback(self):
        log = reference_path("battle19/play.log")
        if not log.is_file():
            self.skipTest("local battle19 trace not installed")
        result = battle.summarize(log.read_text(errors="replace").splitlines())
        self.assertEqual(result["anchor"], 2701)
        self.assertEqual(result["window"]["first_output"], 3361)
        self.assertEqual(result["window"]["last_output"], 4081)
        self.assertEqual(result["replay"]["windows"], 12)
        self.assertEqual(result["pixel_check"]["outputs_compared"], 720)
        self.assertEqual(result["pixel_check"]["full_window_frames"][0], 3420)
        self.assertEqual(result["replay"]["missing_gpu_feedback_samples"], 1)
        self.assertFalse(battle.measurement_is_complete(result, 2701))
        without_missing_sample = copy.deepcopy(result)
        without_missing_sample["replay"]["missing_gpu_feedback_samples"] = 0
        self.assertTrue(battle.measurement_is_complete(without_missing_sample, 2701))
        explicit = dict(without_missing_sample, encode_thread=1)
        self.assertFalse(battle.measurement_is_complete(explicit, 2701))
        frames = sorted(battle.expected_frames(2701))
        explicit["encoding"] = {"frames": frames}
        self.assertTrue(battle.measurement_is_complete(explicit, 2701))
        self.assertFalse(battle.measurement_is_complete(dict(explicit, encode_thread=0), 2701))
        explicit["encoding"] = {"frames": frames[1:] + frames[-1:]}
        self.assertFalse(battle.measurement_is_complete(explicit, 2701))

    def test_battle18d_missing_wait_line_is_not_zero(self):
        log = reference_path("battle18d/play.log")
        if not log.is_file():
            self.skipTest("local battle18d trace not installed")
        lines = log.read_text(errors="replace").splitlines()
        result = battle.summarize(lines)
        self.assertTrue(result["result_waits"]["complete"])
        self.assertEqual(result["result_waits"]["windows"], 11)
        self.assertEqual(result["result_waits"]["reasons"]["readback"]["count_per_output"], 1)
        partial = battle.summarize([line for line in lines if not line.startswith("Metal 4 result waits at 3840 ")])
        self.assertFalse(partial["result_waits"]["complete"])
        self.assertEqual(partial["result_waits"]["missing_windows"], [3840])
        self.assertEqual(partial["result_waits"]["reasons"]["readback"]["count_per_output"], 1)
        self.assertFalse(battle.measurement_is_complete(partial, partial["anchor"]))


class Metrics(unittest.TestCase):
    def test_window_filters_late_callbacks_and_unconfirmed_presentations(self):
        data = ["Mac presentation at 120: 1.000000000", "Mac presentation at 121: 2.040000000",
                "Mac presentation at 125: 0.000000000", "Mac presentation at 124: 2.000000000",
                "Mac presentation at 180: 2.050000000", "Mac presentation at 181: 3.000000000"]
        result = battle.presentation_statistics(data, {180})
        self.assertEqual((result["confirmed"], result["unconfirmed"]), (3, 1))
        self.assertEqual(result["presented_per_second"], 40)
        self.assertIsNone(battle.presentation_statistics(data[:2], {180})["presented_per_second"])
        self.assertIsNone(battle.presentation_statistics(data, {360}))


    def test_wait_reasons_average_observed_windows_and_accept_empty_records(self):
        lines = [
            "Metal 4 result waits at 2700 (count/ms per output) readback=99.0/99.0",
            "Metal 4 result waits at 2760 (count/ms per output) readback=1.0/10.00 query=2.0/4.00",
            "Metal 4 result waits at 2820 (count/ms per output) readback=3.0/14.00 memory=4.0/6.00",
            "Metal 4 result waits at 2880 (count/ms per output)",
            "Metal 4 result waits at 2940 (count/ms per output) readback=bad",
            "Metal 4 result waits at 3000 (count/ms per output) readback=2.0/9.00",
            "Metal 4 result waits at 3000 (count/ms per output) readback=3.0/9.00",
        ]
        waits = battle.summarize(lines, anchor=2000)["result_waits"]
        self.assertEqual(waits["windows"], 3)
        self.assertEqual(waits["reasons"]["readback"], {"count_per_output": 1.333, "ms_per_output": 8.0})
        self.assertEqual(waits["reasons"]["query"], {"count_per_output": 0.667, "ms_per_output": 1.333})
        self.assertEqual(waits["reasons"]["memory"], {"count_per_output": 1.333, "ms_per_output": 2.0})
        self.assertEqual(waits["invalid_windows"], [2940, 3000])
        self.assertIn(2940, waits["missing_windows"])
        self.assertFalse(waits["complete"])
        empty = battle.summarize(["Metal 4 result waits at 2760 (count/ms per output)"], anchor=2000)["result_waits"]
        self.assertEqual(empty["reasons"], {})
        missing = battle.summarize([], anchor=2000)["result_waits"]
        self.assertIsNone(missing["reasons"])
        self.assertEqual(missing["windows"], 0)

    def test_only_complete_windows_count_and_rates_are_time_weighted(self):
        lines = [
            "GNM flip 2000 index=0 arg=0",
            "GNM submit 1 dcb=55 bytes=1000000",
            "Host frame 2650: rendered 1.00 FPS, Metal output 1.00/s, generated 0",
            "Host frame 2670: rendered 5.00 FPS, Metal output 10.00/s, generated 0",
            "Host frame 2690: rendered 10.00 FPS, Metal output 20.00/s, generated 0",
            "Mac pixel check at 2690: 10 different, 20 outputs, 10.000 FPS distinct, 2.000 ms readback per output",
            "Host frame 2730: rendered 10.00 FPS, Metal output 20.00/s, generated 0",
            "Mac pixel check at 2730: 10 different, 40 outputs, 5.000 FPS distinct, 4.000 ms readback per output",
            "Metal 4 replay at 2700 (60 outputs): GPU 900.00 ms, worker wait 900.00 ms, 1.0 passes, 2.0 commits",
            "Metal 4 replay at 2760 (60 outputs): GPU 30.00 ms, worker wait 40.00 ms, 3.0 passes, 4.0 commits",
            "Metal 4 geometry 100.0 draws, 0.0 folded clears, waits slot=1.0 result=3.0, missing GPU samples=0. Breaks/commits per output",
            "Metal 4 sampled textures at 2760: 9.0 hits, 1.0 uploads (2.00 MiB), 0.0 stale, 0.0 untracked, 0.0 evictions per output, 5.0 MiB cached",
            "GNM flip 2740 index=0 arg=0",
            "GNM worker CPU 10.00 ms/job over last 60 submissions",
            "GNM flip 2800 index=0 arg=0",
            "GNM worker CPU 20.00 ms/job over last 60 submissions",
            "Metal 4 replay at 2820 (60 outputs): GPU 50.00 ms, worker wait 60.00 ms, 5.0 passes, 6.0 commits",
            "Metal 4 geometry 200.0 draws, 0.0 folded clears, waits slot=2.0 result=5.0, missing GPU samples=1. Breaks/commits per output",
            "Metal 4 replay at 3420 (60 outputs): GPU 999.00 ms, worker wait 999.00 ms, 9.0 passes, 9.0 commits",
        ]
        result = battle.summarize(lines)
        self.assertEqual(result["anchor"], 2000)
        self.assertTrue(result["valid_window"])
        self.assertEqual(result["replay"]["gpu_feedback_ms_per_output"], 40)
        self.assertEqual(result["replay"]["worker_wait_ms_per_output"], 50)
        self.assertEqual(result["replay"]["draws_per_output"], 150)
        self.assertEqual(result["replay"]["missing_gpu_feedback_samples"], 1)
        self.assertEqual(result["gnm_cpu_ms_per_job"], 20)
        self.assertEqual(result["sampled_texture_cache"]["hit_fraction"], 0.9)
        self.assertEqual(result["rates"]["metal_output_per_second"], 20)
        self.assertEqual(result["rates"]["host_rendered_slot_flag_fps"], 10)
        self.assertEqual(result["pixel_check"]["different_outputs_per_second"], 6.667)
        self.assertEqual(result["pixel_check"]["readback_and_compare_ms_per_output"], 3.333)

    def test_no_anchor_or_no_complete_intervals_does_not_invent_fps(self):
        self.assertFalse(battle.summarize([])["valid_window"])
        result = battle.summarize(["GNM flip 2000 index=0 arg=0",
                                   "GNM submit 1 dcb=2 bytes=1000000",
                                   "Metal 4 output 2220 1280x720 red=0..255"])
        self.assertIsNone(result["rates"]["metal_output_per_second"])
        self.assertIsNone(result["replay"]["gpu_feedback_ms_per_output"])
        self.assertIsNone(result["sampled_texture_cache"])


class Inputs(unittest.TestCase):
    def test_last_pipeline_warmup_report(self):
        lines = ["g3-pso-startup 92/251 failed=0\n", "g3-pso-startup 251/251 failed=1\n"]
        self.assertEqual(battle.summarize(lines, 3101)["pso_startup"],
                         dict(done=251, total=251, failed=1))
        self.assertEqual(battle.summarize(lines[:1])["pso_startup"],
                         dict(done=92, total=251, failed=0))
        self.assertIsNone(battle.summarize([], 3101)["pso_startup"])

    def test_mac_clock_control_and_log(self):
        with mock.patch.dict(battle.os.environ, {"G3_MAC_FPS_LIMIT": "60"}):
            for limit in (None, 0, 24, 30, 40, 48, 60, 80, 120):
                with self.subTest(limit=limit):
                    env = battle.benchmark_environment(Path("/run/User"), Path("/run"), fps_limit=limit)
                    self.assertEqual(env.get("G3_MAC_FPS_LIMIT"), None if limit is None else str(limit))
                    lines = [] if limit is None else [f"Mac Play variable step: fps_limit={limit}\n"]
                    self.assertEqual(battle.summarize(lines, 3101)["fps_limit"], limit)

    def test_environment_excludes_external_replay_and_captures(self):
        with mock.patch.dict(battle.os.environ, {"GOW3_PAD_REPLAY": "/outside/pad",
                                                  "G3_CAPTURE_MISSING": "/outside/shaders",
                                                  "PS4_GNM_TEX_CACHE_MB": "1",
                                                  "DM_NVN_PASS_SPLIT": "777",
                                                  "DM_NVN_SUB_MERGE": "1"}):
            env = battle.benchmark_environment(Path("/run/User"), Path("/run"))
        self.assertNotIn("GOW3_PAD_REPLAY", env)
        self.assertNotIn("G3_CAPTURE_MISSING", env)
        self.assertNotIn("PS4_GNM_TEX_CACHE_MB", env)
        self.assertNotIn("DM_NVN_PASS_SPLIT", env)
        self.assertNotIn("DM_NVN_SUB_MERGE", env)
        self.assertEqual(env["G3_CAPTURE_INTERVAL"], "0")
        self.assertEqual(env["TMPDIR"], "/run")

    def test_encode_thread_observation(self):
        record = ("Metal 4 record at {}: 31000.0 calls, 3.123 ms encode CPU, 0.90 ms drain, "
                  "6.0 drains, 0.00 backpressure stalls per output")
        result = battle.summarize([record.format(n) for n in (3720, 3840, 4440, 4500)], 3101)
        self.assertEqual(result["encoding"]["frames"], [3840, 4440])
        self.assertEqual(result["encoding"]["cpu_ms"], 3.123)

    def test_submission_batches_observation_and_window_filter(self):
        line = ("Metal 4 batches at {}: {} buffers, {} commits, {} saved, {} held per output")
        result = battle.summarize([
            line.format(3720, 99, 99, 99, 99),
            line.format(3840, "10.25", "6.80", "3.45", "4.12") + "\n",
            line.format(4440, "20.25", "6.20", "14.05", "5.88"),
            line.format(4500, 99, 99, 99, 99),
            line.format(3900, 1, 1, 1, 1) + " extra",
            line.format(3960, "1..0", 1, 1, 1),
        ], 3101)["submission_batches"]
        self.assertEqual(result, {"frames": [3840, 4440], "observed_frames": [3720, 3840, 4440, 4500],
                                  "buffers_per_output": 15.25, "commits_per_output": 6.5,
                                  "saved_per_output": 8.75, "held_per_output": 5.0})
        empty = battle.summarize([], 3101)["submission_batches"]
        self.assertEqual(empty["frames"], [])
        self.assertIsNone(empty["buffers_per_output"])

    def test_submission_batches_require_exact_window_and_disabled_has_no_logs(self):
        anchor = 3101
        frames = sorted(battle.expected_frames(anchor))
        line = "Metal 4 batches at {}: 10.25 buffers, 6.80 commits, 3.45 saved, 4.12 held per output"

        def complete(lines, mode):
            result = battle.summarize(lines, anchor)
            result.update({"sub_merge": mode, "valid_window": True,
                           "replay": {"frames": frames, "geometry_frames": frames,
                                      "missing_gpu_feedback_samples": 0},
                           "sampled_texture_cache": {"frames": frames},
                           "pixel_check": {"full_window_frames": frames, "outputs_compared": 60 * len(frames)},
                           "result_waits": {"complete": True}, "gnm_cpu_ms_per_job": 1})
            return battle.measurement_is_complete(result, anchor)

        full = [line.format(n) for n in frames]
        self.assertTrue(complete(full, 1))
        self.assertFalse(complete([], 1))
        self.assertFalse(complete(full[:-1], 1))
        self.assertFalse(complete(full[:-1] + [full[0]], 1))
        self.assertTrue(complete([], 0))
        self.assertFalse(complete(full, 0))
        self.assertFalse(complete([line.format(frames[0] - 60)], 0))
        self.assertTrue(complete([], None))
        self.assertTrue(complete(full, None))
        self.assertFalse(complete(full[:-1], None))

    def test_sub_merge_argument_and_ledger(self):
        base = ["run", "--binary", "/binary", "--rom", "/rom", "--shaders", "/shaders",
                "--pair", "/pair", "--bundle", "/bundle", "--run-dir", "/run"]
        for value in (None, "0", "1"):
            with self.subTest(value=value), mock.patch.object(battle, "run", return_value=0) as run:
                self.assertEqual(battle.main(base + ([] if value is None else ["--sub-merge", value])), 0)
                self.assertEqual(run.call_args.args[0].sub_merge, None if value is None else int(value))
        for value in ("-1", "2", "invalid"):
            with self.subTest(value=value), mock.patch.object(battle, "run") as run:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    battle.main(base + ["--sub-merge", value])
                run.assert_not_called()

        from test_mac_battle_ledger import comparable_summary, ledger
        baseline = comparable_summary(sub_merge=None)
        on = comparable_summary(sub_merge=1, submission_batches={"frames": [3840],
            "buffers_per_output": 10.25, "commits_per_output": 6.8,
            "saved_per_output": 3.45, "held_per_output": 4.12})
        off = comparable_summary(sub_merge=0)
        self.assertIsNotNone(ledger.comparable_key(baseline))
        self.assertIsNone(ledger.comparable_key(on))
        self.assertIsNone(ledger.comparable_key(off))
        self.assertIn("提交合并设置 1", ledger.conditions(on))
        self.assertIn("已记录提交批次", ledger.conditions(on))
        self.assertIn("缓冲 10.250、提交 6.800、节省 3.450、延后 4.120", ledger.waits(on))
        self.assertIn("提交合并 0→1", ledger.changes(off, on))
        self.assertIn("条件未全记录", ledger.changes(comparable_summary(), on))
        rows = list(ledger.quick_rows([("first", baseline, None), ("diagnostic", on, None),
                                       ("last", baseline, None)]))
        self.assertEqual(rows[0][2], (0.0, "first"))

    def test_pass_split_argument_boundaries_and_default(self):
        base = ["run", "--binary", "/binary", "--rom", "/rom", "--shaders", "/shaders",
                "--pair", "/pair", "--bundle", "/bundle", "--run-dir", "/run"]
        for value in (None, "0", "64", "65", "8192"):
            with self.subTest(value=value), mock.patch.object(battle, "run", return_value=0) as run:
                self.assertEqual(battle.main(base + ([] if value is None else ["--pass-split", value])), 0)
                self.assertEqual(run.call_args.args[0].pass_split, None if value is None else int(value))
        for value in ("-1", "1", "63", "8193", "invalid"):
            with self.subTest(value=value), mock.patch.object(battle, "run") as run:
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    battle.main(base + ["--pass-split", value])
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()

    def test_pad_waits_for_acknowledgement(self):
        sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
        with sender, receiver:
            controller = battle.Controller(sender)
            controller.feed("GNM flip 1081 index=0 arg=0")
            controller.feed("GNM flip 1082 index=1 arg=0")
            packet = receiver.recv(32, socket.MSG_DONTWAIT)
            self.assertEqual(battle.PAD_PACKET.unpack(packet), (0x2000, 6, 128, 128, 128, 128))
            controller.feed("GNM flip 1083 index=2 arg=0")
            with self.assertRaises(BlockingIOError):
                receiver.recv(32, socket.MSG_DONTWAIT)
            self.assertTrue(controller.pending)

    def test_native_pad_reader(self):
        sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
        with sender, receiver, tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "pad"
            source = Path(__file__).with_name("bench_pad.c")
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", source, "-o", exe], check=True)
            battle.write_pad(sender, "8000", 5, 250, 120)
            packet = battle.PAD_PACKET
            for malformed in (b"short", bytes(80), packet.pack(0, 0, 128, 128, 128, 128),
                              packet.pack(0, 1, 128, 128, 128, 256)):
                sender.send(malformed)
            subprocess.run([exe], stdin=receiver, check=True, timeout=5)

    def test_drift_recorded_and_early_anchor_preserves_battle_inputs(self):
        sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
        with sender, receiver:
            control = battle.Controller(sender)
            control.feed("GNM flip 1081 index=0 arg=0")
            self.assertEqual(len(receiver.recv(32, socket.MSG_DONTWAIT)), battle.PAD_PACKET.size)
            control.feed("Pad at frame 1083: buttons=2000 left=128,128 hold=6")
            self.assertIsNone(control.error)
            self.assertEqual(control.issued[-1]["deviation_from_reference"], 1)
            control = battle.Controller(sender)
            control.feed("GNM flip 1081 index=0 arg=0")
            self.assertEqual(len(receiver.recv(32, socket.MSG_DONTWAIT)), battle.PAD_PACKET.size)
            control.feed("Pad at frame 1082: buttons=1000 left=128,128 hold=6")
            self.assertIn("pad mismatch", control.error)
            control = battle.Controller(sender)
            control.stage = 4
            control.skip = 1957
            control.feed("GNM flip 2000 index=0 arg=0")
            control.feed("GNM submit 4 dcb=50 bytes=1000001")
            self.assertIsNone(control.error)
            self.assertEqual([x["reference_frame"] for x in control.skipped], [1984, 1994])
            control.feed("GNM flip 2004 index=0 arg=0")
            self.assertEqual(len(receiver.recv(32, socket.MSG_DONTWAIT)), battle.PAD_PACKET.size)
            control.feed("Pad at frame 2005: buttons=1000 left=128,128 hold=3")
            self.assertIsNone(control.error)
            self.assertEqual(control.issued[-1]["reference_offset"], 5)

    def test_battle18_early_load_keeps_original_battle_anchor(self):
        log = reference_path("battle18/play.log")
        if not log.is_file():
            self.skipTest("local battle18 trace not installed")
        control = battle.Controller(None, tolerance=1)
        with mock.patch.object(battle, "write_pad"):
            for line in log.read_text(errors="replace").splitlines():
                control.feed(line)
                self.assertIsNone(control.error)
            self.assertEqual(control.anchor, 2626)
            self.assertEqual([x["reference_frame"] for x in control.skipped], [2610, 2620])
            control.feed("GNM flip 2630 index=0 arg=0")
            control.feed("Pad at frame 2631: buttons=1000 left=128,128 hold=3")
            self.assertIsNone(control.error)
            self.assertEqual(control.issued[-1]["reference_offset"], 5)
            self.assertEqual(control.issued[-1]["actual"], 2631)

    def test_binary_requires_socket_and_capture_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "binary"
            for flag, missing in ((b"G3_BENCH_NO_AUTO_CAPTURE", "G3_BENCH_PAD_SOCKET"),
                                  (b"G3_BENCH_PAD_SOCKET", "G3_BENCH_NO_AUTO_CAPTURE")):
                binary.write_bytes(flag)
                with self.assertRaisesRegex(ValueError, missing):
                    battle.check_benchmark_binary(binary)
            binary.write_bytes(b"x" * (1024 * 1024 - 8) + b"G3_BENCH_PAD_SOCKET G3_BENCH_NO_AUTO_CAPTURE")
            battle.check_benchmark_binary(binary)

    def test_legacy_binary_is_rejected_before_launch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("binary", "rom", "shaders", "pair"):
                (root / name).write_bytes(b"legacy")
            with mock.patch.object(battle.subprocess, "Popen") as popen, contextlib.redirect_stderr(io.StringIO()):
                rc = battle.main(["run", "--binary", str(root / "binary"), "--rom", str(root / "rom"),
                                  "--shaders", str(root / "shaders"), "--pair", str(root / "pair"),
                                  "--bundle", str(root), "--run-dir", str(root / "run")])
            self.assertEqual(rc, 2)
            popen.assert_not_called()
            self.assertFalse((root / "run").exists())

    def test_complete_controller_with_fake_process_and_real_trace(self):
        reference = reference_path("logs/replay13.log")
        if not reference.is_file():
            self.skipTest("local replay13 reference not installed")
        lines = reference.read_text(errors="replace").splitlines(keepends=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("binary", "rom", "shaders", "pair"):
                (root / name).write_bytes(b"G3_BENCH_NO_AUTO_CAPTURE G3_BENCH_PAD_SOCKET")

            class FakePlay:
                def __init__(self, cwd, mode, receiver):
                    self.receiver = receiver
                    self.directory = Path(cwd)
                    self.mode = mode
                    self.returncode = None
                    self.stdout = self.output()

                def output(self):
                    for line in lines:
                        if battle.HOST.match(line) or line.startswith("Metal 4 output "):
                            continue
                        pad_event = battle.PAD.match(line)
                        if pad_event and int(pad_event.group(1)) > 4281:
                            continue  # later inputs in the source trace are outside this plan
                        if pad_event:
                            self.receiver.settimeout(5)
                            data = self.receiver.recv(32)
                            if len(data) != battle.PAD_PACKET.size:
                                self.returncode = 1
                                return
                        match = battle.REPLAY.match(line)
                        if match:
                            n = int(match.group(1))
                            if self.mode != "missing_profile" or n != 3840:
                                yield line
                            yield f"Metal 4 sampled textures at {n}: 9.0 hits, 1.0 uploads (2.00 MiB), 0.0 stale, 0.0 untracked, 0.0 evictions per output, 5.0 MiB cached\n"
                            if self.mode != "missing_wait" or n != 3840:
                                yield f"Metal 4 result waits at {n} (count/ms per output) readback=1.0/2.00\n"
                            if (self.mode == "merge_on" or
                                    (self.mode == "merge_on_missing" and n != 3840) or
                                    (self.mode == "merge_off_observed" and n == 3840)):
                                yield f"Metal 4 batches at {n}: 10.25 buffers, 6.80 commits, 3.45 saved, 4.12 held per output\n"
                            yield f"Host frame {n}: rendered 10.00 FPS, Metal output 20.00/s, generated 0\n"
                            if self.mode != "no_pixel" and (self.mode != "missing_pixel" or n != 3840):
                                yield f"Mac pixel check at {n}: 20 different, 60 outputs, 6.667 FPS distinct, 2.000 ms readback per output\n"
                            if n >= 2911 + battle.WINDOW_END:
                                deadline = time.monotonic() + 5
                                while not (self.directory / "finish").exists() and self.returncode is None and time.monotonic() < deadline:
                                    time.sleep(0.001)
                                if not (self.directory / "finish").exists():
                                    self.returncode = 1
                                    return
                                yield "Mobile result=1 modules=2 functions=16041 flips=4320 pending=End of bounded run error=\n"
                                self.returncode = 0
                                return
                        else:
                            yield line

                def poll(self):
                    return self.returncode

                def wait(self, timeout=None):
                    deadline = time.monotonic() + (timeout or 5)
                    while self.returncode is None and time.monotonic() < deadline:
                        time.sleep(0.001)
                    if self.returncode is None:
                        raise battle.subprocess.TimeoutExpired("fake", timeout)
                    return self.returncode

                def terminate(self):
                    self.returncode = 1

                def kill(self):
                    self.returncode = 1

            for mode in ("complete", "no_pixel", "missing_pixel", "missing_profile", "missing_wait",
                         "merge_on", "merge_off", "merge_on_missing", "merge_off_observed"):
                with self.subTest(mode=mode):
                    capture = (mode == "no_pixel")
                    single = (mode == "missing_wait")
                    split = {"no_pixel": 64, "missing_profile": 0, "missing_wait": 8192}.get(mode)
                    worker = {"no_pixel": 0, "missing_pixel": 1}.get(mode)
                    merge = {"merge_on": 1, "merge_off": 0, "merge_on_missing": 1, "merge_off_observed": 0}.get(mode)
                    run_dir = root / ("run-" + mode)
                    with mock.patch.dict(battle.os.environ, {"DM_NVN_PASS_SPLIT": "777", "DM_NVN_SUB_MERGE": "1"}), mock.patch.object(battle.subprocess, "Popen", side_effect=lambda *a, **kw: FakePlay(kw["cwd"], mode, kw["stdin"])) as popen:
                        with contextlib.redirect_stdout(io.StringIO()):
                            rc = battle.main(["run", "--binary", str(root / "binary"), "--rom", str(root / "rom"),
                                              "--shaders", str(root / "shaders"), "--pair", str(root / "pair"),
                                              "--bundle", str(root), "--run-dir", str(run_dir), "--timeout", "30",
                                              *(["--capture-missing"] if capture else []),
                                              *(["--single-sample"] if single else []),
                                              *(["--encode-thread", str(worker)] if worker is not None else []),
                                              *(["--sub-merge", str(merge)] if merge is not None else []),
                                              *(["--pass-split", str(split)] if split is not None else [])])
                    report = json.loads((run_dir / "summary.json").read_text())
                    success = mode in ("complete", "merge_on", "merge_off")
                    self.assertEqual(rc, 0 if success else 1)
                    self.assertEqual(report["run_ok"], success)
                    self.assertEqual(report["measurement_complete"], success)
                    self.assertTrue(report["reference_inputs_exact"])
                    self.assertEqual(report["inputs_skipped"], [])
                    self.assertEqual(popen.call_args.kwargs["env"]["G3_BENCH_NO_AUTO_CAPTURE"], "1")
                    self.assertEqual(popen.call_args.kwargs["env"]["G3_BENCH_PAD_SOCKET"], "1")
                    self.assertEqual(report["pad_transport"], "unix-dgram")
                    self.assertEqual(popen.call_args.kwargs["env"].get("G3_CAPTURE_MISSING"), "1" if capture else None)
                    self.assertEqual(report["diagnostic"], capture or split is not None or worker is not None or merge is not None)
                    self.assertEqual(report["encode_thread"], worker)
                    self.assertEqual(popen.call_args.kwargs["env"].get("DM_NVN_ENC_THREAD"),
                                     None if worker is None else str(worker))
                    self.assertEqual(report["sub_merge"], merge)
                    self.assertEqual(popen.call_args.kwargs["env"].get("DM_NVN_SUB_MERGE"),
                                     None if merge is None else str(merge))
                    if mode == "merge_on":
                        self.assertEqual(report["submission_batches"]["buffers_per_output"], 10.25)
                    self.assertEqual(report["pass_split"], split)
                    self.assertEqual(popen.call_args.kwargs["env"].get("DM_NVN_PASS_SPLIT"),
                                     None if split is None else str(split))
                    self.assertEqual(report["capture_missing"], capture)
                    self.assertEqual(report["single_sample"], single)
                    self.assertEqual(popen.call_args.kwargs["env"].get("GOW3_NO_MSAA"), "1" if single else None)
                    self.assertFalse(list(run_dir.glob("*.png")))


if __name__ == "__main__":
    unittest.main()
