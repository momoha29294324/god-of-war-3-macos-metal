# SPDX-License-Identifier: GPL-2.0-or-later
import importlib.util
import io
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("metal_gpu_counters",
    Path(__file__).resolve().parents[1] / "tools/metal_gpu_counters.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

VALUES = """<node>
<row><event-time>10</event-time><uint32 id="2">25</uint32>
<fixed-decimal>3.5</fixed-decimal><uint64 id="4">101</uint64></row>
<row><event-time>20</event-time><uint32 ref="2"/>
<fixed-decimal>6.5</fixed-decimal><uint64 ref="4"/></row></node>"""
INFO = """<node><row><event-time>0</event-time><uint32 ref="2"/>
<gpu-counter-name>GPU Read Bandwidth</gpu-counter-name>
<uint64>999</uint64><uint64 ref="4"/></row></node>"""


class CounterTest(unittest.TestCase):
    def parse(self, rows):
        return tool.summarize(io.StringIO("<trace-query-result>" + rows + "</trace-query-result>"))

    def test_shared_ids_across_tables(self):
        self.assertEqual(self.parse(VALUES + INFO), {"GPU Read Bandwidth": {
            "samples": 2, "first_ns": 10, "last_ns": 20, "mean": 5, "p95": 6.5, "max": 6.5}})

    def test_reject_mixed_or_partial_export(self):
        for rows in ("", INFO, VALUES, VALUES + INFO + INFO, VALUES + INFO.replace('ref="4"/>', '>202</uint64>'),
                     VALUES.replace("6.5", "nan") + INFO, VALUES.replace(">20<", ">9<") + INFO):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.parse(rows)
