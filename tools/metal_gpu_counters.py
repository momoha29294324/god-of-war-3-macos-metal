#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Summarize a single GPU's Performance Limiters samples from xctrace.

Export gpu-counter-value and gpu-counter-info in one query. Instruments
references earlier XML values by id, even across tables. These are device
samples, not per-process measurements or render pass byte totals.
"""
import argparse
import json
import math
import statistics
import xml.etree.ElementTree as ET
from collections import defaultdict


def summarize(source):
    refs = {}
    counters = defaultdict(list)
    names = {}
    devices = set()
    times = {}
    # Release parsed rows as we go. Even a few seconds contain hundreds
    # of thousands of samples with repeated timestamps and counter IDs.
    for _, row in ET.iterparse(source):
        if row.tag == "node":
            row.clear()
        if row.tag != "row":
            continue
        values = []
        for field in row:
            if "id" in field.attrib:
                refs[field.attrib["id"]] = field.text
            ref = field.get("ref")
            if ref is not None and ref not in refs:
                raise ValueError(f"missing xctrace reference {ref}")
            values.append(refs[ref] if ref is not None else field.text)
        if len(values) < 4:
            raise ValueError("incomplete GPU counter row")
        stamp, key, value = values[:3]
        if row[2].tag == "gpu-counter-name":
            if len(values) < 5 or not value or key in names or value in names.values():
                raise ValueError("incomplete or mixed GPU counter profiles")
            names[key] = value
            devices.add(values[4])
        elif row[2].tag == "fixed-decimal":
            devices.add(values[3])
            sample = float(value)
            if not math.isfinite(sample):
                raise ValueError("invalid GPU counter value")
            t = int(stamp)
            first, last = times.get(key, (t, t))
            if t < last:
                raise ValueError("unordered GPU counter samples")
            times[key] = first, t
            counters[key].append(sample)
        else:
            raise ValueError("export only gpu-counter-value and gpu-counter-info")
        row.clear()
    if len(devices) != 1 or not counters or counters.keys() != names.keys():
        raise ValueError("expected one GPU with matching counter values and descriptions")
    result = {}
    for key, data in counters.items():
        first, last = times[key]
        result[names[key]] = {
            "samples": len(data), "first_ns": first, "last_ns": last,
            "mean": statistics.fmean(data), "p95": sorted(data)[math.ceil(.95 * len(data)) - 1],
            "max": max(data),
        }
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml")
    print(json.dumps(summarize(parser.parse_args().xml), indent=2, sort_keys=True))
