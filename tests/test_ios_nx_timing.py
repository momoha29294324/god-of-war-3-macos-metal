from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TESTS=Path(__file__).resolve().parent

@unittest.skipUnless(sys.platform=="darwin","Darwin counters and stdio")
class NxTiming(unittest.TestCase):
    def test_upstream_windows_through_both_host_sinks(self):
        ios=TESTS.parent/"packaging/ios"
        for flag in ("G3_NX_TIMING_TEST","G3_NATIVE_NX_TIMING"):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp); binary=p/"summary"
                subprocess.run(["cc","-std=gnu11","-DG3_MOBILE_TEST","-D"+flag,
                                "-Wall","-Wextra","-Werror","-I",ios,TESTS/"ios_nx_timing.c",
                                ios/"NxTiming.c",ios/"MobileLog.c","-o",binary],check=True)
                run=subprocess.run([binary,p],check=True,capture_output=True,text=True)
                log=(p/"log.txt").read_text() if flag=="G3_NX_TIMING_TEST" else run.stderr
                self.assertEqual(log.count("guest Flip interval through flip"),3)
                for flip,p99,over in ((300,20,"299/299"), (600,100,"300/300"), (900,16,"0/299")):
                    line=next(row for row in log.splitlines() if f"guest Flip interval through flip {flip}:" in row)
                    self.assertIn(f"p99 {p99:.2f}",line)
                    self.assertTrue(line.endswith(over))
                self.assertEqual(log.count("archive lookups found 3 / 2.0 ms, found none 2 / 4.0 ms"),1)
                self.assertEqual(log.count("built 1 (0.0 ms looking up, 13.0 ms building)"),1)
                self.assertEqual(log.count("2 waits / 4.0 ms"),1)
                self.assertEqual(log.count("present command buffer GPU time over 600 presents"),1)
                self.assertIn("p50 2.000 ms, p95 2.000 ms, max 2.000 ms",log)
                self.assertNotIn("NVN submit+present",log)
                self.assertNotIn("top yielders",log)

                if flag=="G3_NX_TIMING_TEST":
                    self.assertNotIn("guest-flip-gap",log)
                    subprocess.run([binary,p,"hitches"],check=True)
                    logged=(p/"log.txt").read_text()
                    self.assertEqual(logged.count("guest-flip-gap scene=1"),12)
                    self.assertEqual(logged.count("guest-flip-gap-limit"),1)
                    self.assertNotIn("guest-flip-gap scene=2",logged)
                    for owner,normal,reserve in (("demand",40,12),("warm",20,6)):
                        self.assertEqual(logged.count(f"pso-hitch kind=archive owner={owner}"),normal)
                        self.assertEqual(logged.count(f"pso-hitch kind=live-ps-library owner={owner}"),reserve)
                        self.assertEqual(logged.count(f"pso-hitch-limit owner={owner}\n"),1)
                        self.assertEqual(logged.count(f"pso-hitch-limit owner={owner} reserve=long"),1)
