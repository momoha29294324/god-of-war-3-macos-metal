from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from ios_pacing_evidence import analyze


def window(copied,n,rate="26.1",callbacks=160):
    return (f"present-pacing scene=1 picture=3925 window_ms=6000.0 window=time copied={copied} "
            f"attributed_copies={copied} new_copied_sources={copied} cap_deferrals=0 opportunities=160 "
            f"nil_drawable=0 submitted=160 callbacks={callbacks} presented={n} rate={rate} invalid_time=2 "
            f"duplicate_time=0 new_picture={n} repeat_picture=0 unknown_picture=0 new_source={n} "
            "repeat_source=0 unknown_source=0")


class Evidence(unittest.TestCase):
    def report(self,cap,w):
        return analyze([f"preplay-graphics presentation-cap={cap} drawable-width=960",w,
            "present-driver-targets scene=1 mode=metal-display-link callbacks=120 rate=30.00 max_gap_ms=33.40",
            "present-actual-intervals scene=1 picture=3925 timestamps=159 overflow=0 valid=1 p95_ms=34.20 max_ms=109.20"])

    def test_modes_and_separate_actual(self):
        a=self.report(30,window(240,159))
        self.assertEqual(a["windows"][0]["classification"],"fixed-30 output shortfall despite copy supply")
        self.assertEqual(a["windows"][0]["actual_intervals"]["max_ms"],"109.20")
        self.assertEqual(a["driver_targets"][0]["max_gap_ms"],"33.40")
        self.assertEqual(self.report(0,window(160,159))["windows"][0]["classification"],"auto low copy supply")
        self.assertEqual(analyze([window(240,159)])["windows"][0]["classification"],"insufficient or mixed evidence")

    def test_negative_and_sparse_feedback(self):
        a=self.report(30,window(240,0,rate="-1.0",callbacks=0))
        self.assertEqual(a["windows"][0]["confirmed_rate"],-1.0)
        self.assertEqual(a["windows"][0]["classification"],"insufficient positive presentation feedback")
        self.assertEqual(self.report(30,window(240,20))["windows"][0]["classification"],"insufficient or mixed evidence")

    def test_interval_union(self):
        gap="guest-flip-gap scene=1 prev=1 next=2 start_ns=100 end_ns=200"
        a="pso-hitch kind=join owner=demand ok=1 start_ns=150 end_ns=250 key=none"
        b="pso-hitch kind=compiler owner=warm ok=1 start_ns=80 end_ns=160 key=none"
        r=analyze([a,gap,b,a])
        self.assertEqual(r["guest_flip_overlap"][0]["any_union_ns"],100)
        self.assertEqual(r["guest_flip_overlap"][0]["demand_union_ns"],50)
        self.assertEqual(r["guest_flip_overlap"][0]["warm_union_ns"],60)
        self.assertEqual(r["guest_flip_overlap"][0]["demand_by_stage_ns"],{"join":50})

    def test_pipeline_trace_limit_does_not_hide_cumulative_counters(self):
        r=analyze(["pso-archive-plan seed=21 invalid=2 invalidSeed=0 invalidUser=2",
                   "pso-hitch-limit owner=demand",
                   "pso-compile-session demand=3 unkeyed=2",
                   "pso-compile-session demand=5 unkeyed=2 demandLive=4"])
        self.assertEqual(r["pipeline_snapshots"]["pso-archive-plan"]["invalidUser"],2)
        self.assertEqual(r["pipeline_snapshots"]["pso-compile-session"],
                         dict(demand=5,unkeyed=2,demandLive=4))
        self.assertEqual(r["trace_limits"],["pso-hitch-limit owner=demand"])

    def test_repeated_picture_does_not_cross_join_intervals(self):
        actual="present-actual-intervals scene=1 picture=3925 timestamps=159 overflow=0 valid=1 p95_ms=34.20 max_ms=109.20"
        r=analyze([window(240,159),actual,window(240,159)])
        self.assertEqual([row["actual_intervals"] for row in r["windows"]],[None,None])
