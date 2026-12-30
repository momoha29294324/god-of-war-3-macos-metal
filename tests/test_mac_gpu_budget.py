"""Synthetic timestamps. Missing encoders can occupy time between two stamps."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("gpu_budget", Path(__file__).resolve().parents[1] / "tools/mac_gpu_budget.py")
budget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(budget)

LOG = """[gpuprof] F1 0 100 us render pass 1 1280x720 colors 1 depth 1 loads 2 draws 200 start +0.0 seg 0
[gpuprof] F1 2 250 us compute / copy after pass 1 start +300.0 seg 1 copies 1 (uniform updates 0) dispatches 0
[gpuprof] frame 1: render 0.10 ms, compute / copy 0.25 ms over 3 encoders, first start to last end 0.55 ms
[gpuprof] F2 0 17000 us render pass 4 2048x2048 colors 0 depth 1 loads 1 draws 144 start +0.0 seg 0
[gpuprof] frame 2: render 17 ms, compute / copy 0 ms over 1 encoders, first start to last end 17 ms
[gpuprof] F3 0 1000 us render pass 5 640x360 colors 1 depth 1 loads 1 draws 5 start +0.0 seg 0
""".splitlines()


class GPUBudget(unittest.TestCase):
    def test_missing_stamps_and_unfinished_job(self):
        result = budget.compare(LOG, (1, 3), (1, 1))
        focus = result["focus"]
        self.assertEqual((focus["timed_encoders"], focus["reported_encoders"]), (2, 3))
        self.assertEqual(focus["mean_ms"], {"span": .55, "uncovered": .2, "encoder_sum": .35})
        self.assertEqual(focus["mean_uncovered_ms"]["nonconsecutive"], .2)
        self.assertEqual(focus["mean_cross_segment_ms_by_transition"], {})
        self.assertEqual(focus["mean_encoder_ms_by_group"], {"large_720p_depth_color": .1, "compute_copy": .25})
        self.assertEqual(result["other"]["incomplete_jobs_excluded"], 1)
        self.assertEqual(result["other"]["jobs_with_encoder_sum_over_60hz_budget"], 1)

    def test_overlapping_timestamps_and_segment_boundary(self):
        render, copy = budget.gpuprof.parse(LOG)[0][1]
        nested = render._replace(idx=4, start=20., us=10.)
        after = copy._replace(idx=1)
        final = render._replace(idx=2, start=620., seg=1)
        samples = [after, nested, render, final]
        result = budget.summarize([(samples, {"encoders": 5})])
        self.assertEqual(result["mean_uncovered_ms"], {
            "cross_segment": .2, "same_segment": .07, "nonconsecutive": 0.})
        self.assertEqual(result["mean_cross_segment_ms_by_transition"],
                         {"large_720p_depth_color -> compute_copy": .2})
        self.assertAlmostEqual(sum(result["mean_uncovered_ms"].values()),
                               result["mean_ms"]["uncovered"])

    def test_bad_range_empty_group_and_duplication(self):
        for data, focus in ((LOG, (0, 1)), (LOG, (1, 3)), (LOG + LOG, (1, 1))):
            with self.assertRaises(ValueError):
                budget.compare(data, (1, 3), focus)
