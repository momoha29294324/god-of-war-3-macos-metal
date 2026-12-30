# SPDX-License-Identifier: GPL-2.0-or-later
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from mac_texture_usage_compare import aggregate
from mac_texture_usage_probe import coverage, rejection


class Receipts(unittest.TestCase):
    def setUp(self):
        mode = "exact-color"
        self.d = dict(number=153, texture_usage_actual=mode, texture_usage_requested=mode,
                      single_sample=False, texture_usage_ok=True, run_ok=True, diagnostic=False,
                      measurement_complete=True, process_exit_code=0, failures_entire_log=[],
                      binary_sha256="a"*64, texture_usage_acceptance={"strict_run_eligible":True},
                      texture_usage_stats=dict(selection_records=1, selection=dict(requested=mode, actual=mode,reason="none"),
                        counters=dict(alloc=10,minimal=7,reuse=10,upgrades=0,copybytes=0,aliases=0,rejected=0)),
                      pixel_check=dict(different_outputs=660,different_outputs_per_second=59),
                      replay=dict(gpu_feedback_ms_per_output=14,draws_per_output=1910))
        self.control = copy.deepcopy(self.d)
        self.control["number"] = 155

    def rejected(self, reason):
        out = aggregate([self.d, self.control])
        self.assertEqual(next(iter(out["render_only"].values()))["runs"], [153,155])
        self.assertEqual(next(iter(out["strict_runs"].values()))["runs"], [155])
        self.assertIn(reason,out["strict_rejections"][0]["reasons"])

    def test_zero_minimal(self):
        self.d["texture_usage_stats"]["counters"]["minimal"]=0
        self.rejected("candidate-minimal-allocation-not-hit")

    def test_missing_counters(self):
        del self.d["texture_usage_stats"]["counters"]
        self.rejected("missing-or-invalid-counters")

    def test_failed_run(self):
        self.d["run_ok"]=False
        self.rejected("run-not-ok")

    def test_different_executables(self):
        self.d["binary_sha256"]="b"*64
        out=aggregate([self.d,self.control])
        for key in ("strict_runs","render_only"):
            self.assertEqual(sorted(v["runs"] for v in out[key].values()),[[153],[155]])


class Spans(unittest.TestCase):
    def row(self, spans, total=36):
        return dict(attachments=[], gpu_us=10,end=dict(draws=total,dropped=0),
                    spans=[dict(first=f,count=n,limited=0,images_unread=0) for f,n in spans])

    def test_partial_and_bad_ranges_never_exact(self):
        for bad in ([(0,1)],[(1,35)],[(0,12),(13,23)],[(0,20),(19,17)],[(0,0),(0,36)],[(0,37)]):
            with self.subTest(spans=bad):
                row=self.row(bad)
                self.assertIn("incomplete/noncontiguous draw coverage",rejection(row,row))

    def test_empty_encoder_no_pso_attribution(self):
        row=self.row([],0)
        self.assertTrue(coverage(row))
        self.assertIn("no ordered adjacent PSO groups",rejection(row,row))

    def test_contiguous(self):
        row=self.row([(0,4),(4,32)])
        self.assertTrue(coverage(row))
