# SPDX-License-Identifier: GPL-2.0-or-later
import unittest
from mac_battle import exact_draw_intervals, output_receipt, raw_720_receipt

class VideoOut720(unittest.TestCase):
    def test_explicit_range_counts_first_interval_only_after_confirmed_draw(self):
        frames = [3840, 3900]
        lines = list(self.lines())[:4]
        for i in range(3780, 3901):
            ns = 60000000 if i == 3781 else 10000000 if 3782 <= i <= 3785 else 20000000
            lines.append(f"Mac exact output {i}: {ns} ns, drawn=1, changed={int(i % 60 != 0)}, generated=0")
        result = output_receipt(lines, frames, require_previous=True)
        self.assertTrue(result["complete"])
        self.assertEqual(result["metal_outputs"], 120)
        self.assertEqual(result["precise_intervals"]["new_draw_intervals"], 120)
        self.assertEqual(result["precise_intervals"]["new_draw_low1_fps"], 25)
        before = lines[4]
        for invalid in ([], [before, before], [before.replace("drawn=1", "drawn=0")],
                        [before.replace("generated=0", "generated=1")]):
            with self.subTest(invalid=invalid):
                self.assertFalse(output_receipt(lines[:4]+invalid+lines[5:], frames,
                                                require_previous=True)["complete"])
        # Compensating errors leave the whole interval unchanged.
        lines[0] = lines[0].replace("1200000000", "1200000001")
        lines[2] = lines[2].replace("1200000000", "1199999999")
        self.assertFalse(output_receipt(lines, frames, require_previous=True)["complete"])

    def test_unlocked_budgets_count_intervals_between_fresh_draws(self):
        # Alternate 10, 12, 15 and 20 ms. The first draw establishes the time origin.
        ms = [20] + [10, 12, 15, 20] * 15
        lines = [f"Mac exact output {i}: {t*1000000} ns, drawn=1, changed=1, generated=0"
                 for i, t in enumerate(ms, 1)]
        sample = exact_draw_intervals(lines, 1, len(ms), [sum(ms)*1000000, len(ms), len(ms)])
        self.assertTrue(sample["complete"])
        self.assertEqual(sample["fraction_above_60fps_budget"], .25)
        self.assertEqual(sample["fraction_above_70fps_budget"], .50)
        self.assertEqual(sample["fraction_above_90fps_budget"], .75)
        self.assertEqual(sample["fraction_above_120fps_budget"], 1)

    def test_120fps_budget_uses_unrounded_nanoseconds(self):
        times = [1] + [8333333, 8333334] * 30
        lines = [f"Mac exact output {i}: {t} ns, drawn=1, changed=1, generated=0"
                 for i, t in enumerate(times, 1)]
        sample = exact_draw_intervals(lines, 1, len(times), [sum(times), 61, 61])
        self.assertEqual(sample["fraction_above_120fps_budget"], .5)

    def test_queue_feedback_covers_the_same_twelve_blocks(self):
        spans = [f"Metal 4 GPU spans at {frame} samples=280 invalid=0 overflow=0 "
                 f"covered_ms={6+i}.000 gap_ms=1.500 max_gap_ms={4+i}.500 "
                 "after_query_ms=0.750 query_leads=0"
                 for i, frame in enumerate(range(3840, 4501, 60))]
        def receipt(records):
            lines = [*self.lines(), "Metal 4 GPU spans at 3780 samples=0", *records]
            result = raw_720_receipt(iter(lines), 3101)
            self.assertTrue(result["complete"])
            return result["replay_coverage"]

        self.assertEqual(receipt(reversed(spans)), {
            "complete": True, "samples": 3360, "covered_ms_per_output": 11.5,
            "gap_ms_per_output": 1.5, "max_gap_ms": 15.5, "after_query_gap_ms_per_output": .75})
        self.assertEqual(receipt(spans[:-1]), {"complete": False, "missing": [4500]})
        self.assertEqual(receipt(spans + spans[:1]), {"complete": False, "duplicate": 3840})
        split = [s.replace(" query_leads", " producer_ms=0.500 recorder_ms=0.250 precommit_ms=0.125"
                           " queued_ms=0.625 unknown_ms=0.000 after_present_ms=0.250 query_leads")
                 for s in spans]
        timing = receipt(reversed(split))
        self.assertEqual(timing["queued_gap_ms_per_output"], .625)
        self.assertEqual(timing["after_present_gap_ms_per_output"], .25)
        self.assertEqual(receipt([spans[0], *split[1:]]), {"complete": False, "missing_phases": [3840]})
        for bad in ("", "producer_ms=0.550"):
            self.assertEqual(receipt([split[0].replace("producer_ms=0.500", bad), *split[1:]]),
                             {"complete": False, "invalid": 3840})
        for flag, replacement in (("invalid=0", "invalid=1"), ("overflow=0", "overflow=1"),
                                  ("samples=280", "samples=0"), ("gap_ms=1.500", "")):
            with self.subTest(flag=flag):
                bad = spans[0].replace(flag, replacement)
                self.assertEqual(receipt([bad, *spans[1:]]), {"complete": False, "invalid": 3840})

    def lines(self):
        for frame in range(3840,4501,60):
            yield f"Mac raw outputs at {frame}: 60 new, 60 total, 1200000000 ns, 0 generated"
            yield f"Mac pixel check at {frame}: 59 different, 60 outputs, 49.167 FPS distinct, 0.050 ms readback per output"

    def test_12_exact_output_windows_without_generated_frames(self):
        r=raw_720_receipt(self.lines(),3101)
        self.assertTrue(r["complete"])
        self.assertEqual(r["raw_new_game_draws"],720)
        self.assertEqual(r["pixel_changes"],708)
        self.assertEqual(r["new_draws_per_second"],50)
        self.assertEqual(r["slowest_60_output_new_draws_per_second"],50)

    def test_twelve_blocks_for_every_anchor_alignment(self):
        for anchor in range(3062, 3122):
            with self.subTest(anchor=anchor):
                r = raw_720_receipt(self.lines(), anchor)
                self.assertTrue(r["complete"])
                self.assertEqual(r["frames"], list(range(3840, 4501, 60)))
                self.assertFalse(raw_720_receipt(list(self.lines())[:-2], anchor)["complete"])

    def test_geometry_uses_the_same_twelve_blocks_as_fps(self):
        lines = list(self.lines())
        for frame in range(3780, 4501, 60):
            draws = 999 if frame == 3780 else 220 if frame == 4500 else 100
            lines.append(f"Metal 4 replay at {frame} (60 outputs): GPU 10 ms, worker wait 2 ms, 3 passes, 4 commits")
            lines.append(f"Metal 4 geometry {draws} draws, 0 folded clears, waits slot=0 result=0, missing GPU samples=0")
        self.assertEqual(raw_720_receipt(lines, 3101)["draws_per_output"], 110)
        for bad in (lines[:-1], lines + lines[-1:], lines + lines[-2:-1],
                    lines[:-1] + [lines[-1][:-1] + "1"],
                    lines[:-1] + ["Metal 4 replay at 4560 (invalid)", lines[-1]]):
            self.assertNotIn("draws_per_output", raw_720_receipt(bad, 3101))
        self.assertNotIn("draws_per_output", raw_720_receipt(lines, None))

    def test_missing_duplicate_or_generated_rejected(self):
        rows=list(self.lines())
        self.assertFalse(raw_720_receipt(rows[1:],3101)["complete"])
        self.assertFalse(raw_720_receipt([*rows,rows[0]],3101)["complete"])
        rows[0]=rows[0].replace("0 generated","1 generated")
        self.assertFalse(raw_720_receipt(rows,3101)["complete"])

    def test_per_frame_raw_intervals_must_agree_with_every_block(self):
        lines=list(self.lines())
        for frame in range(3781,4501):
            changed=0 if (frame-3781)%60==59 else 1
            lines.append(f"Mac exact output {frame}: 20000000 ns, drawn=1, changed={changed}, generated=0")
        receipt=raw_720_receipt(lines,3101)
        self.assertTrue(receipt["precise_intervals"]["complete"])
        self.assertEqual(receipt["precise_intervals"]["new_draw_p99_ms"],20)
        self.assertEqual(receipt["precise_intervals"]["worst_sliding_60_output_new_draws_per_second"],50)
        self.assertEqual(receipt["precise_intervals"]["new_draw_low1_count"],8)
        self.assertEqual(receipt["precise_intervals"]["new_draw_low1_fps"],50)
        # Slowest eight total 200 ms. Keep totals per block unchanged.
        lines[-1]=lines[-1].replace("20000000","60000000")
        for i in range(2,6):
            lines[-i]=lines[-i].replace("20000000","10000000")
        self.assertEqual(raw_720_receipt(lines,3101)["precise_intervals"]["new_draw_low1_fps"],40)
        lines[-1]=lines[-1].replace("60000000","60000001")
        self.assertFalse(raw_720_receipt(lines,3101)["precise_intervals"]["complete"])
