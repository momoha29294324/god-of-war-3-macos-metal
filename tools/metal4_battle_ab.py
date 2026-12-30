#!/usr/bin/env python3
"""Summarize private first-battle diagnostic logs. See docs/metal4-battle-ab.md."""
import argparse
import json
import math
from pathlib import Path
import re


PAD = [(0x2000, 128, 128, 3), (0x40, 128, 128, 3), (0x2000, 128, 128, 3),
       (0, 255, 98, 46), (0x4000, 255, 98, 36), (0, 28, 128, 43),
       (0x4000, 28, 128, 24), (0, 128, 128, 24)]


def read_run(text):
    text = text.replace(r'\nSTATS ', '\nSTATS ')
    for marker in ("AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1",
                   "AIR_GAIA_PREVIEW id=8 ", "G3 guest 2x surfaces use 2 host samples",
                   "End of bounded run"):
        if marker not in text:
            raise ValueError(f"missing run evidence: {marker}")

    def rows(pattern):
        return [tuple(map(int, m.groups())) for m in re.finditer(pattern, text)]

    def first(pattern):
        values = rows(pattern)
        if not values:
            raise ValueError(f"missing anchor: {pattern}")
        return values[0]

    def measure(fc):
        return first(rf"MEASURE fc={fc} frames=(\d+) drawn=(\d+) time=(\d+)")

    def stats(fc):
        return first(rf"STATS fc={fc} draws=(\d+) fx=(\d+) v1=(\d+) v2=(\d+) time=(\d+)")

    begin, drawn, start = measure(260)
    end, final, stop = measure(520)
    pad = r"Pad at frame (\d+): buttons=([0-9a-fA-F]+) left=(\d+),(\d+) hold=(\d+)"
    route = [(int(fc), int(mask, 16), int(x), int(y), int(hold))
             for fc, mask, x, y, hold in re.findall(pad, text)]
    if ([entry[1:] for entry in route] != PAD or [entry[0] for entry in route[:3]] != [1750, 2250, 2400]
            or route[-1][0] >= begin):
        raise ValueError("wrong first battle input sequence")
    outputs = rows(r"Mac exact output (\d+): (\d+) ns, drawn=(\d+), changed=\d+, generated=(\d+)")
    window = [row for row in outputs if begin < row[0] <= end]
    if (stop <= start or final <= drawn or end - begin < 260 or
            [r[0] for r in window] != list(range(begin + 1, end + 1)) or
            sum(r[2] for r in window) != final - drawn or any(r[3] for r in window)):
        raise ValueError("inconsistent window, missing outputs or generated frames")
    ms = sorted(r[1] / 1e6 for r in window)
    load_ns = stats(1)[-1] - first(r"LOAD0 time=(\d+)")[0]
    if load_ns <= 0:
        raise ValueError("invalid load interval")
    result = dict(begin=begin, end=end, new=final - drawn, outputs=len(ms), ns=stop - start,
                  fps=round((final - drawn)*1e9/(stop - start), 3),
                  p95_output_ms=round(ms[math.ceil(len(ms)*0.95)-1], 3),
                  load_s=round(load_ns / 1e9, 3), repeats=text.count('WAD repeat:'))
    pso = re.findall(r'pipelines through flip (\d+): on the submit thread pipelines ([\d.]+) ms', text)
    startup = [(int(frame), float(ms)) for frame, ms in pso if int(frame) <= 2400]
    if [frame for frame, _ in startup] == list(range(300, 2401, 300)):
        result['submit_pso_ms'] = round(sum(ms for _, ms in startup), 1)
    for name, a, b in zip(('draws', 'fx', 'v1', 'v2'), stats(260), stats(520)):
        result[name] = b - a
    for keys, pattern in (
            (['small', 'groups', 'hits', 'reused'], r'FX small=(\d+) groups=(\d+) hits=(\d+) reused=(\d+)'),
            (['post'], r'POST count=(\d+)')):
        pair = rows(pattern)
        if pair:
            a, b = pair
            result.update({k: y-x for k, x, y in zip(keys, a, b, strict=True)})
    return result


def read_desktop(text):
    """Desktop has a separate receiver anchor. Never compare it to D2 directly."""
    markers = ("GAIA_HIDDEN_WINDOW hidden=1 input_focus=0 audio_init=0",
               "GPU: guest multisampling on", "Test choice: confirm, dialog 'Load game'",
               "GAIA_VULKAN_CHECKPOINT pinned_inode=1 bytes=278528 fixture_sha=1 complete=1 epoch=1",
               "GAIA_VULKAN_RECEIVER exact_guest_vs_ps=1")
    pos = 0
    for marker in markers:
        pos = text.index(marker, pos) + len(marker)
    samples = re.findall(r"BATCHES fc=(260|520) count=(\d+) width=(\d+) height=(\d+)\s+"
                         r"VKBENCH n=(\d+) fc=\1 time=(\d+) exact=([01])", text[pos:])
    if len(samples) != 2:
        raise ValueError("missing desktop measurement or ambiguous window")
    a, b = [tuple(map(int, row)) for row in samples]
    if (a[0] != 260 or b[0] != 520 or a[2:4] != b[2:4] or b[4] - a[4] != 260
            or a[5] >= b[5] or a[6] != b[6] or b[1] <= a[1]):
        raise ValueError("invalid desktop interval or no multi-range work")
    return dict(exact=a[6], width=a[2], height=a[3], begin=a[4], end=b[4],
                new=260, ns=b[5]-a[5], batches=b[1]-a[1], fps=round(260e9/(b[5]-a[5]), 3))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('logs', nargs='+', type=Path)
    p.add_argument('--desktop', action='store_true', help='Read the separate Vulkan timing log')
    args = p.parse_args()
    parse = read_desktop if args.desktop else read_run
    for path in args.logs:
        print(path.parent.name, json.dumps(parse(path.read_text(errors="replace"))))
