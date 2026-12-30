#!/usr/bin/env python3
"""Offline tests using only synthetic battle summaries."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/mac_battle_ledger.py"
spec = importlib.util.spec_from_file_location("mac_battle_ledger", SCRIPT)
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)


def summary(**changes):
    data = {
        "rom_bytes": 4096, "credits_movie": False,
        "anchor": 2000, "window": {"first_output": 2660, "last_output": 3380},
        "measurement_complete": True, "run_ok": True, "diagnostic": False,
        "window_requested": True, "single_sample": False, "capture_missing": False,
        "gpu_encoder_sample_period": 0, "cut_busy": None, "pass_split": None,
        "capture_end_requested": True, "trace_enabled": True,
        "frame_tolerance": 0,
        "reference_inputs_exact": True, "inputs_skipped": [],
        "binary_sha256": "a" * 64, "expected_profile_windows": 12,
        "process_exit_code": 0, "failures_entire_log": [], "controller_failure": None,
        "rates": {"host_rendered_slot_flag_fps": 30.25},
        "pixel_check": {"paths": ["shared buffer"], "different_outputs_per_second": 29.75, "different_outputs": 719,
                        "outputs_compared": 720, "readback_and_compare_ms_per_output": 1.1},
        "display": {"presented_per_second": 28.0, "confirmed": 720, "unconfirmed": 0},
        "replay": {"gpu_feedback_ms_per_output": 20.0, "worker_wait_ms_per_output": 4.0,
                   "missing_gpu_feedback_samples": 0},
        "gnm_cpu_ms_per_job": 10.0,
        "result_waits": {"complete": True, "reasons": {"predicate": {"ms_per_output": 3.0}}},
    }
    data.update(changes)
    return data


def write_summary(root, name, data):
    directory = root / name
    directory.mkdir()
    (directory / "summary.json").write_text(json.dumps(data), encoding="utf-8")


def comparable_summary(**changes):
    data = summary(output_resolution=[1280, 720], expected_profile_windows=11,
                   inputs_sent=[{"phase": "battle", "actual": 2005, "reference_offset": 5,
                                 "command": [4096, 3, 128, 128]}])
    data["pixel_check"] = {**data["pixel_check"], "full_window_frames": list(range(2760, 3361, 60)),
                           "different_outputs": 659, "outputs_compared": 660}
    data.update(changes)
    return data


def quick_section(text):
    return text.split("## 完整记录（旧到新）", 1)[0]


class LedgerTests(unittest.TestCase):
    def test_quick_table_is_newest_first_and_uses_historical_and_recorded_notes(self):
        records = [("battle56", comparable_summary(credits_movie=True), None),
                   ("battle57", comparable_summary(credits_movie=True), None),
                   ("battle58", comparable_summary(diagnostic=True, gpu_encoder_sample_period=20), None),
                   ("battle59", comparable_summary(diagnostic=True, gpu_encoder_sample_period=20), None),
                   ("battle60", comparable_summary(run_note="新的 | <测试>"), None)]
        text = quick_section(ledger.render(Path("/tmp/example"), records))
        self.assertLess(text.index("**battle60**"), text.index("**battle59**"))
        self.assertLess(text.index("**battle59**"), text.index("**battle56**"))
        self.assertIn("完整影片<br>1280×720", text)
        self.assertIn("原测试<br>1280×720", text)
        self.assertIn("原采样 · 窗口", text)
        self.assertIn("GPU 1/20 采样<br>诊断", text)
        self.assertIn("统计 +701<br>～+1360", text)
        self.assertIn("输入 +5<br>～+5", text)
        self.assertIn("完整本体基线", text)
        self.assertIn("顶点索引扫描", text)
        self.assertIn("optnone", text.replace("<br>", ""))
        self.assertIn(r"新的 \| &lt;测试&gt;", text.replace("<br>", ""))

    def test_delta_uses_previous_same_class_and_skips_diagnostics_and_failures(self):
        base = comparable_summary()
        diagnostic = comparable_summary(diagnostic=True, gpu_encoder_sample_period=20)
        failed = comparable_summary(run_ok=False)
        failed_exit = comparable_summary(process_exit_code=1)
        other = comparable_summary(single_sample=True)
        newest = comparable_summary()
        newest["pixel_check"]["different_outputs_per_second"] = 31.0
        records = [("battle1", base, None), ("battle2", diagnostic, None),
                   ("battle3", failed, None), ("battle3b", failed_exit, None),
                   ("battle4", other, None), ("battle5", newest, None)]
        lines = quick_section(ledger.render(Path("/tmp/example"), records)).splitlines()
        line = next(line for line in lines if "**battle5**" in line)
        self.assertIn("| 31.00 | +1.25<br>对 battle1 |", line)
        self.assertIn("未通过", next(line for line in lines if "**battle3**" in line))
        self.assertIn("未通过", next(line for line in lines if "**battle3b**" in line))
        self.assertIn("| 29.75 | — |", next(line for line in lines if "**battle2**" in line))

    def test_missing_or_changed_conditions_do_not_produce_a_delta(self):
        base = comparable_summary()
        key = ledger.comparable_key(base)
        self.assertIsNotNone(key)
        for changed in (comparable_summary(credits_movie=True), comparable_summary(single_sample=True),
                        comparable_summary(window_requested=False), comparable_summary(output_resolution=[1920, 1080])):
            self.assertNotEqual(ledger.comparable_key(changed), key)
        changed_input = comparable_summary(inputs_sent=[{"phase": "battle", "actual": 2006,
                                                        "reference_offset": 5, "command": [4096, 3, 128, 128]}])
        self.assertNotEqual(ledger.comparable_key(changed_input), key)
        changed_window = comparable_summary(expected_profile_windows=10)
        changed_window["pixel_check"].update(full_window_frames=list(range(2820, 3361, 60)),
                                             outputs_compared=600)
        self.assertNotEqual(ledger.comparable_key(changed_window), key)
        for changed in (comparable_summary(diagnostic=True), comparable_summary(run_ok=False),
                        comparable_summary(gpu_encoder_sample_period=20), comparable_summary(inputs_sent=[]),
                        comparable_summary(output_resolution=None), comparable_summary(process_exit_code=1),
                        comparable_summary(failures_entire_log=["failed"]),
                        comparable_summary(controller_failure="stopped")):
            self.assertIsNone(ledger.comparable_key(changed))
        missing = comparable_summary()
        del missing["rom_bytes"]
        self.assertIsNone(ledger.comparable_key(missing))
        unreadable = [("battle1", base, None), ("battle2", None, "JSONDecodeError"),
                      ("battle3", comparable_summary(), None)]
        text = quick_section(ledger.render(Path("/tmp/example"), unreadable))
        self.assertIn("摘要无法读取", text)
        self.assertIn("| 29.75 | — |", next(line for line in text.splitlines() if "**battle3**" in line))
        unknown = comparable_summary(inputs_sent=[])
        records = [("battle1", base, None), ("battle2", unknown, None),
                   ("battle3", comparable_summary(), None)]
        text = quick_section(ledger.render(Path("/tmp/example"), records))
        self.assertIn("| 29.75 | — |", next(line for line in text.splitlines() if "**battle3**" in line))

    def test_videoout_dimensions_come_from_log_and_conflicts_are_not_guessed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            data = comparable_summary(output_resolution=None)
            write_summary(root, "battle1", data)
            log = root / "battle1/play.log"
            log.write_text("iOS VideoOut: 3 render targets 1280x720, pitch 1280\n", encoding="utf-8")
            scanned = ledger.scan(root)[0][1]
            self.assertEqual(ledger.output_sizes(scanned), ((1280, 720),))
            self.assertIsNotNone(ledger.comparable_key(scanned))
            log.write_text(log.read_text() + "iOS VideoOut: 3 render targets 1920x1080, pitch 1920\n")
            scanned = ledger.scan(root)[0][1]
            self.assertIn("输出变化", ledger.short_conditions("battle1", scanned))
            self.assertIsNone(ledger.comparable_key(scanned))
            log.unlink()
            scanned = ledger.scan(root)[0][1]
            self.assertIn("输出未记录", ledger.short_conditions("battle1", scanned))
            self.assertIsNone(ledger.comparable_key(scanned))

    def test_natural_order_missing_and_failures_are_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_summary(root, "battle10", summary())
            write_summary(root, "battle2b", {"run_ok": False, "controller_failure": "bad | input\nstop"})
            write_summary(root, "battle2", summary(diagnostic=True, single_sample=True))
            (root / "battle3").mkdir()
            (root / "battle3/summary.json").write_text("{invalid", encoding="utf-8")
            (root / "battle4").mkdir()  # No summary, so this is not a recorded run.
            records = ledger.scan(root)
            self.assertEqual([r[0] for r in records], ["battle2", "battle2b", "battle3", "battle10"])
            text = ledger.render(root, records)
            lines = [line for line in text.splitlines() if line.startswith("| battle")]
            self.assertIn("数据完整<br>诊断是<br>运行通过", lines[0])
            self.assertIn("单采样 开", lines[0])
            self.assertIn("绘制标记 30.250", lines[0])
            self.assertIn("像素变化 29.750（719/720）", lines[0])
            self.assertIn("确认显示 28.000（确认 720；未确认 0）", lines[0])
            self.assertIn("aaaaaaaaaaaa", lines[0])
            self.assertIn("数据未记录<br>诊断未记录<br>运行未通过", lines[1])
            self.assertIn("失败记录 未记录", lines[1])
            self.assertIn("停止原因 bad \\| input stop", lines[1])
            self.assertIn("摘要无法读取：JSONDecodeError", lines[2])
            self.assertIn("首条摘要", lines[3])  # Do not compare across an unreadable record.
            self.assertNotIn("| battle4 |", text)

    def test_refresh_separates_images_and_escapes_notes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "mac-battle-ledger.md"
            ledger.refresh(root)
            self.assertFalse(output.exists())
            output.write_text(ledger.MARKER + "\n", encoding="utf-8")
            for i in (1, 2):
                path = root / f"battle{i}"
                path.mkdir()
                data = summary(rom_bytes=i * 4096, run_note="foo | <bar>")
                (path / "summary.json").write_text(json.dumps(data), encoding="utf-8")
            ledger.refresh(root)
            text = output.read_text(encoding="utf-8")
            self.assertIn("镜像字节数 4096→8192", text)
            self.assertIn(r"foo \| &lt;bar&gt;", text)

    def test_explicit_unknowns_and_no_fabricated_comparability(self):
        previous = summary()
        same = summary(binary_sha256="b" * 64)
        self.assertIn("程序 SHA 变化", ledger.changes(previous, same))
        self.assertIn("仅供观察", ledger.changes(previous, same))
        no_inputs = summary(reference_inputs_exact=False, inputs_skipped=[{"phase": "prelude"}])
        self.assertIn("输入未精确匹配，不宜直接比较", ledger.changes(previous, no_inputs))
        different = summary(single_sample=True, diagnostic=True)
        self.assertIn("单采样 关→开", ledger.changes(previous, different))
        self.assertIn("条件有差异，不宜直接比较", ledger.changes(previous, different))
        fewer = summary(expected_profile_windows=11)
        self.assertIn("完整区间数变化", ledger.changes(previous, fewer))
        partial = summary(measurement_complete=False)
        self.assertIn("存在不完整或未通过", ledger.changes(previous, partial))
        missing = summary()
        del missing["pass_split"]
        self.assertIn("pass-split 未记录", ledger.conditions(missing))
        self.assertIn("pass-split 未指定", ledger.conditions(previous))
        self.assertIn("条件未全记录，不宜直接比较", ledger.changes(previous, missing))
        unknown = summary(window_requested=None)
        self.assertIn("条件未全记录，不宜直接比较", ledger.changes(unknown, unknown))
        no_skip_record = summary()
        del no_skip_record["inputs_skipped"]
        self.assertIn("跳过输入未确认，不宜直接比较", ledger.changes(previous, no_skip_record))

    def test_historical_notes_and_gpu_missing_are_explicit(self):
        rows = [("battle18d", summary(), None),
                ("battle19", summary(measurement_complete=False, run_ok=False,
                                     replay={"missing_gpu_feedback_samples": 1}), None),
                ("battle48", summary(), None)]
        text = ledger.render(Path("/tmp/example"), rows)
        self.assertIn("关闭前奏输入的临时脚本", text)
        self.assertIn("GPU 样本缺失 1", text)
        self.assertIn("旧版统计有 GPU 样本和像素窗口缺失", text)
        self.assertIn("与 47 同程序，分段门槛 128", text)

    def test_cli_creates_refreshes_and_preserves_unrelated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_summary(root, "battle2", summary())
            command = [sys.executable, "-B", SCRIPT, "--root", root]
            first = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            target = root / "mac-battle-ledger.md"
            self.assertTrue(target.read_text().startswith(ledger.MARKER))
            write_summary(root, "battle10", summary())
            second = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            text = target.read_text()
            self.assertLess(text.index("| battle2 |"), text.index("| battle10 |"))
            other = root / "personal.md"
            other.write_text("keep my notes", encoding="utf-8")
            denied = subprocess.run([*command, "--output", other], capture_output=True, text=True)
            self.assertNotEqual(denied.returncode, 0)
            self.assertEqual(other.read_text(), "keep my notes")
            link = root / "link.md"
            link.symlink_to(target)
            denied = subprocess.run([*command, "--output", link], capture_output=True, text=True)
            self.assertNotEqual(denied.returncode, 0)
            self.assertEqual(target.read_text(), text)
            self.assertEqual(list(root.glob(".mac-battle-ledger-*")), [])


if __name__ == "__main__":
    unittest.main()
