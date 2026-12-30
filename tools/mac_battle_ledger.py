#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Summarize local Mac battle*/summary.json files as a private Markdown ledger."""

import argparse
import html
import json
import math
import os
from pathlib import Path
import re
import tempfile


DEFAULT_ROOT = os.environ.get("GOW3_BATTLE_ROOT")
MARKER = "<!-- GOW3_MAC_BATTLE_LEDGER_V1 -->"
DOC = Path(__file__).resolve().parents[1] / "docs/ios-metal4-migration.md"

# These historical conditions were documented outside the older summary
# schema. They describe those named runs only, not causes of their results.
HISTORY = {
    "battle18d": "迁移台账：关闭前奏输入的临时脚本；旧版通过标记不等同现行完整性检查。",
    "battle19": "迁移台账：旧版统计有 GPU 样本和像素窗口缺失，仅供排障。",
    "battle45": "迁移台账：查询池实验，分段门槛 256。",
    "battle46": "迁移台账：编码器屏障实验，分段门槛 256。",
    "battle47": "迁移台账：PM4 前瞻实验，分段门槛 256。",
    "battle48": "迁移台账：与 47 同程序，分段门槛 128。",
    "battle54": "测试包，另开 CPU 采样并同时从 NAS 复制本体，受额外负载影响。仅用于定位热点。",
    "battle55": "首次用完整本体测试，旧脚本停在主菜单。手动抓图定位，未进入首战。",
    "battle56": "完整本体基线，增加片头跳过，使用旧程序。",
    "battle57": "顶点索引扫描、相邻描述符批读和表面映射。",
    "battle58": "GPU 每 20 个提交采样的诊断。",
    "battle59": "离线去除计算 MSL 的 optnone，使用共享缓冲像素回读；GPU 每 20 个提交采样的诊断。",
    "battle49": "迁移台账：与 47 同程序，分段门槛 64。",
}

CONDITIONS = (
    ("rom_bytes", "镜像字节数", "number"),
    ("credits_movie", "片头影片", "flag"),
    ("window_requested", "窗口", "flag"),
    ("single_sample", "单采样", "flag"),
    ("capture_missing", "缺失记录采集", "flag"),
    ("gpu_encoder_sample_period", "GPU 采样间隔", "number"),
    ("cut_busy", "cut-busy", "optional"),
    ("pass_split", "pass-split", "optional"),
    ("capture_end_requested", "末尾截图", "flag"),
    ("trace_enabled", "跟踪", "flag"),
    ("frame_tolerance", "输入容差帧", "number"),
)


def natural_key(name):
    return tuple((1, int(part)) if part.isdigit() else (0, part.casefold())
                 for part in re.split(r"(\d+)", name)) + ((0, name),)


def escape(value):
    return html.escape(str(value), quote=False).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def get(data, *keys):
    for key in keys:
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def number(value, digits=3):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return "未记录"
    return f"{value:.{digits}f}"


def count(value):
    return str(value) if type(value) is int and value >= 0 else "未记录"


def state(value, true, false):
    return true if value is True else false if value is False else "未记录"


def condition(data, key, kind):
    if key not in data:
        return "未记录"
    value = data[key]
    if kind == "flag":
        return state(value, "开", "关")
    if value is None and kind == "optional":
        return "未指定"
    return count(value)


def condition_known(data, key, kind):
    if key not in data:
        return False
    value = data[key]
    if kind == "flag":
        return value is True or value is False
    if kind == "optional" and value is None:
        return True
    return type(value) is int and value >= 0


def sha(data):
    value = data.get("binary_sha256")
    return value.lower() if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) else None


def relative_window(data):
    anchor = data.get("anchor")
    window = data.get("window")
    if type(anchor) is not int or not isinstance(window, dict):
        return None
    first, last = window.get("first_output"), window.get("last_output")
    if type(first) is not int or type(last) is not int or first > last:
        return None
    return (first - anchor, last - anchor)


def output_sizes(data):
    """Use only recorded VideoOut dimensions, not an assumed render size."""
    sizes = set()
    values = [data.get("output_resolution"), data.get("videoout_resolution")]
    values.extend(data.get("_ledger_output_sizes", []))
    for value in values:
        if isinstance(value, str):
            match = re.fullmatch(r"\s*(\d+)\s*[x×]\s*(\d+)\s*", value)
            value = (int(match[1]), int(match[2])) if match else None
        elif isinstance(value, dict):
            value = (value.get("width"), value.get("height"))
        if (isinstance(value, (tuple, list)) and len(value) == 2 and
                all(type(v) is int and v > 0 for v in value)):
            sizes.add(tuple(value))
    return tuple(sorted(sizes))


def pixel_window(data):
    """Return the relative ends of all recorded complete 60-output windows."""
    anchor = data.get("anchor")
    frames = get(data, "pixel_check", "full_window_frames")
    expected = data.get("expected_profile_windows")
    compared = get(data, "pixel_check", "outputs_compared")
    window = relative_window(data)
    if (type(anchor) is not int or not isinstance(frames, list) or not frames or
            any(type(frame) is not int for frame in frames) or
            type(expected) is not int or expected != len(frames) or compared != 60 * len(frames) or
            window is None or any(b - a != 60 for a, b in zip(frames, frames[1:]))):
        return None
    relative = tuple(frame - anchor for frame in frames)
    if relative[0] - 59 < window[0] or relative[-1] > window[1]:
        return None
    return relative


def input_signature(data):
    """Compare recorded commands and their actual positions, not just script names."""
    anchor, sent, skipped = data.get("anchor"), data.get("inputs_sent"), data.get("inputs_skipped")
    if type(anchor) is not int or not isinstance(sent, list) or not sent or not isinstance(skipped, list):
        return None
    commands, omitted = [], []
    for item in sent:
        if not isinstance(item, dict):
            return None
        phase, actual, command = item.get("phase"), item.get("actual"), item.get("command")
        if (phase not in ("intro", "credits", "prelude", "battle") or type(actual) is not int or
                not isinstance(command, list) or len(command) != 4 or
                any(type(part) is not int for part in command)):
            return None
        offset = item.get("reference_offset")
        if phase in ("prelude", "battle"):
            if type(offset) is not int:
                return None
            actual -= anchor
        else:
            offset = None
        commands.append((phase, actual, offset, tuple(command)))
    for item in skipped:
        if (not isinstance(item, dict) or item.get("phase") not in ("prelude", "battle") or
                type(item.get("reference_offset")) is not int):
            return None
        omitted.append((item["phase"], item["reference_offset"]))
    return tuple(commands), tuple(omitted)


def input_span(data):
    anchor, sent = data.get("anchor"), data.get("inputs_sent")
    if type(anchor) is not int or not isinstance(sent, list):
        return None
    relative = []
    for item in sent:
        if not isinstance(item, dict):
            return None
        if item.get("phase") in ("prelude", "battle"):
            if type(item.get("actual")) is not int:
                return None
            relative.append(item["actual"] - anchor)
    return (min(relative), max(relative)) if relative else None


def run_failed(data):
    code = data.get("process_exit_code")
    failures = data.get("failures_entire_log")
    reason = data.get("controller_failure")
    return (data.get("run_ok") is False or (type(code) is int and code != 0) or
            (isinstance(failures, list) and bool(failures)) or (isinstance(reason, str) and bool(reason)))


def comparable_key(data):
    """Only group complete non-diagnostic runs with known matching conditions."""
    if (data.get("measurement_complete") is not True or data.get("run_ok") is not True or
            data.get("diagnostic") is not False or data.get("gpu_encoder_sample_period") != 0 or
            data.get("capture_missing") is not False or data.get("cut_busy") is not None or
            data.get("pass_split") is not None or data.get("encode_thread") is not None or
            data.get("sub_merge") is not None):
        return None
    if not all(condition_known(data, key, kind) for key, _, kind in CONDITIONS):
        return None
    sizes, window, inputs = output_sizes(data), pixel_window(data), input_signature(data)
    paths = get(data, "pixel_check", "paths")
    fps = get(data, "pixel_check", "different_outputs_per_second")
    different = get(data, "pixel_check", "different_outputs")
    compared = get(data, "pixel_check", "outputs_compared")
    if (len(sizes) != 1 or window is None or inputs is None or relative_window(data) is None or
            type(data.get("reference_inputs_exact")) is not bool or
            data.get("rom_bytes", 0) <= 0 or data.get("process_exit_code") != 0 or
            data.get("failures_entire_log") != [] or "controller_failure" not in data or
            data["controller_failure"] is not None or type(different) is not int or type(compared) is not int or
            not 0 <= different <= compared or
            not isinstance(paths, list) or len(paths) != 1 or not isinstance(paths[0], str) or not paths[0] or
            isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or fps < 0):
        return None
    return (tuple(data[key] for key, _, _ in CONDITIONS), data.get("texture_usage_actual", "legacy"),
            sizes[0], relative_window(data),
            window, inputs, data["reference_inputs_exact"], paths[0])


def short_conditions(name, data):
    credits = state(data.get("credits_movie"), "完整影片", "原测试")
    sizes = output_sizes(data)
    resolution = (f"{sizes[0][0]}×{sizes[0][1]}" if len(sizes) == 1 else
                  "输出变化" if sizes else "输出未记录")
    aa = state(data.get("single_sample"), "单采样", "原采样")
    window = state(data.get("window_requested"), "窗口", "无窗口")
    parts = [f"**{escape(name)}**", credits, resolution, f"{aa} · {window}"]
    if data.get("texture_usage_requested"):
        shown=data.get("texture_usage_actual") or "未回显"
        parts.append("纹理用途 " + escape(shown))
        if data.get("texture_usage_ok") is not True:
            parts.append("纹理模式未命中")
    pixels = pixel_window(data)
    if pixels:
        parts.append(f"统计 {pixels[0] - 59:+d}<br>～{pixels[-1]:+d}")
    else:
        parts.append("统计区间未记录")
    inputs = input_span(data)
    parts.append(f"输入 {inputs[0]:+d}<br>～{inputs[1]:+d}" if inputs else "输入区间未记录")
    if data.get("reference_inputs_exact") is False:
        parts.append("输入非精确")
    elif data.get("reference_inputs_exact") is not True:
        parts.append("输入精度未记录")
    skipped = data.get("inputs_skipped")
    if isinstance(skipped, list) and skipped:
        parts.append(f"跳过 {len(skipped)} 次")
    period = data.get("gpu_encoder_sample_period")
    if type(period) is int and period > 0:
        parts.append(f"GPU 1/{period} 采样")
    if data.get("diagnostic") is True:
        parts.append("诊断")
    elif data.get("diagnostic") is not False:
        parts.append("诊断状态未记录")
    if run_failed(data):
        parts.append("未通过")
    elif data.get("measurement_complete") is False:
        parts.append("数据不全")
    elif data.get("run_ok") is not True or data.get("measurement_complete") is not True:
        parts.append("状态未记录")
    return "<br>".join(parts)


def short_note(name, data):
    note = HISTORY.get(name) if name in ("battle56", "battle57", "battle58", "battle59") else data.get("run_note")
    if not isinstance(note, str) or not note:
        note = HISTORY.get(name, "")
    # Short lines wrap on phones; escape after splitting so entities stay intact.
    return "<br>".join(escape(note[i:i + 8]) for i in range(0, len(note), 8)) if note else "—"


def quick_rows(records):
    previous = {}
    result = []
    for name, data, error in records:
        if error:
            previous.clear()
            result.append((name, None, None, error))
            continue
        key = comparable_key(data)
        delta = None
        if key is not None:
            fps = get(data, "pixel_check", "different_outputs_per_second")
            if key in previous:
                old_name, old_fps = previous[key]
                delta = (fps - old_fps, old_name)
            previous[key] = (name, fps)
        elif not (data.get("measurement_complete") is False or run_failed(data) or
                  data.get("diagnostic") is True or
                  (type(data.get("gpu_encoder_sample_period")) is int and data["gpu_encoder_sample_period"] > 0) or
                  data.get("capture_missing") is True or data.get("cut_busy") is not None or
                  data.get("pass_split") is not None or data.get("encode_thread") is not None or
                  data.get("sub_merge") is not None):
            # An unclassifiable valid run might have been the actual previous match.
            previous.clear()
        result.append((name, data, delta, None))
    return reversed(result)


def scan_output_sizes(path):
    sizes = set()
    try:
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = re.search(r"\biOS VideoOut: \d+ render targets (\d+)x(\d+)(?:,|\s|$)", line)
                if match and int(match[1]) and int(match[2]):
                    sizes.add((int(match[1]), int(match[2])))
    except OSError:
        pass
    return sorted(sizes)


def conditions(data):
    lines = [f"{label} {condition(data, key, kind)}" for key, label, kind in CONDITIONS]
    if "encode_thread" in data:
        lines.append("独立编码线程设置 " + condition(data, "encode_thread", "optional"))
        if get(data, "encoding", "frames"):
            lines.append("独立编码线程已运行")
    if "sub_merge" in data:
        lines.append("提交合并设置 " + condition(data, "sub_merge", "optional"))
        if get(data, "submission_batches", "frames"):
            lines.append("已记录提交批次")
    paths = get(data, "pixel_check", "paths")
    lines.append("像素校验 " + (escape("、".join(paths)) if isinstance(paths, list) and paths and
                             all(isinstance(path, str) for path in paths) else "未记录"))
    window = relative_window(data)
    lines.append("锚点后窗口 " + (f"{window[0]:+d} 至 {window[1]:+d}" if window else "未记录"))
    exact = state(data.get("reference_inputs_exact"), "精确", "非精确")
    skipped = data.get("inputs_skipped")
    lines.append(f"参考输入 {exact}；跳过 {len(skipped) if isinstance(skipped, list) else '未记录'}")
    return "<br>".join(lines)


def status(data):
    result = ["数据" + state(data.get("measurement_complete"), "完整", "不完整"),
              "诊断" + state(data.get("diagnostic"), "是", "否"),
              "运行" + state(data.get("run_ok"), "通过", "未通过")]
    if "process_exit_code" in data:
        code = data["process_exit_code"]
        result.append("退出码 " + (str(code) if type(code) is int else "未记录"))
    failures = data.get("failures_entire_log")
    result.append("失败记录 " + (str(len(failures)) if isinstance(failures, list) else "未记录"))
    reason = data.get("controller_failure")
    if isinstance(reason, str) and reason:
        result.append("停止原因 " + escape(reason))
    missing = get(data, "replay", "missing_gpu_feedback_samples")
    result.append("GPU 样本缺失 " + count(missing))
    return "<br>".join(result)


def rates(data):
    rendered = number(get(data, "rates", "host_rendered_slot_flag_fps"))
    pixel = number(get(data, "pixel_check", "different_outputs_per_second"))
    display = number(get(data, "display", "presented_per_second"))
    different = count(get(data, "pixel_check", "different_outputs"))
    compared = count(get(data, "pixel_check", "outputs_compared"))
    confirmed = count(get(data, "display", "confirmed"))
    unconfirmed = count(get(data, "display", "unconfirmed"))
    return (f"绘制标记 {rendered}<br>像素变化 {pixel}（{different}/{compared}）"
            f"<br>确认显示 {display}（确认 {confirmed}；未确认 {unconfirmed}）")


def waits(data):
    gpu = number(get(data, "replay", "gpu_feedback_ms_per_output"))
    worker = number(get(data, "replay", "worker_wait_ms_per_output"))
    cpu = number(data.get("gnm_cpu_ms_per_job"))
    readback = number(get(data, "pixel_check", "readback_and_compare_ms_per_output"))
    lines = [f"GPU 反馈 {gpu} ms/输出", f"worker 等待 {worker} ms/输出",
             f"CPU {cpu} ms/job", f"像素回读比较 {readback} ms/输出"]
    batches = data.get("submission_batches")
    if isinstance(batches, dict) and batches.get("frames"):
        lines.append("提交批次/输出：缓冲 " + number(batches.get("buffers_per_output")) +
                     "、提交 " + number(batches.get("commits_per_output")) +
                     "、节省 " + number(batches.get("saved_per_output")) +
                     "、延后 " + number(batches.get("held_per_output")))
    wait_data = data.get("result_waits")
    if isinstance(wait_data, dict) and isinstance(wait_data.get("reasons"), dict):
        reasons = wait_data["reasons"]
        detail = "、".join(f"{escape(name)} {number(get(value, 'ms_per_output'))}"
                           for name, value in sorted(reasons.items()) if isinstance(name, str))
        complete = state(wait_data.get("complete"), "完整", "不完整")
        lines.append(f"结果等待（{complete}，ms/输出） " + (detail or "记录为空"))
    else:
        lines.append("结果等待原因 未记录")
    return "<br>".join(lines)


def changes(previous, data):
    if previous is None:
        return "首条摘要"
    old_sha, new_sha = sha(previous), sha(data)
    if old_sha and new_sha:
        parts = ["程序 SHA " + ("相同" if old_sha == new_sha else "变化")]
    else:
        parts = ["程序 SHA 不全"]
    differing = []
    unknown = []
    for key, label, kind in CONDITIONS:
        if not condition_known(previous, key, kind) or not condition_known(data, key, kind):
            unknown.append(label)
        elif previous[key] != data[key]:
            differing.append(f"{label} {condition(previous, key, kind)}→{condition(data, key, kind)}")
    if "sub_merge" in previous or "sub_merge" in data:
        if not condition_known(previous, "sub_merge", "optional") or not condition_known(data, "sub_merge", "optional"):
            unknown.append("提交合并")
        elif previous["sub_merge"] != data["sub_merge"]:
            differing.append("提交合并 " + condition(previous, "sub_merge", "optional") +
                             "→" + condition(data, "sub_merge", "optional"))
    parts.extend(differing)
    old_window, new_window = relative_window(previous), relative_window(data)
    if old_window is None or new_window is None:
        unknown.append("相对窗口")
    elif old_window != new_window:
        differing.append("相对窗口变化")
        parts.append("相对窗口变化")
    for label, old, new, valid in (
        ("像素校验路径", get(previous, "pixel_check", "paths"), get(data, "pixel_check", "paths"),
         lambda x: isinstance(x, list) and len(x) == 1 and isinstance(x[0], str)),
        ("诊断标记", previous.get("diagnostic"), data.get("diagnostic"), lambda x: type(x) is bool),
        ("完整区间数", previous.get("expected_profile_windows"), data.get("expected_profile_windows"),
         lambda x: type(x) is int and x > 0),
        ("像素比较数", get(previous, "pixel_check", "outputs_compared"), get(data, "pixel_check", "outputs_compared"),
         lambda x: type(x) is int and x > 0),
    ):
        if not valid(old) or not valid(new):
            unknown.append(label)
        elif old != new:
            differing.append(label + "变化")
            parts.append(label + "变化")
    if (previous.get("measurement_complete") is not True or data.get("measurement_complete") is not True or
            previous.get("run_ok") is not True or data.get("run_ok") is not True):
        parts.append("存在不完整或未通过的运行，不宜直接比较")
    elif differing:
        parts.append("条件有差异，不宜直接比较")
    elif unknown:
        parts.append("条件未全记录，不宜直接比较")
    elif previous.get("reference_inputs_exact") is not True or data.get("reference_inputs_exact") is not True:
        parts.append("输入未精确匹配，不宜直接比较")
    elif previous.get("inputs_skipped") != [] or data.get("inputs_skipped") != []:
        parts.append("跳过输入未确认，不宜直接比较")
    else:
        parts.append("已记录条件相同，仅供观察；场景仍可能不同")
    return "<br>".join(parts)


def scan(root):
    records = []
    for path in sorted(root.glob("battle*/summary.json"), key=lambda p: natural_key(p.parent.name)):
        try:
            with path.open(encoding="utf-8") as stream:
                data = json.load(stream)
            if not isinstance(data, dict):
                raise ValueError("summary is not an object")
            data["_ledger_output_sizes"] = scan_output_sizes(path.parent / "play.log")
            records.append((path.parent.name, data, None))
        except (OSError, UnicodeError, ValueError) as exc:
            records.append((path.parent.name, None, type(exc).__name__))
    return records


def render(root, records):
    result = [MARKER, "# Mac 首战帧率账本", "", "## 速览（最新在前）", "",
              "像素 FPS 是输出画面发生像素变化的次数，含校验开销，不等于逻辑帧或显示帧。",
              "完整影片指启用影片路径并执行跳过；原测试指未启用。输出分辨率来自摘要或本轮 VideoOut 日志。",
              "差值只比较已记录条件、统计窗口和实际输入一致的上一轮完整非诊断测量；空白表示没有可比记录。数值变化不证明原因。", "",
              "| 批次与条件 | 像素 FPS | 差值 | 本轮改动 |",
              "| --- | ---: | ---: | --- |"]
    for name, data, delta, error in quick_rows(records):
        if error:
            result.append(f"| **{escape(name)}**<br>摘要无法读取 | — | — | {escape(error)} |")
            continue
        fps = number(get(data, "pixel_check", "different_outputs_per_second"), 2)
        if fps == "未记录":
            fps = "—"
        difference = f"{delta[0]:+.2f}<br>对 {escape(delta[1])}" if delta else "—"
        result.append(f"| {short_conditions(name, data)} | {fps} | {difference} | {short_note(name, data)} |")
    result.extend(["", "## 完整记录（旧到新）", "",
              f"来源：`{escape(root)}/battle*/summary.json`；共 {len(records)} 份摘要，按批次自然排序。",
              "历史条件补充见 [迁移台账](" + str(DOC) + ")；批次备注仅适用于已记录的历史运行。", "",
              "- 每行是该摘要的观测值。‘未记录’不等于 0；‘未指定’表示摘要记录了空值，不推断实际默认值。",
              "- 完整性、诊断与通过状态照录各次摘要；早期脚本与现行判定可能不同。未通过不必然代表程序崩溃。",
              "- 绘制标记是带标记的输出速率；像素变化是逐输出像素比较，包含回读开销；确认显示来自有效 drawable 时间戳。这些指标不能互相替代，也不代表逻辑帧或唯一画面。",
              "- GPU 反馈、worker 等待、CPU 与结果等待可能重叠，不能相加。像素比较次数和显示确认数按各摘要原样列出。",
              "- 与上一条的版本和条件变化仅用于追溯；输入、工作量和场景可能不同，数字变化不能单独证明原因。", "",
              "| 批次 | 条件 | 状态 | 绘制 / 像素 / 显示（次/秒） | GPU、等待与 CPU | SHA-256 前缀 | 与上一条及历史备注 |",
              "| --- | --- | --- | --- | --- | --- | --- |"])
    previous = None
    for name, data, error in records:
        label = escape(name)
        if error:
            result.append(f"| {label} | 未记录 | 摘要无法读取：{escape(error)} | 未记录 | 未记录 | 未记录 | 不作比较 |")
            previous = None
            continue
        digest = sha(data)
        change = changes(previous, data)
        note = data.get("run_note")
        if isinstance(note, str) and note:
            change += "<br>" + escape(note)
        if name in HISTORY:
            change += "<br>" + HISTORY[name]
        result.append(f"| {label} | {conditions(data)} | {status(data)} | {rates(data)} | {waits(data)} | "
                      f"{digest[:12] if digest else '未记录'} | {change} |")
        previous = data
    if not records:
        result.extend(["", "未找到摘要文件。"])
    return "\n".join(result) + "\n"


def write_ledger(output, text):
    if output.is_symlink():
        raise ValueError("output must not be a symbolic link")
    if output.exists():
        with output.open(encoding="utf-8") as stream:
            if stream.readline().rstrip("\r\n") != MARKER:
                raise ValueError("existing output is not a generated ledger; it was not changed")
    if not output.parent.is_dir():
        raise ValueError("output parent directory does not exist")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         prefix=".mac-battle-ledger-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def refresh(root):
    output = root / "mac-battle-ledger.md"
    if output.is_file() or (DEFAULT_ROOT and root == Path(DEFAULT_ROOT).expanduser().resolve()):
        write_ledger(output, render(root, scan(root)))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, required=not DEFAULT_ROOT, help="directory containing battle*/summary.json")
    parser.add_argument("--output", type=Path, help="Markdown path (default: ROOT/mac-battle-ledger.md)")
    args = parser.parse_args(argv)
    root = args.root.expanduser().resolve()
    output = (args.output.expanduser().absolute() if args.output else root / "mac-battle-ledger.md")
    if not root.is_dir():
        parser.error("root directory does not exist: " + str(root))
    records = scan(root)
    try:
        write_ledger(output, render(root, records))
    except (OSError, UnicodeError, ValueError) as exc:
        parser.exit(1, "mac_battle_ledger: " + str(exc) + "\n")
    bad = sum(error is not None for _, _, error in records)
    print(f"已生成 {output}（摘要 {len(records)} 份，无法读取 {bad} 份）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
