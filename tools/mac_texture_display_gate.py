# SPDX-License-Identifier: GPL-2.0-or-later
"""Separate offline check: requires an independently identified physical panel and exact-source capture.
Never launches, moves a window, changes a display setting, or treats a virtual 60Hz display as physical.
"""
import argparse
import json
import math
from pathlib import Path


def reasons(summary, physical_id, hz, sha):
    d = summary.get("display") or {}
    screens = d.get("screens") or []
    fps = d.get("presented_per_second")
    reasons = []
    if summary.get("binary_sha256") != sha or not sha or len(sha) != 64:
        reasons.append("build mismatch")
    if not math.isfinite(hz) or hz < 60 or physical_id <= 0:
        reasons.append("physical display not attested at 60Hz or higher")
    if not screens or not all(s.get("display_id") == physical_id and s.get("visible") is True and
                              (s.get("nominal_max_fps") or 0) >= 60 for s in screens):
        reasons.append("window not continuously visible on identified display")
    if (summary.get("measurement_complete") is not True or summary.get("run_ok") is not True or
            d.get("attribution") != "selected-ring-source" or d.get("source_coverage_complete") is not True or
            d.get("expected_source_outputs") != 660 or d.get("confirmed_source_outputs") != 660 or
            any(d.get(k) != 0 for k in ("unconfirmed", "missing_drawable_feedback", "orphan_callbacks",
                "duplicate_records", "conflicting_records", "unknown_source_enqueues", "unknown_screen_drawables",
                "repeated_confirmed_sources","repeated_confirmed_timestamps"))):
        reasons.append("incomplete/ambiguous source or callback coverage")
    if not isinstance(fps,(int,float)) or not math.isfinite(fps) or fps < 59.5:
        reasons.append("confirmed average below 59.5/s or unknown")
    return reasons


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--summary", type=Path, required=True)
    p.add_argument("--build-receipt", type=Path, required=True)
    p.add_argument("--physical-display-id", type=int, required=True)
    p.add_argument("--verified-physical-hz", type=float, required=True)
    p.add_argument("--physical-identification-evidence", type=Path, required=True,
                   help="operator-supplied nonempty evidence distinguishing physical from virtual screens and verifying current mode, not only advertised max")
    a=p.parse_args()
    r=reasons(json.loads(a.summary.read_text()), a.physical_display_id, a.verified_physical_hz,
              json.loads(a.build_receipt.read_text())["binary_sha256"])
    if not a.physical_identification_evidence.is_file() or not a.physical_identification_evidence.stat().st_size:
        r.append("no independent physical-panel evidence")
    print(json.dumps({"presentation_gate":not r, "rejections":r,"scope":"average only; no per-window stable 60 claim",
                      "physical_identification_evidence":str(a.physical_identification_evidence)}))
    raise SystemExit(bool(r))
