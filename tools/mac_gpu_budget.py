#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare Metal 4 encoder costs in two parts of one Mac battle run.

Example: tools/mac_gpu_budget.py battle93/play.log --jobs 3840 4440 --focus 3970 4020
Job numbers come from the GNM worker. Display callbacks are a different timeline.
Uses the vendored, unmodified nxnative profile parser and timestamp accounting.
"""
import argparse
from collections import Counter
import importlib.util
import json
from pathlib import Path

PARSER = Path(__file__).resolve().parents[1] / "packaging/ios/third_party/nxnative/dm/tools/gpuprof.py"
spec = importlib.util.spec_from_file_location("nx_gpuprof", PARSER)
gpuprof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gpuprof)


def workload(e):
    if e.kind != "R":
        return "compute_copy"
    if not e.colors:
        return "depth_only"
    if (e.w, e.h) == (1280, 720):
        if e.colors == 1 and e.depth and e.draws > 120:
            return "large_720p_depth_color"
        return "other_720p_color"
    if (e.w, e.h) == (640, 360):
        return "360p_color"
    return "other_color"


def gaps(encoders):
    """Partition frame_stats' gaps by the surrounding recorded work.

    Timestamps can overlap. Keep the encoder that actually extends the
    covered interval. Nonconsecutive indices cannot identify a boundary
    unambiguously (missing stamps or a different execution order).
    """
    edge = None
    for e in sorted(encoders, key=lambda e: e.start):
        if edge is not None:
            end = edge.start + edge.us
            if e.start + e.us <= end:
                continue
            if e.start > end:
                if e.idx != edge.idx + 1:
                    kind = "nonconsecutive"
                elif e.seg == edge.seg:
                    kind = "same_segment"
                else:
                    kind = "cross_segment"
                yield kind, workload(edge), workload(e), e.start - end
        edge = e


def summarize(entries):
    sums = Counter()
    buckets = Counter()
    boundaries = Counter()
    changes = Counter()
    count = expected = timed = missing_jobs = 0
    for encoders, info in entries:
        if not info or not encoders:
            missing_jobs += 1
            continue
        indices = {e.idx for e in encoders}
        if (len(indices) != len(encoders) or min(indices) < 0 or
                max(indices) >= info["encoders"]):
            raise ValueError("duplicate or out-of-range encoder, use one play.log per run")
        count += 1
        timed += len(encoders)
        expected += info["encoders"]
        stats = gpuprof.frame_stats(encoders)
        sums["span"] += stats["span_us"]
        sums["encoder_sum"] += stats["sum_us"]
        # The uncovered portion may include missing timestamps, other queues,
        # the VideoOut copy, scheduling or actual idle time.
        sums["uncovered"] += stats["gap_us"]
        for kind, left, right, duration in gaps(encoders):
            boundaries[kind] += duration
            if kind == "cross_segment":
                changes[left + " -> " + right] += duration
        for e in encoders:
            buckets[workload(e)] += e.us
        if stats["sum_us"] > 1e6 / 60:
            sums["over"] += 1
    if not count:
        raise ValueError("no usable GPU samples in one of the two ranges")
    return {
        "jobs": count, "incomplete_jobs_excluded": missing_jobs,
        "timed_encoders": timed, "reported_encoders": expected,
        "jobs_with_encoder_sum_over_60hz_budget": sums["over"],
        "mean_ms": {k: round(sums[k] / count / 1000, 4)
                    for k in ("span", "encoder_sum", "uncovered")},
        "mean_uncovered_ms": {k: round(boundaries[k] / count / 1000, 4)
                              for k in ("same_segment", "cross_segment", "nonconsecutive")},
        "mean_cross_segment_ms_by_transition": {
            k: round(v / count / 1000, 4) for k, v in changes.most_common()
        },
        "mean_encoder_ms_by_group": {k: round(v / count / 1000, 4)
                                     for k, v in sorted(buckets.items())},
    }


def compare(lines, jobs, focus):
    if not jobs[0] <= focus[0] <= focus[1] <= jobs[1]:
        raise ValueError("focus must be inside the requested job range")
    frames, summary = gpuprof.parse(lines)
    groups = {"focus": [], "other": []}
    for job in sorted(frames.keys() | summary.keys()):
        if jobs[0] <= job <= jobs[1]:
            name = "focus" if focus[0] <= job <= focus[1] else "other"
            groups[name].append((frames.get(job), summary.get(job)))
    return {"jobs": list(jobs), "focus_jobs": list(focus),
            **{name: summarize(entries) for name, entries in groups.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--jobs", nargs=2, type=int, required=True)
    parser.add_argument("--focus", nargs=2, type=int, required=True)
    args = parser.parse_args()
    try:
        with args.log.open(errors="replace") as f:
            print(json.dumps(compare(f, args.jobs, args.focus), indent=2))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
