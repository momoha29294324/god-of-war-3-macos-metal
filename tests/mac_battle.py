#!/usr/bin/env python3
"""Repeat the first Mac battle with an existing play-test; never build or launch it on import.

Example (all paths are supplied by the operator):
  python3 tests/mac_battle.py run --binary PLAY_TEST --rom ROM --shaders SHADERS \
      --pair PAIR_PLIST --bundle BUNDLE --run-dir NEW_DIRECTORY
  python3 tests/mac_battle.py analyze --log replay13.log
  python3 tests/mac_battle.py analyze --log play.log --outputs 5581 7020

The pad sequence is transcribed from replay13.log. The first two attack presses
precede the large-DCB anchor used by mirror_actions.py, so they are initially
relative to the acknowledged OPENINGINT skip. If loading finishes earlier,
past presses are recorded as missed and later battle inputs still follow the
large-DCB anchor. Input acknowledgements and frame deviations are recorded.
GNM flip lines are submission notices, not display callbacks; they are only
used to send pad commands and find the anchor.

Host drawn/output rates do not use image differences. Separately, benchmark
mode reports pixel-changing outputs and the cost of comparing them. Neither
metric proves unique game states or physical presentations.
"GPU" and worker waits are separate quantities and must not be added together.
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
import os
import plistlib
from pathlib import Path
import queue
import re
import socket
import statistics
import struct
import subprocess
import sys
import threading
import time

# replay13: intro acknowledgements at 1082, 1285, 1405, 1957; attacks at
# 2895 and 2905; first >=1 MB DCB after flip 1900 at 2911. Remaining frames
# are offsets from 2911, with buttons, hold, left X and left Y in that order.
PRELUDE = [(938, "8000", 3, 128, 128), (948, "8000", 3, 128, 128)]
PRELUDE_REFERENCE_OFFSETS = (-16, -6)
BATTLE = [
    (5, "1000", 3, 128, 128), (17, "8000", 4, 128, 128),
    (30, "8000", 4, 128, 128), (44, "8000", 5, 128, 128),
    (90, "0", 14, 240, 125), (101, "1000", 6, 128, 128),
    (113, "8000", 6, 128, 128), (121, "1000", 5, 128, 128),
    (129, "8000", 5, 128, 128), (139, "8000", 4, 128, 128),
    (150, "1000", 5, 128, 128), (159, "8000", 4, 128, 128),
    (169, "8000", 5, 128, 128), (181, "8000", 4, 128, 128),
    (270, "0", 75, 248, 128),
    (431, "8000", 3, 128, 128), (446, "8000", 3, 128, 128),
    (460, "1000", 3, 128, 128), (473, "8000", 4, 128, 128),
    (485, "8000", 4, 128, 128), (498, "8000", 5, 128, 128),
    (954, "8000", 4, 128, 128), (956, "8000", 4, 128, 128),
    (960, "1000", 5, 128, 128), (980, "8000", 5, 128, 128),
    (1000, "8000", 5, 128, 128), (1025, "0", 95, 250, 120),
    (1130, "8000", 5, 128, 128), (1142, "8000", 5, 128, 128),
    (1154, "1000", 7, 128, 128), (1169, "8000", 4, 128, 128),
    (1181, "8000", 4, 128, 128), (1193, "1000", 4, 128, 128),
    (1205, "8000", 7, 128, 128), (1240, "0", 90, 240, 125),
    (1340, "1000", 6, 128, 128), (1355, "8000", 6, 128, 128),
    (1370, "8000", 6, 128, 128),
]
INTRO = [(1082, "2000", 6, 128, 128), (203, "2000", 6, 128, 128),
         (120, "2000", 6, 128, 128), (552, "4000", 6, 128, 128)]
INTRO_REFERENCE_FRAMES = (1082, 1285, 1405, 1957)
WINDOW_START, WINDOW_END = 660, 1380  # anchor-relative, inclusive

FLIP = re.compile(r"^GNM flip (\d+) ")
SUBMIT = re.compile(r"^GNM submit \d+ dcb=\d+ bytes=(\d+)")
PAD = re.compile(r"^Pad at frame (\d+): buttons=([0-9a-fA-F]+) left=(\d+),(\d+) hold=(\d+)")
HOST = re.compile(r"^Host frame (\d+): rendered ([\d.]+) FPS, Metal output ([\d.]+)/s")
CORE_SPLIT = re.compile(r"^G3 core policy .*?\bsplit=(\d+)\b")
HOST_SPLIT = re.compile(r"Mac Metal 4 ready on (.+?), split threshold (\d+|upstream)\s*$")
FPS_LIMIT = re.compile(r"^Mac Play variable step: fps_limit=(0|24|30|40|48|60|80|120)\s*$")
PSO_STARTUP = re.compile(r"^g3-pso-startup (\d+)/(\d+) failed=(\d+)\s*$")
PRESENTED = re.compile(r"^Mac presentation at (\d+): (\d+\.\d+)$")
PIXEL = re.compile(r"^Mac pixel check at (\d+): (\d+) different, (\d+) outputs, ([\d.]+) FPS distinct, ([\d.]+) ms readback per output")
REPLAY = re.compile(r"^Metal 4 replay at (\d+) \(60 outputs\): GPU ([\d.]+) ms, worker wait ([\d.]+) ms, ([\d.]+) passes, ([\d.]+) commits")
GEOMETRY = re.compile(r"^Metal 4 geometry ([\d.]+) draws, [\d.]+ folded clears, waits slot=([\d.]+) result=([\d.]+), missing GPU samples=(\d+)")
WAIT_LINE = re.compile(r"^Metal 4 result waits at (\d+) \(count/ms per output\)(.*)$")
SCANOUT_LINE = re.compile(r"^Metal 4 scanout at (\d+): (.*)$")
SCANOUT_BLOCK = re.compile(r"60 samples, (\d+\.\d+) ms queued, (\d+\.\d+) ms GPU, (\d+\.\d+) ms wakeup, (\d+) independent")
WAIT_ITEM = re.compile(r"([A-Za-z_][\w-]*)=(\d+(?:\.\d+)?)/(\d+(?:\.\d+)?)$")
CPU = re.compile(r"^GNM worker CPU ([\d.]+) ms/job over last 60 submissions")
TEXTURES = re.compile(r"^Metal 4 sampled textures at (\d+): ([\d.]+) hits, ([\d.]+) uploads \(([\d.]+) MiB\), ([\d.]+) stale, ([\d.]+) untracked, ([\d.]+) evictions per output, ([\d.]+) MiB cached")
RESULT = re.compile(r"^Mobile result=(\d+).*?pending=(.*?) error=(.*)$")
FAIL = re.compile(r"GNM worker stopped:|Metal 4 .*failed:|System dialog needs interaction:|GNM geometry check|\bFATAL\b", re.I)


def anchor_from_lines(lines):
    """The same first-large-DCB landmark used by mirror_actions.py."""
    frame = 0
    for line in lines:
        match = FLIP.search(line)
        if match:
            frame = int(match.group(1))
        match = SUBMIT.search(line)
        if match and frame >= 1900 and int(match.group(1)) >= 1_000_000:
            return frame
    return None


def mean(items):
    items = list(items)
    return round(statistics.fmean(items), 3) if items else None


def expected_frames(anchor):
    """End frames of 60-output intervals wholly inside the battle window."""
    start, end = anchor + WINDOW_START, anchor + WINDOW_END
    first = ((start + 118) // 60) * 60
    return set(range(first, end + 1, 60))


RAW_OUTPUTS = re.compile(r"^Mac raw outputs at (\d+): (\d+) new, (\d+) total, (\d+) ns, (\d+) generated$")

EXACT_OUTPUT = re.compile(r"^Mac exact output (\d+): (\d+) ns, drawn=([01]), changed=([01]), generated=(\d+)$")


def exact_draw_intervals(lines, first, last, raw, *, require_previous=False, blocks=None):
    rows, duplicate = {}, False
    start = first - 1 if require_previous else first
    for line in lines:
        m = EXACT_OUTPUT.fullmatch(line.rstrip())
        if not m:
            continue
        frame, duration, drawn, changed, generated = map(int,m.groups())
        if start <= frame <= last:
            if frame in rows:
                duplicate=True
            rows[frame]=duration,drawn,changed,generated
    if duplicate or rows.keys()!=set(range(start,last+1)) or any(not x[0] or x[3] for x in rows.values()):
        return {"complete": False, "reason": "missing, repeated or malformed per-output records"}
    if require_previous and not rows[start][1]:
        return {"complete": False, "reason": "the preceding output was not a fresh draw"}
    seq=[rows[n] for n in range(first,last+1)]
    if [sum(x[k] for x in seq) for k in range(3)]!=raw:
        return {"complete": False, "reason": "per-output and block records disagree"}
    if blocks is not None:
        for frame, totals in blocks.items():
            block = seq[frame-first-59:frame-first+1]
            if [sum(x[k] for x in block) for k in range(3)] != totals:
                return {"complete": False, "reason": f"per-output records disagree with block ending at {frame}"}
    # Include repetitions between fresh draws. Only the explicit range mode
    # verifies an extra preceding draw outside the measured window.
    draw_times = []
    pending = 0
    seen = require_previous
    for ns,drawn,_,_ in seq:
        pending+=ns
        if drawn:
            if seen:
                draw_times.append(pending)
            pending=0
            seen=True
    order=sorted(draw_times)
    low_count=(len(order)+99)//100
    pct=lambda p: round(order[max(1, math.ceil(p*len(order)))-1]/1e6,3)
    windows=[seq[i:i+60] for i in range(len(seq)-59)]
    return {"complete": bool(order), "new_draw_intervals":len(order),
            "new_draw_p50_ms":pct(.50) if order else None,
            "new_draw_p95_ms":pct(.95) if order else None,
            "new_draw_p99_ms":pct(.99) if order else None,
            "new_draw_low1_count":low_count,
            "new_draw_low1_fps":round(low_count*1e9/sum(order[-low_count:]),3) if low_count else None,
            "longest_new_draw_ms":round(max(order)/1e6,3) if order else None,
            **{f"fraction_above_{hz}fps_budget":round(sum(n*hz>1_000_000_000 for n in order)/len(order),5)
               if order else None for hz in (60,70,90,120)},
            "worst_sliding_60_output_new_draws_per_second":round(min(sum(x[1] for x in w)*1e9/sum(x[0] for x in w) for w in windows),3),
            "note":"new-draw intervals on the existing VideoOut producer, not physical presented frames"}


GPU_WINDOW = re.compile(r"^Metal 4 GPU spans at (\d+)\b")
GPU_SPANS = re.compile(
    r" samples=([1-9]\d*) invalid=0 overflow=0 covered_ms=(\d+\.\d+) gap_ms=(\d+\.\d+)"
    r" max_gap_ms=(\d+\.\d+) after_query_ms=(\d+\.\d+)(?=\s|$)")
GAP_STAGES = ("producer", "recorder", "precommit", "queued", "unknown", "after_present")
GPU_GAPS = re.compile("".join(fr" {name}_ms=(\d+\.\d+)" for name in GAP_STAGES) + r"(?=\s|$)")


def replay_coverage(lines, frames):
    """Use only complete feedback windows aligned with the VideoOut sample.

    Spans are merged within each 60-output window by ReplayTiming.h. Gaps
    describe that queue only. The maximum is already in absolute ms.
    """
    spans = {}
    phases = {}
    for line in lines:
        header = GPU_WINDOW.match(line)
        if not header or (frame := int(header[1])) not in frames:
            continue
        if frame in spans:
            return {"complete": False, "duplicate": frame}
        record = GPU_SPANS.match(line, header.end())
        if not record:
            return {"complete": False, "invalid": frame}
        spans[frame] = (int(record[1]), *map(float, record.groups()[1:]))
        if any(f" {name}_ms=" in line for name in GAP_STAGES):
            fields = GPU_GAPS.match(line, record.end())
            if not fields:
                return {"complete": False, "invalid": frame}
            values = tuple(map(float, fields.groups()))
            gap = spans[frame][2]
            # Five rounded components and one rounded total, in ms. The
            # present and query tags overlap those components.
            if abs(sum(values[:-1]) - gap) > .003001 or values[-1] > gap + .001:
                return {"complete": False, "invalid": frame}
            phases[frame] = values
    missing = sorted(set(frames) - spans.keys())
    if missing or not frames:
        return {"complete": False, "missing": missing}
    samples, covered, gaps, longest, query = zip(*(spans[n] for n in frames))
    result = {"complete": True, "samples": sum(samples),
              "covered_ms_per_output": mean(covered), "gap_ms_per_output": mean(gaps),
              "max_gap_ms": max(longest), "after_query_gap_ms_per_output": mean(query)}
    if phases:
        if phases.keys() != spans.keys():
            return {"complete": False, "missing_phases": sorted(spans.keys() - phases.keys())}
        for name, samples in zip(GAP_STAGES, zip(*phases.values())):
            result[name + "_gap_ms_per_output"] = mean(samples)
    return result


def raw_720_receipt(lines, anchor):
    """Separate exact rendered increments from changed pixels or drawable callbacks."""
    frames = sorted(expected_frames(anchor)) if anchor is not None else []
    # The inclusive battle range already holds twelve full blocks when
    # anchor % 60 is 0 or 1. Otherwise include the final reporting block.
    if len(frames) == 11:
        frames.append(frames[-1] + 60)
    lines = list(lines)
    result = output_receipt(lines, frames)
    result["replay_coverage"] = replay_coverage(lines, frames)
    # Geometry has no frame number of its own. Pair it only with the
    # preceding replay record, including the last block used for FPS.
    draws, seen = {}, set()
    frame = None
    for line in lines:
        if line.startswith("Metal 4 replay at "):
            replay = REPLAY.match(line)
            frame = int(replay[1]) if replay else None
            if frame in frames:
                if frame in seen:
                    return result
                seen.add(frame)
        elif frame in frames and (geometry := GEOMETRY.match(line)):
            if frame in draws or int(geometry[4]):
                return result
            draws[frame] = float(geometry[1])
    if frames and len(draws) == len(frames):
        result["draws_per_output"] = mean(draws.values())
    return result


def output_receipt(lines, frames, *, require_previous=False):
    """Analyze consecutive complete 60-output blocks by their ending frame."""
    lines = list(lines)
    rows, differences, duplicate = {}, {}, set()
    for line in lines:
        m = RAW_OUTPUTS.fullmatch(line.rstrip())
        if m:
            n, fresh, total, ns, generated = map(int, m.groups())
            if n in frames:
                if n in rows:
                    duplicate.add(n)
                rows[n] = fresh, total, ns, generated
        m = PIXEL.search(line)
        if m:
            n, different, count = map(int, m.groups()[:3])
            if n in frames:
                if n in differences:
                    duplicate.add(n)
                differences[n] = (different,count)
    notes = []
    if not frames or any(n not in rows for n in frames):
        notes.append("raw Metal/new-draw interval missing")
    if any(n not in differences for n in frames):
        notes.append("pixel interval missing")
    if duplicate:
        notes.append("duplicate source records")
    if any(total != 60 or fresh > total or ns <= 0 or generated for fresh,total,ns,generated in rows.values()):
        notes.append("invalid counts or generated frames")
    if any(count != 60 or different > count for different,count in differences.values()):
        notes.append("invalid pixel counts")
    if notes:
        return {"complete": False, "frames": frames, "rejections": notes}
    fresh = sum(j[0] for j in rows.values())
    elapsed = sum(j[2] for j in rows.values())
    different = sum(j[0] for j in differences.values())
    rates = [j[0]*1e9/j[2] for j in rows.values()]
    blocks = {n: [rows[n][2], rows[n][0], differences[n][0]] for n in frames}
    precise = exact_draw_intervals(lines, frames[0]-59, frames[-1], [elapsed,fresh,different],
                                   require_previous=require_previous, blocks=blocks)
    return {"complete": not require_previous or precise["complete"],
            "frames": frames, "raw_new_game_draws": fresh, "metal_outputs":60*len(frames),
            "generated":0, "pixel_changes":different, "elapsed_seconds":elapsed/1e9,
            "new_draws_per_second":round(fresh*1e9/elapsed,3),
            "slowest_60_output_new_draws_per_second":round(min(rates),3),
            "pixel_changes_per_second":round(different*1e9/elapsed,3),
            "precise_intervals":precise,
            "note":"guest novel-render flags and image comparisons; not physical presentation"}

def wait_statistics(records, expected):
    """Average only observed intervals; missing items in an observed line are zero."""
    valid = {frame: values for frame, values in records.items() if values is not None}
    reasons = None
    if valid:
        names = sorted({name for values in valid.values() for name in values})
        reasons = {name: {"count_per_output": mean(values.get(name, (0, 0))[0] for values in valid.values()),
                          "ms_per_output": mean(values.get(name, (0, 0))[1] for values in valid.values())}
                   for name in names}
    return {"windows": len(valid), "missing_windows": sorted(expected - valid.keys()),
            "invalid_windows": sorted(frame for frame, values in records.items() if values is None),
            "complete": bool(expected and valid.keys() == expected), "reasons": reasons}


def measurement_is_complete(result, anchor):
    """Require every expected interval, not just a matching total sample count."""
    if anchor is None:
        return False
    expected = expected_frames(anchor)
    replay = result.get("replay", {})
    texture = result.get("sampled_texture_cache") or {}
    pixels = result.get("pixel_check") or {}
    def covers(frames):
        return bool(expected and len(frames) == len(expected) and set(frames) == expected)
    recorded = (result.get("encoding") or {}).get("frames", [])
    if recorded and (result.get("encode_thread") == 0 or not covers(recorded)):
        return False
    if result.get("encode_thread") == 1 and not recorded:
        return False
    batches = result.get("submission_batches") or {}
    batch_frames = batches.get("frames", [])
    if batch_frames and not covers(batch_frames):
        return False
    if result.get("sub_merge") == 1 and not batch_frames:
        return False
    if result.get("sub_merge") == 0 and (batch_frames or batches.get("observed_frames")):
        return False
    return bool(result.get("valid_window") and covers(replay.get("frames", [])) and
                covers(replay.get("geometry_frames", [])) and replay.get("missing_gpu_feedback_samples") == 0 and
                result.get("gnm_cpu_ms_per_job") is not None and covers(texture.get("frames", [])) and
                covers(pixels.get("full_window_frames", [])) and pixels.get("outputs_compared") == 60 * len(expected) and
                result.get("result_waits", {}).get("complete"))


def scanout_statistics(lines, expected):
    """Measure the VideoOut copy separately from replay and drawable feedback."""
    records = {}
    for line in lines:
        header = SCANOUT_LINE.match(line)
        if not header or int(header[1]) not in expected:
            continue
        frame = int(header[1])
        block = SCANOUT_BLOCK.fullmatch(header[2])
        # A queue choice is counted even if GPU timestamps are unavailable.
        # Require all 60 timings so the counts and averages cover the same copies.
        if frame in records or not block or int(block[4]) > 60:
            records[frame] = None
        else:
            records[frame] = (float(block[1]), float(block[2]), float(block[3]), int(block[4]))
    valid = [r for r in records.values() if r is not None]
    return {"complete": bool(expected and len(valid) == len(expected)),
            "missing_windows": sorted(expected - records.keys()),
            "invalid_windows": sorted(frame for frame, r in records.items() if r is None),
            "copies": 60 * len(valid),
            "independent_copies": sum(r[3] for r in valid) if valid else None,
            "queued_ms_per_copy": mean(r[0] for r in valid),
            "gpu_ms_per_copy": mean(r[1] for r in valid),
            "wakeup_ms_per_copy": mean(r[2] for r in valid)}


def presentation_statistics(lines, expected):
    """Bucket by callback delivery. Rate uses only positive drawable timestamps."""
    if not expected:
        return None
    start, end = min(expected)-59, max(expected)
    values = []
    for line in lines:
        match = PRESENTED.match(line)
        if match and start <= int(match[1]) <= end:
            values.append(float(match[2]))
    if not values:
        return None
    shown = sorted(value for value in values if value > 0)
    span = shown[-1] - shown[0] if shown else 0
    return {"callbacks": len(values), "confirmed": len(shown), "unconfirmed": len(values)-len(shown),
            "presented_per_second": round((len(shown)-1)/span, 3) if span else None,
            "note": "Drawable callbacks delivered during the sampled outputs. Display events may repeat images."}


def render_pass_costs(lines, jobs, window):
    """Rank whole passes by cumulative time per sampled job, including jobs without a hit."""
    marker = re.compile(r"^\[gnm-program\] F(\d+) (\d+) (\S+) ([0-9a-f]{16}) ")
    labels = {}
    for line in lines:
        if match := marker.match(line):
            key = int(match[1]), int(match[2])
            if key[0] in window:
                labels[key] = (match[3], match[4]) if key not in labels else None

    sampled = window.intersection(jobs)
    if not sampled:
        return None
    by_program, by_target = {}, {}
    unmatched = ambiguous = 0
    for job in sorted(sampled):
        # A missing counter can leave a hole. Never assign an encoder's
        # label to the following timestamp, or count an ambiguous slot twice.
        counts = Counter(enc.idx for enc in jobs[job])
        for enc in jobs[job]:
            if enc.kind != "R":
                continue
            if counts[enc.idx] != 1:
                ambiguous += 1
                continue
            target = (enc.w, enc.h, enc.colors, enc.cfmt if enc.colors else 0,
                      enc.dfmt if enc.depth else 0)
            by_target.setdefault(target, []).append(enc)
            label = labels.get((job, enc.idx))
            if not label:
                unmatched += 1
                continue
            by_program.setdefault((*target, *label), []).append(enc)

    def rank(groups):
        rows = []
        for (width, height, colors, color, depth, *label), passes in groups.items():
            row = dict(width=width, height=height, colors=colors, color_format=color,
                       depth_format=depth, passes=len(passes),
                       jobs_with_pass=len({p.frame for p in passes}),
                       draws_per_job=round(sum(p.draws for p in passes)/len(sampled), 3),
                       us_per_job=round(sum(p.us for p in passes)/len(sampled), 3))
            if label:
                row.update(marker=label[0], program=label[1])
            rows.append(row)
        return sorted(rows, key=lambda row: -row["us_per_job"])

    return {"sampled_jobs": len(sampled), "unmatched_render_passes": unmatched,
            "excluded_ambiguous_render_records": ambiguous,
            "by_target": rank(by_target), "by_program": rank(by_program),
            "note": "First-PS labels identify whole passes, which may use multiple programs. "
                    "Relaxed timestamp ranges may overlap."}


def segment_statistics(lines, expected):
    """Align counter samples to submission notices, never to late callback arrival."""
    if not expected or not any("[gpuprof] F" in line for line in lines):
        return None
    # The pin and parser ship with the renderer. Use its unmodified format
    # and reject gaps where either neighbouring timestamp was dropped.
    import runpy
    tools = Path(__file__).resolve().parents[1] / "packaging/ios/third_party/nxnative/dm/tools"
    jobs, _ = runpy.run_path(str(tools / "gpuprof.py"))["parse"](lines)
    begin, end = min(expected)-59, max(expected)
    submit = re.compile(r"^GNM submit (\d+) ")
    flip = 0
    window = set()
    for line in lines:
        if match := FLIP.search(line):
            flip = int(match[1])
        if begin <= flip <= end and (match := submit.match(line)):
            window.add(int(match[1]))
    after_depth, later = [], []
    for job, encoders in jobs.items():
        if job not in window:
            continue
        for a, b in zip(encoders, encoders[1:]):
            if a.idx+1 != b.idx or b.seg != a.seg+1:
                continue
            # This is a gap on the replay queue. Other GPU queues can run
            # concurrently, and relaxed Metal timestamps can overlap.
            ms = (b.start-a.start-a.us)/1000
            if a.seg:
                later.append(ms)
            elif (a.kind == "R" and not a.cfmt and a.dfmt == 260 and
                  (a.w, a.h) == (1280, 720) and a.draws >= 128):
                after_depth.append(ms)

    def pack(values):
        return {"samples": len(values), "median_ms": round(statistics.median(values), 3) if values else None}

    return {"after_initial_depth": pack(after_depth), "later_boundaries": pack(later),
            "render_pass_costs": render_pass_costs(lines, jobs, window)}


RECORD = re.compile(r"^Metal 4 record at (\d+): ([\d.]+) calls, ([\d.]+) ms encode CPU, "
                    r"([\d.]+) ms drain, ([\d.]+) drains, ([\d.]+) backpressure stalls per output")
BATCHES = re.compile(r"^Metal 4 batches at (\d+): (\d+(?:\.\d+)?) buffers, "
                     r"(\d+(?:\.\d+)?) commits, (\d+(?:\.\d+)?) saved, "
                     r"(\d+(?:\.\d+)?) held per output$")


def pass_split_policy(lines):
    """Distinguish the host setting from the value cached by Replay at startup."""
    actual = next((int(m[1]) for line in lines if (m := CORE_SPLIT.match(line))), None)
    host = next((m for line in lines if (m := HOST_SPLIT.search(line))), None)
    requested = int(host[2]) if host and host[2] != "upstream" else None
    # Older Mac executables only reported the host setting.
    match = actual == requested if actual is not None and requested is not None else None
    return {"device": host[1] if host else None, "host": requested, "effective": actual, "match": match}


def summarize(lines, anchor=None):
    """Analyze complete intervals inside the selected battle; keep failure scope explicit."""
    lines = list(lines)
    # Progress reports are cumulative. Keep the last observation even when
    # startup stopped before the game reached the battle.
    warmup = None
    for line in reversed(lines):
        if match := PSO_STARTUP.match(line):
            done, total, failed = map(int, match.groups())
            warmup = dict(done=done, total=total, failed=failed)
            break
    if anchor is None:
        anchor = anchor_from_lines(lines)
    if anchor is None:
        return {"anchor": None, "failures": ["battle anchor not observed"], "valid_window": False,
                "pso_startup": warmup}
    start, end = anchor + WINDOW_START, anchor + WINDOW_END
    expected = expected_frames(anchor)
    replay, geometry, textures, cpu = [], [], [], []
    replay_frames, geometry_frames, texture_frames, pixel_full_frames = [], [], [], []
    wait_records = {}
    recorded, batches, observed_batch_frames = [], [], []
    pixel_paths = set()
    previous_host = previous_cpu_frame = None
    host_count = host_seconds = host_drawn = 0.0
    pixel_count = pixel_outputs = pixel_seconds = pixel_readback_ms = 0.0
    host_intervals = {}
    frame = profile_frame = 0
    failures, pads, mobile_result = [], [], None
    policy = pass_split_policy(lines)
    fps_limit = next((int(m[1]) for line in lines if (m := FPS_LIMIT.match(line))), None)
    if policy["match"] is False:
        failures.append({"last_flip_notice": 0,
                         "message": f"Pass split mismatch: host={policy['host']} replay={policy['effective']}"})
    for line in lines:
        if line.startswith("Mac pixel comparison path: "):
            pixel_paths.add(line.split(": ", 1)[1].strip())
        m = FLIP.search(line)
        if m:
            frame = int(m.group(1))
        m = PAD.search(line)
        if m:
            pads.append({"frame": int(m.group(1)), "buttons": m.group(2).lower(),
                         "left": [int(m.group(3)), int(m.group(4))], "hold": int(m.group(5))})
        m = HOST.search(line)
        if m:
            host_frame, drawn, rate = int(m.group(1)), float(m.group(2)), float(m.group(3))
            if previous_host is not None and rate > 0 and host_frame > previous_host:
                host_intervals[host_frame] = (previous_host, (host_frame - previous_host) / rate)
            # A Host line covers the time since the preceding Host line. Only
            # use an entire interval; never attribute its intro part to battle.
            if previous_host is not None and previous_host + 1 >= start and host_frame <= end and rate > 0:
                count = host_frame - previous_host
                if count > 0:
                    seconds = count / rate
                    host_count += count
                    host_seconds += seconds
                    host_drawn += drawn * seconds
            previous_host = host_frame
        m = PIXEL.search(line)
        if m:
            n, different, count = map(int, m.groups()[:3])
            interval = host_intervals.get(n)
            if (interval and interval[0] + 1 >= start and n <= end and
                    n - interval[0] == count and count > 0):
                pixel_count += different
                pixel_outputs += count
                pixel_seconds += interval[1]
                pixel_readback_ms += float(m.group(5)) * count
                if count == 60 and n in expected:
                    pixel_full_frames.append(n)
        m = REPLAY.search(line)
        if m:
            n = int(m.group(1))
            profile_frame = max(profile_frame, n)
            if n - 59 >= start and n <= end:
                replay.append(tuple(map(float, m.groups()[1:])))
                replay_frames.append(n)
        m = RECORD.search(line)
        if m and int(m.group(1)) in expected:
            recorded.append(tuple(map(float, m.groups())))
        m = BATCHES.search(line)
        if m:
            n = int(m.group(1))
            observed_batch_frames.append(n)
            if n in expected:
                batches.append((n, *map(float, m.groups()[1:])))
        m = GEOMETRY.search(line)
        if m and profile_frame - 59 >= start and profile_frame <= end:
            geometry.append((float(m.group(1)), float(m.group(2)), float(m.group(3)), int(m.group(4))))
            geometry_frames.append(profile_frame)
        m = TEXTURES.search(line)
        if m and int(m.group(1)) - 59 >= start and int(m.group(1)) <= end:
            textures.append(tuple(map(float, m.groups()[1:])))
            texture_frames.append(int(m.group(1)))
        m = WAIT_LINE.search(line)
        if m and int(m.group(1)) in expected:
            n, fields = int(m.group(1)), m.group(2).split()
            values = {}
            for field in fields:
                item = WAIT_ITEM.fullmatch(field)
                if not item or item.group(1) in values:
                    values = None
                    break
                values[item.group(1)] = (float(item.group(2)), float(item.group(3)))
            # Duplicate or malformed records cannot prove that window's data.
            wait_records[n] = values if n not in wait_records else None
        m = CPU.search(line)
        if m:
            # CPU samples span the previous 60 jobs, a different window from
            # outputs. Include only when both reporting boundaries are inside.
            if previous_cpu_frame is not None and previous_cpu_frame >= start and frame <= end:
                cpu.append(float(m.group(1)))
            previous_cpu_frame = frame
        m = RESULT.search(line)
        if m:
            mobile_result = {"code": int(m.group(1)), "pending": m.group(2), "error": m.group(3)}
            if m.group(3) or (m.group(2) and m.group(2) != "End of bounded run"):
                failures.append({"last_flip_notice": frame, "message": line.strip()})
        elif FAIL.search(line):
            failures.append({"last_flip_notice": frame, "message": line.strip()})
    texture = None
    if textures:
        hits = sum(x[0] for x in textures)
        misses = sum(x[1] for x in textures)  # log labels _misses as "uploads"
        texture = {"hits_per_output": mean(x[0] for x in textures),
                   "misses_per_output": mean(x[1] for x in textures),
                   "hit_fraction": round(hits / (hits + misses), 4) if hits + misses else None,
                   "uploaded_mib_per_output": mean(x[2] for x in textures),
                   "stale_per_output": mean(x[3] for x in textures),
                   "untracked_per_output": mean(x[4] for x in textures),
                   "evictions_per_output": mean(x[5] for x in textures),
                   "cached_mib": mean(x[6] for x in textures), "windows": len(textures), "frames": texture_frames}
    return {"anchor": anchor, "pass_split_policy": policy, "fps_limit": fps_limit,
            "pso_startup": warmup,
            "window": {"first_output": start, "last_output": end,
            "complete": profile_frame >= end},
            "rates": {"host_rendered_slot_flag_fps": round(host_drawn / host_seconds, 3) if host_seconds else None,
                      "metal_output_per_second": round(host_count / host_seconds, 3) if host_seconds else None,
                      "sample_seconds": round(host_seconds, 3),
                      "note": "host flag and Metal outputs, not unique images or physical display FPS"},
            "pixel_check": {"paths": sorted(pixel_paths),
                            "different_outputs_per_second": round(pixel_count / pixel_seconds, 3) if pixel_seconds else None,
                            "different_outputs": int(pixel_count), "outputs_compared": int(pixel_outputs),
                            "full_window_frames": pixel_full_frames,
                            "readback_and_compare_ms_per_output": round(pixel_readback_ms / pixel_outputs, 3) if pixel_outputs else None,
                            "note": "pixel differences are not game-draw FPS; comparison overhead is included in the measured run"},
            "scanout": scanout_statistics(lines, expected),
            "display": presentation_statistics(lines, expected),
            "raw_720": raw_720_receipt(lines,anchor),
            "replay": {"gpu_feedback_ms_per_output": mean(x[0] for x in replay),
                       "worker_wait_ms_per_output": mean(x[1] for x in replay),
                       "passes_per_output": mean(x[2] for x in replay),
                       "commits_per_output": mean(x[3] for x in replay),
                       "draws_per_output": mean(x[0] for x in geometry),
                       "wait_slot_calls_per_output": mean(x[1] for x in geometry),
                       "wait_result_calls_per_output": mean(x[2] for x in geometry),
                       "missing_gpu_feedback_samples": sum(x[3] for x in geometry) if geometry else None,
                       "geometry_windows": len(geometry), "geometry_frames": geometry_frames,
                       "windows": len(replay), "frames": replay_frames},
            "result_waits": wait_statistics(wait_records, expected),
            "segment_intervals": segment_statistics(lines, expected),
            "encoding": {"frames": [int(r[0]) for r in recorded],
                         **{key: mean(r[i] for r in recorded) for i, key in enumerate((
                             "calls", "cpu_ms", "drain_ms", "drains", "backpressure_stalls"), 1)}},
            "submission_batches": {"frames": [r[0] for r in batches],
                                   "observed_frames": observed_batch_frames,
                                   **{key: mean(r[i] for r in batches) for i, key in enumerate((
                                       "buffers_per_output", "commits_per_output", "saved_per_output",
                                       "held_per_output"), 1)}},
            "gnm_cpu_ms_per_job": mean(cpu), "gnm_cpu_windows": len(cpu),
            "sampled_texture_cache": texture, "input_acknowledgements": pads,
            "failures_entire_log": failures, "mobile_result": mobile_result,
            "valid_window": bool(profile_frame >= end and replay and host_seconds)}


# One native-endian local datagram. The child polls it from the output
# callback without touching storage. See BenchPad.h.
PAD_PACKET = struct.Struct("=6I")


def write_pad(channel, buttons, hold, x, y):
    packet = PAD_PACKET.pack(int(buttons, 16), hold, x, y, 128, 128)
    if channel.send(packet) != len(packet):
        raise OSError("incomplete benchmark pad message")


class Controller:
    def __init__(self, channel, tolerance=0, *, credits_movie=False):
        self.credits_movie = credits_movie
        self.credits_skipped = False
        self.channel, self.tolerance = channel, tolerance
        self.frame = 0
        self.credits = self.opening = False
        self.stage = 0
        self.previous = self.skip = self.anchor = None
        self.pending = None
        self.pre = self.battle = 0
        self.error = None
        self.issued = []
        self.skipped = []
        self.cancel_remaining_prelude = False

    def skip_prelude_from(self, first):
        for index in range(first, len(PRELUDE)):
            offset = PRELUDE_REFERENCE_OFFSETS[index]
            self.skipped.append({"phase": "prelude", "reference_offset": offset,
                                 "reference_frame": self.anchor + offset,
                                 "reason": "battle anchor arrived before this pre-anchor input"})
        self.pre = len(PRELUDE)

    def action(self):
        if self.stage < 4:
            offset, *command = INTRO[self.stage]
            if self.stage == 1 and not self.credits or self.stage == 3 and not self.opening:
                return None
            target = offset if self.stage == 0 else self.previous + offset
            # The full data set plays an extra movie before the menu. The
            # first Circle dismisses it. Wait for a fresh menu input window.
            if self.stage == 1 and self.credits_movie and not self.credits_skipped:
                return (target, command, "credits")
            return (target, command, "intro")
        if self.pre < len(PRELUDE):
            offset, *command = PRELUDE[self.pre]
            return (self.skip + offset, command, "prelude")
        if self.anchor is not None and self.battle < len(BATTLE):
            offset, *command = BATTLE[self.battle]
            return (self.anchor + offset, command, "battle")
        return None

    def feed(self, line):
        if self.error:
            return
        self.credits |= "OPENINGCREDITS" in line
        self.opening |= "OPENINGINT" in line
        m = FLIP.search(line)
        if m:
            self.frame = int(m.group(1))
        m = SUBMIT.search(line)
        if m and self.anchor is None and self.frame >= 1900 and int(m.group(1)) >= 1_000_000:
            self.anchor = self.frame
            if self.pre < len(PRELUDE):
                # A command already visible to the guest cannot be safely
                # retracted. Let it acknowledge, then discard remaining past
                # presses. Never delay the anchor-relative battle schedule to
                # replay them at a different point in the fight.
                if self.pending and self.pending[2] == "prelude":
                    self.cancel_remaining_prelude = True
                else:
                    self.skip_prelude_from(self.pre)
        m = PAD.search(line)
        if m:
            if not self.pending:
                self.error = "unexpected pad acknowledgement"
                return
            target, (buttons, hold, x, y), phase = self.pending
            actual = int(m.group(1))
            observed = (int(m.group(2), 16), int(m.group(5)), int(m.group(3)), int(m.group(4)))
            expected = (int(buttons, 16), hold, x, y)
            if observed != expected:
                self.error = f"pad mismatch: expected {expected}, observed frame {actual} {observed}"
                return
            entry = {"phase": phase, "target": target, "actual": actual,
                     "deviation_from_target": actual - target, "command": list(expected)}
            if phase == "intro":
                entry["reference_frame"] = INTRO_REFERENCE_FRAMES[self.stage]
                entry["deviation_from_reference"] = actual - entry["reference_frame"]
            elif phase == "prelude":
                entry["reference_offset"] = PRELUDE_REFERENCE_OFFSETS[self.pre]
            elif phase == "battle":
                entry["reference_offset"] = BATTLE[self.battle][0]
            self.issued.append(entry)
            self.pending = None
            if phase == "credits":
                self.credits_skipped = True
                self.previous = actual
            elif phase == "intro":
                self.previous = actual
                self.stage += 1
                if self.stage == 4:
                    self.skip = actual
            elif phase == "prelude":
                self.pre += 1
                if self.cancel_remaining_prelude:
                    self.skip_prelude_from(self.pre)
            else:
                self.battle += 1
        action = self.action()
        if action and not self.pending and self.frame >= action[0] - 1:
            target, (buttons, hold, x, y), phase = action
            write_pad(self.channel, buttons, hold, x, y)
            self.pending = action


def check_benchmark_binary(binary):
    required = {b"G3_BENCH_NO_AUTO_CAPTURE", b"G3_BENCH_PAD_SOCKET"}
    with open(binary, "rb") as f:
        tail = b""
        while chunk := f.read(1024 * 1024):
            data = tail + chunk
            required = {key for key in required if key not in data}
            if not required:
                return
            tail = data[-64:]
    missing = ", ".join(sorted(key.decode() for key in required))
    raise ValueError(f"rebuild play-test for the battle benchmark, missing {missing}")


def graph_trigger_job(directory, minimum, program):
    pattern = re.compile(r"^\[graph-trigger\] ps=([0-9a-f]{16}) job=(\d+)$")
    with (directory / "play.log").open(encoding="utf-8", errors="replace") as log:
        markers = [m.groups() for line in log if (m := pattern.fullmatch(line.rstrip()))]
    if len(markers) != 1 or markers[0][0] != program or int(markers[0][1]) < minimum:
        raise ValueError("missing, mismatched or repeated frame graph shader trigger")
    first = int(markers[0][1])+1
    with (directory / "frame-graph.trace").open(encoding="utf-8") as trace:
        boundaries = [line.rstrip() if line.startswith("job ") else "seal" for line in trace
                      if line.startswith("job ") or re.fullmatch(r"seal \d+\n?", line)]
    if boundaries != [tag for job in range(first, first+6) for tag in (f"job {job}", "seal")]:
        raise ValueError("expected six complete jobs after the matching shader")
    return first


def benchmark_environment(user, directory, *, fps_limit=None):
    # In particular, inherited pad replay/record or shader capture settings
    # would add input or write artifacts outside the requested directory.
    prefixes = ("G3_", "GOW3_", "PS4_GNM_", "DM_", "DYLD_")
    env = {key: value for key, value in os.environ.items() if not key.startswith(prefixes)}
    env.update(G3_GNM_TRACE="1", G3_METAL_STATS="1", G3_CAPTURE_INTERVAL="0",
               G3_BENCH_NO_AUTO_CAPTURE="1", GOW3_GPU_USER_DIR=str(user), TMPDIR=str(directory))
    if fps_limit is not None:
        env["G3_MAC_FPS_LIMIT"] = str(fps_limit)
    return env


USAGE_MODE = re.compile(r"^G3 texuse mode requested=([a-z-]+) actual=([a-z-]+) reason=([A-Za-z0-9-]+) apple5=([01])$")
USAGE_STATS = re.compile(r"^G3 texuse stats ((?:[a-z_]+=\d+ ?)+)$")


def texture_usage_records(lines):
    mode, stats, diagnostic_count = [], None, 0
    for line in lines:
        if match := USAGE_MODE.match(line.strip()):
            requested, actual, reason, apple5 = match.groups()
            mode.append(dict(requested=requested, actual=actual, reason=reason, apple5=apple5=="1"))
        elif match := USAGE_STATS.match(line):
            stats = {parts[0]: int(parts[1]) for part in match[1].split() if (parts:=part.split("="))}
        elif line.startswith("G3 texuse alloc "):
            diagnostic_count += 1
    return {"selection": mode[0] if len(mode)==1 else None, "counters":stats,
            "selection_records":len(mode), "allocation_diagnostics":diagnostic_count}


class FixedController(Controller):
    """Wait for the full movie menu and its first loaded combat prelude."""
    ready = None
    intro_stream = False

    def action(self):
        if self.stage == 3 and not self.opening and self.frame >= self.previous + 210:
            self.stage = 2
        if self.stage == 2:
            return self.previous + 180, ["2000", 6, 128, 128], "intro"
        if self.stage == 4 and not self.anchor and self.pre < len(PRELUDE):
            if self.ready is None:
                return None
            target, command, phase = super().action()
            return max(target, self.ready + 3 + self.pre * 10), command, phase
        return super().action()

    def feed(self, line):
        if self.stage == 4 and not self.anchor and self.frame > self.skip + 12000:
            self.error = "first battle DCB did not follow opening skip"
            return
        if self.stage == 4 and not self.anchor and self.ready is None:
            # The original prelude moves from 22 to 23 host passes, but
            # direct depth removes one from both. Anchor to the two guest
            # seven-DCB sequences instead. The alternating buffer sizes
            # precede the first battle by the same interval on either path.
            if re.match(r"^GNM submit \d+ dcb=7 bytes=(31688|31824)\b", line):
                self.intro_stream = True
            elif self.intro_stream and re.match(r"^GNM submit \d+ dcb=7 bytes=(40244|40380)\b", line):
                self.ready = self.frame + 85
        super().feed(line)


# Exact byte counts for the untimed plane comparisons. The two particle
# controls check the same colors and D32. Only the depth join includes S8.
FIXED_POST_BYTES = {
    "grade": 1280*720*4,
    "output": 1280*720*4,
    "exposure": 73*4,
    "fills": 640*360*8,
    "particles": 640*360*12,
    "particle-depth": 640*360*13,
    "overlay": 1280*720*13,
    "overlay-prefix": 1280*720*13,
    "quads": 1280*720*8,
    "quad-pass": 1280*720*8,
    "shadow-pass": 2048*2048*5,
    "mesh": 0, "mesh-lod0": 0,  # Variable planes and counting slots per encoder.
}


def fixed_receipt(lines, window, control=None):
    """Accept every requested job, including the no-ray A/A controls, or fail."""
    start, stride, count, groups = window
    depth = control in ("depth", "depth-aa")
    mesh = control in ("mesh", "mesh-lod0")
    events = []
    direct = Counter()
    for line in lines:
        if line.startswith("fixed "):
            events.append(line.strip())
        if m := re.match(r"VideoOut guest-eop job=(\d+) .*?directMatch=(\d+)\b", line):
            direct[int(m[1])] += 1 if m[2] == "1" else 2
    stream = iter(events)

    def take(pattern):
        text = next(stream, "")
        if not (match := re.fullmatch(pattern, text)):
            raise ValueError(f"incomplete or invalid fixed replay at {text!r}, expected {pattern}")
        return match

    anchor = int(take(rf"fixed anchor=(\d+) start={start} stride={stride} count={count} groups={groups}")[1])
    order = "AB" + "".join("BAAB" if i % 2 else "ABBA" for i in range(groups))
    if control in ("isolate", "verify", "depth-aa"):
        order = ("RA" if control == "isolate" else "AA") * (1 + 2*groups)
    frames = []
    for k in range(count):
        job = anchor + start + k * stride
        header = take(rf"fixed frame={job} commands=(\d+) buffers=(\d+) passes=(\d+) draws=(\d+) "
                      r"dispatches=(\d+) writes=(\d+)")
        commands, buffers, passes, draws, dispatches, writes = map(int, header.groups())
        if direct[job] != 1 or not all((buffers, passes, draws, writes)) or commands < draws + passes + dispatches:
            raise ValueError(f"missing complete frame or unique direct output for job {job}")
        timings = []
        variants = set()
        raw = []
        for i, arm in enumerate(order):
            if arm == "R":
                row = take(rf"fixed raw={job} index={i} repeat=(\d+) live=(\d+)")
                repeat, live = map(int, row.groups())
                if max(repeat, live) > 921600 or (not i and repeat):
                    raise ValueError("invalid original pixel counts")
                raw.append(dict(repeat=repeat, live=live))
                continue
            row = take(rf"fixed sample={job} index={i} arm={arm} variants=(\d+) ms=(\d+\.\d+) equal=921600")
            variants.add(int(row[1]))
            ms = float(row[2])
            if not 0 < ms < 1000:
                raise ValueError("invalid GPU feedback")
            timings.append(ms)
        if depth:
            row = take(rf"fixed depth={job} resolves=(\d+) motion=(\d+) linear=(\d+) bytes=(\d+) colorViews=(\d+)")
            resolves, motion, linear, checked, views = map(int, row.groups())
            binds = int(take(rf"fixed end={job} sceneBindings=([01])")[1])
            total = motion + linear
            if (views != 3*binds or variants != {total} or total > min(passes, draws) or resolves > min(total, dispatches)
                    or checked != (motion*640*360 + linear*1280*720)*9):
                raise ValueError(f"inconsistent direct depth comparison for job {job}")
        elif control in FIXED_POST_BYTES:
            name = "passes" if mesh else "copies" if control == "grade" else "joins"
            suffix = r" indexed=([01]) dual=([01])" if control == "particles" else ""
            count_pattern = r"(\d+)" if mesh or control in ("overlay", "overlay-prefix", "quads", "quad-pass", "shadow-pass") else "([01])"
            if control in ("overlay", "overlay-prefix"):
                suffix = r" single=(\d+) dual=(\d+)"
            elif control == "quads":
                suffix = r" draws=(\d+) dual=(\d+)"
            elif mesh:
                suffix = r" draws=(\d+) fields=(\d+) depth=(\d+) color=(\d+) stencil=(\d+) queries=(\d+)"
            elif control == "quad-pass":
                suffix = r" dual=(\d+)"
            row = take(rf"fixed {control}={job} {name}={count_pattern} bytes=(\d+) colorViews=(\d+)" + suffix)
            changes, checked, views, *steps = map(int, row.groups())
            expected_bytes = changes*FIXED_POST_BYTES[control]
            if control == "quads":
                quads, dual = steps
                if bool(changes) != bool(quads) or not dual <= changes <= min(quads, passes) or quads > draws:
                    raise ValueError(f"invalid interleaved quad counts for job {job}")
                expected_bytes += dual*1280*720*5
            elif mesh:
                mesh_draws, fields, z_pixels, color_pixels, stencil_pixels, queries = steps
                if (not changes <= min(passes, mesh_draws) or not mesh_draws <= draws or
                        not mesh_draws <= fields <= 11*mesh_draws or queries > draws or
                        bool(changes) != bool(mesh_draws) or bool(changes) != bool(z_pixels) or
                        z_pixels < max(changes, color_pixels, stencil_pixels) or (not changes and queries)):
                    raise ValueError(f"invalid mesh inputs for job {job}")
                expected_bytes = 4*(z_pixels+color_pixels)+stencil_pixels+8*queries
            elif control == "shadow-pass":
                if changes > min(passes, draws//2):
                    raise ValueError(f"invalid shadow scheduling cuts for job {job}")
            elif control == "quad-pass":
                dual, = steps
                if not dual <= changes <= min(passes, draws//2):
                    raise ValueError(f"invalid quad scheduling cuts for job {job}")
                expected_bytes += dual*1280*720*5
            elif control in ("overlay", "overlay-prefix"):
                single, dual = steps
                if (bool(changes) != bool(single) or not changes <= single <= changes+dual or dual > single
                        or changes > passes or changes+single+dual > draws):
                    raise ValueError(f"invalid overlay boundaries for job {job}")
            elif steps:
                indexed, dual = steps
                if not dual <= indexed <= changes or draws < 2*changes + indexed:
                    raise ValueError(f"invalid particle boundaries for job {job}")
            binds = int(take(rf"fixed end={job} sceneBindings=([01])")[1])
            if control == "fills" and changes and draws < 2:
                raise ValueError(f"missing fill strips for job {job}")
            if control == "particle-depth" and changes and draws < 3:
                raise ValueError(f"missing depth or color strips for job {job}")
            if views != 3*binds or variants != {changes} or checked != expected_bytes:
                raise ValueError(f"inconsistent {control} comparison for job {job}")
            if control == "exposure" and changes and min(passes, draws) < 2:
                raise ValueError(f"missing exposure reductions for job {job}")
            if control == "output" and changes and min(buffers, passes, draws) < 2:
                raise ValueError(f"missing split output passes for job {job}")
        elif control == "motion":
            row = take(rf"fixed motion={job} joins=(\d+) bytes=(\d+) inputs=(\d+),(\d+),(\d+)")
            joins, checked, *inputs = map(int, row.groups())
            binds = int(take(rf"fixed end={job} sceneBindings=([01])")[1])
            if (variants != {joins} or joins != sum(inputs) or joins > passes
                    or 2*joins > draws or checked != joins*640*360*9):
                raise ValueError(f"inconsistent motion attachment checks for job {job}")
        elif control == "loads":
            keys = ("fill", "motion", "depth", "output", "composite", "rays", "filters")
            row = take(rf"fixed loads={job}" + "".join(rf" {key}=(\d+)" for key in keys) + r" checked=(\d+)")
            loads = dict(zip(keys, map(int, row.groups()[:-1]), strict=True))
            checked = int(row.groups()[-1])
            total = sum(loads.values())
            binds = int(take(rf"fixed end={job} sceneBindings=([01])")[1])
            if (variants != {total} or total > passes or checked < total + loads["composite"]
                    or loads["composite"] > binds or bool(total) != bool(checked) or (binds and not total)):
                raise ValueError(f"inconsistent load action counts for job {job}")
        else:
            take(rf"fixed end={job} sceneBindings=1")
        if control in ("isolate", "verify"):
            if variants != {0}:
                raise ValueError("unexpected ray pipeline during scene control")
            frames.append(dict(job=job, draws=draws, raw=raw))
            continue
        if control == "depth-aa":
            frames.append(dict(job=job, draws=draws, resolves=resolves, motion=motion, linear=linear, color_views=views,
                               variants=total, attachment_bytes=checked, scene_bindings=binds))
            continue
        if control not in ("loads", "motion", "depth", *FIXED_POST_BYTES) and (
                len(variants) != 1 or not variants <= {0, 5}):
            raise ValueError(f"inconsistent or incomplete ray pipeline sequence for job {job}")
        pairs = []
        for i in range(2, len(order), 4):
            pairs.append([statistics.mean(timings[j] for j in range(i, i+4) if order[j] == arm) for arm in "AB"])
        frames.append(dict(job=job, commands=commands, buffers=buffers, passes=passes, draws=draws,
                           dispatches=dispatches, writes=writes, variants=variants.pop(), times_ms=timings,
                           a_ms=statistics.mean(a for a, b in pairs), b_ms=statistics.mean(b for a, b in pairs),
                           paired_saved_ms=statistics.median(a-b for a, b in pairs)))
        if control == "depth":
            frames[-1].update(resolves=resolves, motion=motion, linear=linear, color_views=views,
                              attachment_bytes=checked, scene_bindings=binds)
        elif control in FIXED_POST_BYTES:
            frames[-1].update(color_views=views, attachment_bytes=checked, scene_bindings=binds)
            if control in ("overlay", "overlay-prefix"):
                frames[-1].update(single=single, dual=dual)
            elif control == "quads":
                frames[-1].update(quads=quads, dual=dual)
            elif mesh:
                frames[-1].update(mesh_draws=mesh_draws, fields=fields, depth_pixels=z_pixels,
                                  color_pixels=color_pixels, stencil_pixels=stencil_pixels, queries=queries)
            elif control == "quad-pass":
                frames[-1].update(dual=dual)
            elif steps:
                frames[-1].update(indexed=indexed, dual=dual)
        elif control == "motion":
            frames[-1].update(motion_inputs=inputs, attachment_bytes=checked, scene_bindings=binds)
        elif control == "loads":
            frames[-1].update(loads=loads, attachment_pixels=checked, scene_bindings=binds)
    if next(stream, None) is not None:
        raise ValueError("unexpected extra fixed replay records")

    if control in ("isolate", "verify"):
        repeats = [row["repeat"] for f in frames for row in f["raw"][1:]]
        return dict(anchor=anchor, order=order, frames=frames,
                    verified_pixels=order.count("A")*count*921600, raw_repeats=len(repeats),
                    changed_repeats=sum(bool(n) for n in repeats), changed_pixels=sum(repeats))

    if depth and not any(f["resolves"] and f["motion"] and f["linear"] and f["scene_bindings"] for f in frames):
        raise ValueError("no depth resolve with both scene consumers")
    if control == "depth-aa":
        return dict(anchor=anchor, order=order, frames=frames, verified_pixels=len(order)*count*921600)
    if control in FIXED_POST_BYTES and not any(f["variants"] and f["scene_bindings"] for f in frames):
        raise ValueError(f"no eligible {control} pass in a scene")
    if control == "mesh-lod0" and not any(f["color_pixels"] and f["scene_bindings"] for f in frames):
        raise ValueError("no mesh color pass in the level-zero diagnostic")
    if control == "particles" and not any(f["indexed"] and f["scene_bindings"] for f in frames):
        raise ValueError("no joined particle draws in a scene")
    if control == "motion" and not any(f["variants"] and f["scene_bindings"] for f in frames):
        raise ValueError("no joined motion pass in a scene")
    if control == "loads" and not any(frame["scene_bindings"] for frame in frames):
        raise ValueError("no main scene in load comparison")

    def aggregate(rows):
        if not rows:
            return None
        a = statistics.mean(f["a_ms"] for f in rows)
        b = statistics.mean(f["b_ms"] for f in rows)
        return dict(frames=len(rows), timed_per_arm=len(rows)*groups*2, a_ms=a, b_ms=b, saved_ms=a-b,
                    time_reduction_pct=100*(a-b)/a, gpu_rate_delta_pct=100*(a/b-1),
                    median_paired_saved_ms=statistics.median(f["paired_saved_ms"] for f in rows),
                    faster_frames=sum(f["b_ms"] < f["a_ms"] for f in rows))

    result = dict(anchor=anchor, order=order, warmup_per_frame=2, verified_pixels=len(order)*count*921600,
                  all_frames=aggregate(frames), active=aggregate([f for f in frames if f["variants"]]),
                  control=aggregate([f for f in frames if not f["variants"]]), frames=frames)
    if control == "particles":
        # Both colors and Z were inspected even when no indexed draw joined.
        result["particle_passes"] = dict(
            fills_only=aggregate([f for f in frames if f["variants"] and not f["indexed"]]),
            single_only=aggregate([f for f in frames if f["indexed"] and not f["dual"]]),
            dual=aggregate([f for f in frames if f["dual"]]))
    return result


def fixed_environment(binary, shaders, pair, variant, config):
    if b"G3_FIXED_REPLAY" not in binary.read_bytes():
        raise ValueError("fixed replay requires G3_EOP_PROBE_BUILD=1")
    env = dict(G3_EOP_TRACE="1", G3_FIXED_REPLAY=":".join(map(str, config)), DM_NVN_SUB_MERGE="0",
               G3_SCENE_SIZE="1280x720", G3_SCENE_DYNAMIC="0", G3_TEST_VIEWPORT="1280x720")
    original = plistlib.loads(pair.read_bytes())
    images = [(shaders, original)]
    if variant:
        image, other_pair = (Path(name).resolve(strict=True) for name in variant)
        grey = plistlib.loads(other_pair.read_bytes())
        for key in ("programs", "display", "native", "functions"):
            if original[key] != grey[key]:
                raise ValueError(f"fixed replay package mismatch in {key}")
        if original["library"] == grey["library"]:
            raise ValueError("fixed replay needs a different guest library")
        images.append((image, grey))
        env.update(G3_RAY_LIBRARY=str(image), G3_FIXED_PAIR=str(other_pair))
    for path, pins in images:
        if file_sha256(path) != pins["shader_image_sha256"].hex():
            raise ValueError(f"fixed replay package hash mismatch: {path}")
    return env


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


PS4_NATIVE_EXPERIMENT = {
    "index-range": "G3_INDEX_RANGE_MEMO", "index-stats": "G3_INDEX_RANGE_STATS",
    "gpu-detile": "G3_MATERIAL_GPU_DETILE", "detile-stats": "G3_MATERIAL_DETILE_STATS",
    "shadow-pass": "G3_SHADOW_PASS", "mesh-color": "G3_MESH_COLOR",
    "copy-chain": "G3_PS4_COPY_CHAIN", "compute-pair": "G3_PS4_COMPUTE_PAIR",
}


def pso_audit_receipt(lines, result, milestones, seed, capture, pins):
    """Audit demand against the shipped seed, independent of archive hits."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
    try:
        import pso_seed
        from update_pso_manifest import coverage
    finally:
        sys.path.pop(0)
    digest = pso_seed.authenticate(seed, pins)
    sid = pins["shader_id"]
    base = pso_seed.parse(seed, pso_seed.SEED_MAGIC, sid)
    rows = pso_seed.parse(capture, pso_seed.CAPTURE_MAGIC, sid)
    if not base or not rows:
        raise ValueError("empty seed or portable pipeline capture")
    records = {}
    raw = result["raw_720"]
    end = raw["frames"][-1]
    anchor = result["anchor"]
    times = {}
    stages = []
    flip = None
    for line in lines:
        if match := FLIP.match(line):
            flip = int(match[1])
        if line.startswith("pso-audit-stage "):
            stage = re.fullmatch(r"pso-audit-stage kind=(\w+) warm=([01]) ok=([01]) ns=(\d+)", line.rstrip())
            if not stage:
                raise ValueError("malformed PSO stage timing")
            stages.append(dict(last_logged_flip=flip, kind=stage[1], warm=bool(int(stage[2])),
                               ok=bool(int(stage[3])), ns=int(stage[4])))
        for key in ("pso-archive-plan", "pso-archive-prep", "pso-compile-session", "shader-live-session"):
            if line.startswith(key + " "):
                if key in records:
                    raise ValueError(f"duplicate {key}")
                records[key] = dict((k, int(v)) for k,v in re.findall(r"(\w+)=(\d+)", line))
        if match := EXACT_OUTPUT.fullmatch(line.rstrip()):
            frame, ns, drawn, changed, generated = map(int, match.groups())
            if end-720 < frame <= end or anchor < frame <= anchor+660:
                if frame in times or not ns or not drawn or generated:
                    raise ValueError("invalid PSO audit output")
                times[frame] = ns
    def hitches(first, last):
        ns = [times[i] for i in range(first, last+1) if i in times]
        if len(ns) != last-first+1:
            raise ValueError("incomplete PSO audit window")
        return dict(first=first, last=last, longest_ms=round(max(ns)/1e6, 3),
                    over_60hz=sum(t*60 > 10**9 for t in ns),
                    over_30hz=sum(t*30 > 10**9 for t in ns),
                    over_50ms=sum(t > 50_000_000 for t in ns))

    if not raw["complete"] or not raw["precise_intervals"]["complete"]:
        raise ValueError("incomplete PSO audit window")
    plan = records.get("pso-archive-plan", {})
    prep = records.get("pso-archive-prep", {})
    if (plan.get("seed") != len(base) or plan.get("archive") != 1 or
            any(plan.get(k) != 0 for k in ("invalid", "user", "indexed")) or
            plan.get("pending") != plan.get("unique") or plan.get("pending") != len(base) or
            prep.get("failed") != 0 or prep.get("verified") != plan["pending"] or
            prep.get("compiled") != plan["pending"] or prep.get("recovered") != 0 or
            records.get("pso-compile-session", {}).get("prep") != len(base) or
            not {"warm", "demand", "unkeyed"} <= records["pso-compile-session"].keys() or
            not {"translatedVS", "translatedPS"} <= records.get("shader-live-session", {}).keys()):
        raise ValueError("missing session statistics or incomplete cold archive preparation")
    if not 0 < milestones.get("prep_s", 0) <= milestones.get("first_flip_s", 0):
        raise ValueError("missing PSO startup timing")
    return dict(seed_sha256=digest, capture_sha256=hashlib.sha256(capture).hexdigest(),
                coverage=coverage([base, rows]), startup=milestones, sessions=records,
                entry=hitches(anchor+1, anchor+660), battle=hitches(end-719, end), slow_stages=stages)


def run(args):
    sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
    with sender, receiver:
        return run_connected(args, sender, receiver)


def run_connected(args, sender, receiver):
    binary, rom, shaders, pair, bundle = [Path(x).resolve() for x in
                                         (args.binary, args.rom, args.shaders, args.pair, args.bundle)]
    for p in (binary, rom, shaders, pair):
        if not p.is_file():
            raise ValueError(f"missing file: {p}")
    if not bundle.is_dir():
        raise ValueError(f"missing bundle directory: {bundle}")
    check_benchmark_binary(binary)
    directory = Path(args.run_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.iterdir()):
        raise ValueError("run directory must be empty; existing data was not changed")
    user = directory / "User"
    user.mkdir()
    env = benchmark_environment(user, directory, fps_limit=args.fps_limit)
    milestones = {}
    if args.pso_audit:
        home = directory / "PSOHome"
        home.mkdir()
        env.update(CFFIXED_USER_HOME=str(home), G3_PSO_MANIFEST="1", G3_PSO_ARCHIVE="1",
                   G3_PSO_CAPTURE_SEED="1", G3_LIVE_PSO_TRACE="1",
                   G3_SCENE_SIZE="1280x720", G3_SCENE_DYNAMIC="0", G3_TEST_VIEWPORT="1280x720",
                   GOW3_NO_MSAA=str(int(args.single_sample)), DM_NVN_SUB_MERGE="0")
    for name in getattr(args, "ps4_native_feature", ()):
        env[PS4_NATIVE_EXPERIMENT[name]] = "1"
    if args.texture_usage is not None:
        env["G3_TEXTURE_USAGE"] = args.texture_usage
    if args.trace_texture_usage:
        env["G3_TEXTURE_USAGE_TRACE"] = "1"
    if args.window:
        env['G3_MAC_WINDOW'] = '1'
    if args.batch_query_post:
        env['G3_BATCH_QUERY_POST'] = '1'
    if args.optimize_materials:
        env['G3_OPTIMIZE_MATERIALS'] = '1'
    if args.exact_query_spans:
        env['G3_EXACT_QUERY_SPANS'] = '1'
    if args.trace_query_spans:
        env['G3_TRACE_QUERY_SPANS'] = '1'
    if args.encode_thread is not None:
        env["DM_NVN_ENC_THREAD"] = str(args.encode_thread)
    if args.sub_merge is not None:
        env["DM_NVN_SUB_MERGE"] = str(args.sub_merge)
    if args.cut_busy is not None:
        env['DM_NVN_CUT_BUSY'] = str(args.cut_busy)
    if args.pass_split is not None:
        env['DM_NVN_PASS_SPLIT'] = str(args.pass_split)
    if args.texture_readback:
        env["G3_BENCH_TEXTURE_READBACK"] = "1"
    if args.single_sample:
        env['GOW3_NO_MSAA'] = '1'
    if args.capture_missing:
        env['G3_CAPTURE_MISSING'] = '1'
    if args.gpu_every:
        env["DM_NVN_GPUPROF"] = f"every:{args.gpu_every}"
    if args.ray_check or args.ray_compare:
        lib = Path(args.ray_check or args.ray_compare).resolve(strict=True)
        if not lib.is_file() or b"G3_RAY_LIBRARY" not in binary.read_bytes():
            raise ValueError("ray experiments need a local metallib and G3_EOP_PROBE_BUILD=1")
        env.update(G3_EOP_TRACE="1", G3_RAY_LIBRARY=str(lib), DM_NVN_GPUPROF="3800-5200")
        if args.ray_check:
            env["G3_RAY_CHECK"] = "1"
    if args.fixed_window:
        if args.fixed_control:
            env["G3_FIXED_CONTROL"] = args.fixed_control
        env.update(fixed_environment(binary, shaders, pair, args.fixed_rays, args.fixed_window))
    if args.frame_graph:
        image = binary.read_bytes()
        if b"frame-graph.trace" not in image:
            raise ValueError("--frame-graph requires G3_EOP_PROBE_BUILD=1")
        env.update(G3_FRAME_GRAPH="1", G3_EOP_TRACE="1")
        if args.frame_graph_after_ps:
            if b"[graph-trigger]" not in image:
                raise ValueError("rebuild the diagnostic binary with frame graph shader triggers")
            env.update(G3_FRAME_GRAPH_AFTER_PS=f"{args.frame_graph}:{args.frame_graph_after_ps}",
                       DM_NVN_GPUPROF="0-0")
        else:
            env["DM_NVN_GPUPROF"] = f"{args.frame_graph}-{args.frame_graph+5}"
    command = [str(binary), str(rom), str(shaders), str(pair), str(bundle), str(user)]
    env["G3_BENCH_PAD_SOCKET"] = "1"
    controller = FixedController if (args.fixed_window or args.pso_audit) and args.credits_movie else Controller
    control = controller(sender, args.frame_tolerance, credits_movie=args.credits_movie)
    started = time.monotonic()
    messages = queue.Queue()
    end_requested = False
    reason = None
    proc = subprocess.Popen(command, cwd=directory, env=env, stdin=receiver, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", bufsize=1)

    def read_output():
        for line in proc.stdout:
            if args.pso_audit and "first_flip_s" not in milestones:
                if line.startswith("pso-archive-prep "):
                    milestones["prep_s"] = round(time.monotonic() - started, 5)
                if line.startswith("GNM flip 1 "):
                    milestones["first_flip_s"] = round(time.monotonic() - started, 5)
            messages.put(line)
        messages.put(None)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    with (directory / "play.log").open("w", encoding="utf-8") as log:
        try:
            while True:
                if time.monotonic() - started > args.timeout:
                    reason = "timeout"
                    break
                try:
                    line = messages.get(timeout=0.1)
                except queue.Empty:
                    if proc.poll() is not None:
                        break
                    continue
                if line is None:
                    break
                log.write(line)
                if args.fps_limit is not None and line.startswith("Mac Play variable step:"):
                    actual = FPS_LIMIT.match(line)
                    if not actual or int(actual[1]) != args.fps_limit:
                        reason = f"unexpected Mac FPS setting, requested {args.fps_limit}, got {line.strip()}"
                        break
                control.feed(line)
                if control.error:
                    reason = control.error
                    break
                if FAIL.search(line):
                    reason = "play-test reported a failure"
                    break
                if line.startswith("Metal 4 output ") and not end_requested:
                    reason = "unexpected automatic screenshot: no-capture contract not honored"
                    break
                m = REPLAY.search(line)
                if (m and control.anchor is not None and int(m.group(1)) >= control.anchor + WINDOW_END
                        and not end_requested):
                    if control.pending or control.battle != len(BATTLE):
                        reason = "battle input sequence incomplete at end of window"
                        break
                    # The helper already understands these local control files.
                    if args.capture_end:
                        (directory / "snapshot").touch()
                    (directory / "finish").touch()
                    end_requested = True
        finally:
            if proc.poll() is None and not end_requested:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            reader.join(timeout=5)
            while True:
                try:
                    line = messages.get_nowait()
                except queue.Empty:
                    break
                if line is not None:
                    log.write(line)
    with (directory / "play.log").open(encoding="utf-8", errors="replace") as f:
        result = summarize(f, control.anchor)
    captures = sorted(p.name for p in directory.glob("frame-*.png"))
    if control.anchor is not None:
        for event in control.issued:
            if "reference_offset" in event:
                event["reference_frame"] = control.anchor + event["reference_offset"]
                event["deviation_from_reference"] = event["actual"] - event["reference_frame"]
    with (directory / "play.log").open(encoding="utf-8", errors="replace") as f:
        texture_stats=texture_usage_records(f)
    usage_selection=texture_stats["selection"] or {}
    usage_ok=args.texture_usage is None or (usage_selection.get("requested")==args.texture_usage and
        usage_selection.get("actual")==args.texture_usage and usage_selection.get("reason")=="none")
    result.update({"pad_transport": "unix-dgram", "credits_movie": args.credits_movie,
                   "rom_bytes": rom.stat().st_size, "run_note": args.note,
                   "texture_usage_requested": args.texture_usage,
                   "texture_usage_actual": usage_selection.get("actual"),
                   "texture_usage_ok": usage_ok, "texture_usage_stats":texture_stats,
                   "trace_texture_usage":args.trace_texture_usage,
                   "gpu_encoder_sample_period": args.gpu_every, "encode_thread": args.encode_thread,
                   "sub_merge": args.sub_merge, "fps_limit_requested": args.fps_limit,
                   "pso_manifest_requested": env.get("G3_PSO_MANIFEST") == "1",
                   "pso_archive_requested": env.get("G3_PSO_ARCHIVE") == "1",
                   "diagnostic": bool(args.trace_texture_usage or args.gpu_every or args.capture_missing or args.cut_busy is not None
                                      or args.pass_split is not None or args.encode_thread is not None
                                      or args.sub_merge is not None or args.fps_limit is not None),
                   "capture_missing": args.capture_missing, "single_sample": args.single_sample,
                   "batch_query_post": args.batch_query_post,
                   "optimize_materials": args.optimize_materials,
                   "exact_query_spans": args.exact_query_spans, "trace_query_spans": args.trace_query_spans,
                   "window_requested": args.window, "cut_busy": args.cut_busy, "pass_split": args.pass_split,
                   "process_exit_code": proc.returncode, "controller_failure": reason,
                   "inputs_sent": control.issued, "capture_end_requested": args.capture_end,
                   "inputs_skipped": control.skipped,
                   "reference_inputs_exact": bool(not control.skipped and control.anchor is not None and
                       control.stage == 4 and control.battle == len(BATTLE) and control.pending is None and
                       all(event.get("deviation_from_reference", event["deviation_from_target"]) == 0
                           for event in control.issued)),
                   "reference_inputs_within_tolerance": bool(not control.skipped and control.anchor is not None and
                       control.stage == 4 and control.battle == len(BATTLE) and control.pending is None and
                       all(abs(event.get("deviation_from_reference", event["deviation_from_target"])) <= args.frame_tolerance
                           for event in control.issued)),
                   "captures": captures,
                   "frame_tolerance": args.frame_tolerance,
                   "trace_enabled": True, "elapsed_seconds": round(time.monotonic()-started, 3),
                   "binary_sha256": file_sha256(binary),
                   "ps4_native_feature": list(getattr(args, "ps4_native_feature", ()))})
    result["expected_profile_windows"] = len(expected_frames(control.anchor)) if control.anchor is not None else 0
    result["measurement_complete"] = measurement_is_complete(result, control.anchor)
    result["fps_limit_ok"] = args.fps_limit is None or result.get("fps_limit") == args.fps_limit
    if args.ray_check or args.ray_compare:
        result.update(diagnostic=True, ray_mode="check" if args.ray_check else "compare",
                      ray_library_sha256=file_sha256(lib))
    if args.fixed_window:
        packages = [pair, Path(args.fixed_rays[1])] if args.fixed_rays else [pair]
        result.update(diagnostic=True, fixed_window=args.fixed_window, fixed_control=args.fixed_control,
                      fixed_sha256=[plistlib.loads(path.read_bytes())["shader_image_sha256"].hex()
                                    for path in packages])
        if proc.returncode == 0 and not reason:
            with (directory / "play.log").open(encoding="utf-8", errors="replace") as log:
                result["fixed_replay"] = fixed_receipt(log, args.fixed_window, args.fixed_control)
    if args.frame_graph:
        result["frame_graph_first_job"] = args.frame_graph
        result["diagnostic"] = True
        if not (directory / "frame-graph.trace").is_file():
            raise ValueError("frame graph window was not reached")
        if args.frame_graph_after_ps:
            result["frame_graph_after_ps"] = args.frame_graph_after_ps
            result["frame_graph_first_job"] = graph_trigger_job(directory, args.frame_graph, args.frame_graph_after_ps)
    result["run_ok"] = bool(result["fps_limit_ok"] and usage_ok and end_requested and proc.returncode == 0 and not reason and
                            result["measurement_complete"] and result.get("mobile_result") and
                            len(captures) == (1 if args.capture_end else 0) and
                            not result.get("failures_entire_log") and
                            (not args.window or (result.get("display") or {}).get("presented_per_second")))
    if args.pso_audit and result["run_ok"]:
        capture = home / "Library/Caches/GOW3Metal4/mac-metal4-pso-v1/shader-cache/pso_seed_capture.tsv"
        if capture.is_symlink() or not capture.is_file() or not capture.resolve().is_relative_to(home):
            raise ValueError("missing or unsafe PSO capture")
        data = capture.read_bytes()
        with (directory / "play.log").open(encoding="utf-8", errors="replace") as log:
            result["pso_audit"] = pso_audit_receipt(log, result, milestones,
                (bundle / "pso_manifest.tsv").read_bytes(), data, plistlib.loads(pair.read_bytes()))
        result["diagnostic"] = True
        (directory / capture.name).write_bytes(data)
    # Separate experimentally verified allocation from the existing general run/status flag.
    import importlib.util
    spec = importlib.util.spec_from_file_location("texture_usage_compare",
        Path(__file__).resolve().parents[1] / "tools/mac_texture_usage_compare.py")
    usage_comparison = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(usage_comparison)
    result["texture_usage_acceptance"] = usage_comparison.receipt(result)
    (directory / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    if directory.name.startswith("battle"):
        # Only update an existing generated ledger or the known external archive.
        # A failure to render the index must never lose the per-run evidence.
        script = Path(__file__).resolve().parents[1] / "tools/mac_battle_ledger.py"
        import importlib.util
        spec = importlib.util.spec_from_file_location("mac_battle_ledger", script)
        ledger = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ledger)
        try:
            ledger.refresh(directory.parent)
        except (OSError, ValueError) as exc:
            print(f"Mac battle summary saved, ledger update failed ({exc})", file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["run_ok"] else 1


def add_fixed_controls(parser, modes=None):
    if modes is None:
        modes = parser
    modes.add_argument("--fixed-control", choices=["isolate", "verify", "loads", "motion", "depth", "depth-aa", *FIXED_POST_BYTES],
                       help="compare fixed replays (depth-aa repeats the original, mesh compares vertex layouts, "
                            "mesh-lod0 adds color meshes and forces material LOD 0 for diagnosis only)")
    parser.add_argument("--fixed-window", nargs=4, type=int, metavar=("OFFSET", "STRIDE", "COUNT", "GROUPS"),
                        help="jobs relative to first battle DCB, spacing, frames and ABBA quartets per frame")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="operation", required=True)
    live = sub.add_parser("run", help="run an already built Mac play-test")
    for name in ("binary", "rom", "shaders", "pair", "bundle", "run-dir"):
        live.add_argument("--" + name, required=True)
    live.add_argument("--texture-readback", action="store_true",
                      help="use ordinary VideoOut textures and getBytes for a verification control run")
    live.add_argument("--credits-movie", action="store_true",
                      help="dismiss OPENINGCREDITS.BSF before menu input on images containing the full movie")
    live.add_argument("--note", default="", help="describe this change in the local FPS ledger")
    live.add_argument("--pso-audit", action="store_true",
                      help="prepare an empty application cache, capture portable PSOs and audit the 720-output battle")
    live.add_argument("--fps-limit", type=int, choices=(0, 24, 30, 40, 48, 60, 80, 120),
                      help="set the Play source FPS ceiling, or 0 for unlocked gameplay")
    live.add_argument("--encode-thread", type=int, choices=(0, 1),
                      help="override nxnative encoder worker for a same-binary comparison")
    live.add_argument("--sub-merge", type=int, choices=(0, 1),
                      help="override nxnative submission merging for a same-binary comparison")
    live.add_argument("--frame-graph", type=int, metavar="JOB",
                      help="record six consecutive GNM jobs starting at JOB (Mac EOP diagnostic build)")
    live.add_argument("--frame-graph-after-ps", type=str.lower, metavar="HASH",
                      help="start on the job after a geometry draw using this fragment program at or after JOB")
    rays = live.add_mutually_exclusive_group()
    rays.add_argument("--ray-check", metavar="LIB", help="compare the filter chain and composite on the same inputs")
    rays.add_argument("--ray-compare", metavar="LIB", help="time the filter chain with alternating ABBA jobs")
    rays.add_argument("--fixed-rays", nargs=2, metavar=("GREY_IMAGE", "GREY_PAIR"),
                      help="replay identical complete Metal frames using the other package's ray filters")
    add_fixed_controls(live, rays)
    live.add_argument("--gpu-every", type=int, default=0,
                      help="diagnostic run with encoder GPU timestamps every N PM4 jobs")
    live.add_argument("--window", action="store_true",
                      help="drive the Mac MTKView and require real drawable presentation times in the battle")
    live.add_argument("--cut-busy", type=int, choices=range(9),
                      help="diagnostic override for nxnative's segment commit limit, 0 permits every cut")
    live.add_argument("--pass-split", type=int, metavar="N",
                      help="diagnostic pass-split threshold: 0 or 64..8192; unset uses the built-in default")
    live.add_argument("--batch-query-post", action="store_true",
                      help="batch consecutive ZPASS CPU post actions without reordering endpoint writes")
    live.add_argument("--optimize-materials", action="store_true",
                      help="prepare newly cached immutable shared material textures for long-lived GPU sampling")
    live.add_argument("--exact-query-spans", action="store_true",
                      help="wait on disjoint physical ZPASS producer ranges instead of their envelope")
    live.add_argument("--ps4-native-feature", choices=PS4_NATIVE_EXPERIMENT, action="append", default=[],
                      help="allowlisted proof/experiment switch; repeat for separate features")
    live.add_argument("--trace-query-spans", action="store_true",
                      help="diagnostic only: identify physical producers and dependency reasons every 60 jobs")
    texture_usage = live.add_mutually_exclusive_group()
    texture_usage.add_argument("--texture-usage", choices=("legacy","exact-color","adaptive"),
                               help="native Mac texture policy; unset uses the linked program default")
    texture_usage.add_argument("--exact-color-views", action="store_const", dest="texture_usage", const="exact-color",
                               help="legacy spelling of --texture-usage exact-color")
    live.add_argument("--trace-texture-usage", action="store_true", help="bounded allocation/view diagnostics, not used for timing")
    live.add_argument("--single-sample", action="store_true",
                      help="use the optional 1x compatibility mode for guest 2x MSAA images on Mac")
    live.add_argument("--capture-missing", action="store_true",
                      help="save registers for the first unhandled shader in the local run directory")
    live.add_argument("--capture-end", action="store_true", help="request one final evidence image")
    live.add_argument("--frame-tolerance", type=int, default=0, help="drift allowed in the reported reference comparison (default: exact)")
    live.add_argument("--timeout", type=float, default=1800)
    offline = sub.add_parser("analyze", help="analyze an existing play-test log without launching it")
    offline.add_argument("--log", required=True)
    offline.add_argument("--outputs", type=int, nargs=2, metavar=("FIRST", "LAST"),
                         help="measure an inclusive range of complete 60-output blocks after a verified fresh draw")
    args = parser.parse_args(argv)
    if args.operation == "analyze":
        with open(args.log, encoding="utf-8", errors="replace") as f:
            if args.outputs:
                first, last = args.outputs
                if first <= 1 or first > last or (first-1)%60 or last%60:
                    parser.error("--outputs requires complete 60-output blocks with a preceding output")
                receipt = output_receipt(f, list(range(first+59, last+1, 60)), require_previous=True)
                print(json.dumps(receipt, ensure_ascii=False, indent=2))
                return 0 if receipt["complete"] else 1
            print(json.dumps(summarize(f), ensure_ascii=False, indent=2))
        return 0
    if args.pso_audit and (not args.credits_movie or args.fps_limit != 0 or args.frame_graph or
                           args.fixed_window or args.fixed_rays or args.fixed_control or args.ray_check or
                           args.ray_compare or args.sub_merge is not None):
        parser.error("--pso-audit requires --credits-movie --fps-limit 0 and ordinary live battle playback")
    if args.fixed_window and not (args.fixed_rays or args.fixed_control):
        parser.error("select --fixed-rays or --fixed-control")
    if args.fixed_rays or args.fixed_control:
        args.fixed_window = args.fixed_window or [WINDOW_START + 15, 30, 24, 4]
        offset, stride, count, groups = args.fixed_window
        if not (0 < offset and 0 < stride <= WINDOW_END and 1 <= count <= 720 and 1 <= groups <= 16
                and offset + stride * (count - 1) < WINDOW_END):
            parser.error("invalid fixed window or outside first battle")
        if args.sub_merge or args.encode_thread == 0 or args.window:
            parser.error("fixed replay needs the dedicated recorder, no merging and no window")
    if (args.ray_check or args.ray_compare or args.fixed_window) and (args.frame_graph is not None or args.gpu_every or
                                               args.trace_texture_usage or not args.single_sample):
        parser.error("ray experiments require --single-sample and exclusive GPU profiling")
    if args.frame_graph is not None and (args.frame_graph < 2 or args.gpu_every or args.trace_texture_usage):
        parser.error("--frame-graph needs JOB >= 2 and exclusive access to GPU profiling")
    if args.frame_graph_after_ps is not None and (not args.frame_graph or
            not re.fullmatch("[0-9a-f]{16}", args.frame_graph_after_ps) or not int(args.frame_graph_after_ps, 16)):
        parser.error("--frame-graph-after-ps needs --frame-graph JOB and a nonzero 16-digit hex program")
    if args.gpu_every < 0:
        parser.error("--gpu-every must be non-negative")
    if args.pass_split is not None and args.pass_split != 0 and not 64 <= args.pass_split <= 8192:
        parser.error("--pass-split must be 0 or between 64 and 8192")
    if args.timeout <= 0 or args.frame_tolerance < 0:
        parser.error("timeout must be positive and frame tolerance non-negative")
    try:
        return run(args)
    except (OSError, ValueError) as error:
        print(f"mac_battle: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
