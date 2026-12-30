#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read native texture-usage experiment logs; never count callbacks as frames."""
import argparse
from itertools import pairwise
import json
from pathlib import Path
import re
from statistics import median

WORD = re.compile(r"^GNM done (\d+) words=(\d+) ok$")
PIXEL = re.compile(r"^Mac pixel check at (\d+): (\d+) different, (\d+) outputs, ([0-9.]+) FPS distinct")
GPU = re.compile(r"^Metal 4 replay at (\d+) \(60 outputs\): GPU ([0-9.]+) ms")
DRAW = re.compile(r"^Metal 4 geometry ([0-9.]+) draws,")
WINDOW = re.compile(r"^G3 texuse window visible=([01]) display=(\d+) refresh_hz=([.\d]+)")

def read(root, number):
    p = root / f"battle{number}"
    d = json.loads((p / "summary.json").read_text())
    frames = set(d["pixel_check"]["full_window_frames"])
    rows, word, window = {f: {} for f in frames}, {}, None
    last = None
    with (p / "play.log").open(errors="replace") as f:
        for line in f:
            if m := WINDOW.match(line):
                window = bool(int(m[1])), int(m[2]), float(m[3])
            elif m := WORD.match(line):
                word[int(m[1])] = int(m[2])
            elif m := GPU.match(line):
                last = int(m[1])
                if last in rows: rows[last]["gpu"] = float(m[2])
            elif last in rows and (m := DRAW.match(line)):
                if "draws" in rows[last]: raise ValueError(f"extra draw report: {number}/{last}")
                rows[last]["draws"] = float(m[1])
            elif (m := PIXEL.match(line)) and int(m[1]) in rows:
                rows[int(m[1])]["distinct"] = float(m[4])
    for frame, row in rows.items():
        seq = tuple(word.get(i) for i in range(frame-59,frame+1))
        if None not in seq:
            row["words_vector"] = seq
            row["words_total"] = sum(seq)
    d["number"],d["rows"],d["native_window"] = number, rows, window
    return d

def describe(d):
    img, gpu, display = d["pixel_check"], d["replay"], d["display"] or {}
    rows = d["rows"]
    return {
        "run": d["number"], "binary": d["binary_sha256"], "mode": d["texture_usage_actual"],
        "selection": d["texture_usage_stats"]["selection"], "counters": (d.get("texture_usage_stats") or {}).get("counters"),
        "selection_ok": d["texture_usage_ok"], "single_sample": d["single_sample"],
        "diagnostic": d["diagnostic"], "native_window_visible_id_hz": d["native_window"],
        "complete": d["measurement_complete"], "run_ok": d["run_ok"], "exit": d["process_exit_code"],
        "failures": d["failures_entire_log"], "anchor": d["anchor"], "input_skips": len(d["inputs_skipped"]),
        "historical_inputs": d["reference_inputs_within_tolerance"],
        "actual_discrete": [img["different_outputs"],img["outputs_compared"]],
        "render": img["different_outputs_per_second"], "gpu_ms": gpu["gpu_feedback_ms_per_output"],
        "worst_60": min(r["distinct"] for r in rows.values() if "distinct" in r),
        "mean_draws": gpu["draws_per_output"],
        "present_hz": display.get("presented_per_second"), "present_confirmed": display.get("confirmed"),
    }

def overlap(a,b,tolerance=.02):
    pairs=[]
    drift=b["anchor"]-a["anchor"]
    aes, bes = a["rows"], b["rows"]
    for f,x in aes.items():
        y = bes.get(f+drift)  # no pairing of mismatched scene offsets
        if not y or not all("words_total" in k and "draws" in k for k in (x,y)):
            continue
        draws=y["draws"]/max(x["draws"],1)-1
        words=y["words_total"]/max(x["words_total"],1)-1
        if abs(draws)<=tolerance and abs(words)<=tolerance:
            pairs.append({
                "frames":[f,f+drift], "equal_pm4_word_sizes_only": x["words_vector"]==y["words_vector"],
                "draw_delta":draws, "word_delta":words,
                "gpu_delta_ms":y["gpu"]-x["gpu"], "pixel_rate_delta":y["distinct"]-x["distinct"],
            })
    return {"runs":[a["number"],b["number"]],"mode":[a["texture_usage_actual"],b["texture_usage_actual"]],
            "same_binary":a["binary_sha256"]==b["binary_sha256"],"anchor_difference":drift,
            "threshold":tolerance,"near_size_and_draw_windows":pairs,
            "near_median_gpu_delta_ms":median(r["gpu_delta_ms"] for r in pairs) if pairs else None,
            "note":"identical PM4 command lengths and draw counts alone do not prove workload or content equality"}

def receipt(d):
    """Recompute from source fields; do not trust an archived pass bit."""
    reasons = []
    stats = d.get("texture_usage_stats") or {}
    sel = stats.get("selection") or {}
    mode = d.get("texture_usage_actual")
    if (mode not in ("legacy", "exact-color", "adaptive") or
        stats.get("selection_records") != 1 or d.get("texture_usage_requested") != mode or
        sel.get("requested") != mode or sel.get("actual") != mode or sel.get("reason") != "none"):
        reasons.append("mode-selection-unverified")
    counters = stats.get("counters") or {}
    required = ("alloc", "minimal", "reuse", "upgrades", "copybytes", "aliases", "rejected")
    if any(type(counters.get(k)) is not int or counters[k] < 0 for k in required):
        reasons.append("missing-or-invalid-counters")
    elif counters["alloc"] <= 0 or counters["minimal"] > counters["alloc"]:
        reasons.append("invalid-allocation-coverage")
    elif mode == "legacy" and counters["minimal"] != 0:
        reasons.append("legacy-used-minimal-allocation")
    elif mode in ("exact-color", "adaptive") and counters["minimal"] == 0:
        reasons.append("candidate-minimal-allocation-not-hit")
    if not re.fullmatch(r"[0-9a-f]{64}", d.get("binary_sha256") or ""):
        reasons.append("missing-or-invalid-binary-sha256")
    if d.get("run_ok") is not True: reasons.append("run-not-ok")
    if d.get("measurement_complete") is not True: reasons.append("measurement-incomplete")
    if d.get("process_exit_code") != 0 or d.get("failures_entire_log") != []:
        reasons.append("exit-or-log-not-clean")
    if d.get("diagnostic") is not False: reasons.append("not-quiet")
    return {"strict_run_eligible": not reasons, "reasons": reasons,
            "adaptive_upgrade_observed": mode == "adaptive" and
                type(counters.get("upgrades")) is int and counters["upgrades"] > 0}


def aggregate(group):
    pure, strict, rejected = {}, {}, []
    for d in group:
        verdict = receipt(d)
        key = f"{d.get('texture_usage_actual')}:{'1x' if d['single_sample'] else 'default2x'}:{d.get('binary_sha256')}"
        if (d.get("texture_usage_ok") and d.get("measurement_complete") and d.get("process_exit_code")==0
                and not d.get("failures_entire_log") and not d.get("diagnostic")):
            pure.setdefault(key, []).append(d)
        if verdict["strict_run_eligible"]:
            strict.setdefault(key, []).append(d)
        else:
            rejected.append({"run":d["number"], **verdict})
    def reduce(groups):
        out = {}
        for key, runs in groups.items():
            p = [d["pixel_check"] for d in runs]
            count = sum(x["different_outputs"] for x in p)
            t = sum(x["different_outputs"]/x["different_outputs_per_second"] for x in p if x["different_outputs_per_second"])
            out[key] = {"runs":[d["number"] for d in runs], "render_only_fps":count/t if t else None,
                        "gpu_ms_median":median(d["replay"]["gpu_feedback_ms_per_output"] for d in runs),
                        "draws_median":median(d["replay"]["draws_per_output"] for d in runs)}
        return out
    return {"render_only":reduce(pure), "strict_runs":reduce(strict), "strict_rejections":rejected,
            "scope":"quiet run eligibility, not proof of matched inputs, physical display, upgrade benefit, or stable 60"}


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root",type=Path,required=True)
    cli.add_argument("runs",type=int,nargs="+")
    args=cli.parse_args()
    data=[read(args.root,n) for n in args.runs]
    print(json.dumps({
        "runs":[describe(d) for d in data],
        "adjacent_matches":[overlap(a,b) for a,b in pairwise(data)],
        "per_binary_per_mode":aggregate(data),
    },ensure_ascii=False,indent=2))

if __name__=="__main__":
    main()
