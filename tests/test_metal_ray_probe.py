# SPDX-License-Identifier: GPL-2.0-or-later
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import metal_ray_probe as probe
import shader_tuning as tune


class RayProbe(unittest.TestCase):
    def test_mutually_exclusive(self):
        with patch.dict(os.environ, G3_OFFLINE_TUNE="rays,ray_zero"):
            with self.assertRaisesRegex(ValueError, "one ray mask"):
                tune.enabled()

    def test_sparse_reduction(self):
        for weighted in (False, True):
            src = "    constant uint& ssbo_1BufferSize = sizes[1];\n"
            src += "".join(f"    float4 _{i} = fs_img0.sample(s, uv);\n" for i in range(9))
            if weighted:
                src += "".join(f"    float _{20+i} = as_type<float>(w{i});\n" for i in range(9))
            count = 3 if weighted else 6
            src += "".join(f"    float _{40+i} = fma(x, y, z);\n" for i in range(count))
            src += "".join(f"    out.frag_color0.{lane} = _{40+count-1-i};\n" for i, lane in enumerate("xyz"))
            src += "    out.frag_color0.w = alpha;\n    return out;\n"
            name = "g3_" + (probe.FILTER if weighted else probe.RADIAL) + "_0"
            self.assertEqual(tune.tune(src.encode(), name, []), src.encode())
            with self.assertRaisesRegex(ValueError, "ray mask graph"):
                tune.tune(src.encode(), name, ["rays"])
            with patch.dict(tune.RAY_GRAPHS, {tune.arithmetic_graph(src): (count, 9 if weighted else 0)}):
                out = tune.tune(src.encode(), name, ["ray_zero"]).decode()
                grey = tune.tune(src.encode(), name, ["rays"]).decode()
            self.assertEqual(grey.count(" ^ "), 9)
            self.assertLess(grey.rindex(".sample("), grey.index("if ("))
            self.assertEqual(grey.count("fma("), count)
            self.assertIn("else out.frag_color0.xy = out.frag_color0.zz;", grey)
            self.assertIn("out.frag_color0.z =", grey.split("if (")[0])
            self.assertIn("out.frag_color0.w = alpha;", grey.split("else ")[1])
            self.assertEqual(out.count(".sample("), 9)
            self.assertLess(out.rindex(".sample("), out.index("if ("))
            self.assertEqual(out.count("isfinite("), 9 if weighted else 0)
            self.assertEqual(out.count("fma("), count)
            self.assertEqual(out.count("as_type<uint3>"), 9)
            self.assertIn("out.frag_color0.w = alpha;", out)
            for index, dest in enumerate("zyx"):
                branch = out.split(f"if (present.{'xyz'[index]} != 0u)")[1].split("}")[0]
                self.assertIn(f"float _{40+index} =", branch)
                self.assertIn(f"out.frag_color0.{dest} =", branch)

    def test_complete_chain_required(self):
        lines = [f"G3 ray check job=4010 step={i} pixels={921600 if i==42 else 230400} "
                 "changed=0 peak=0 black=0 grey=1" for i in range(37, 43)]
        self.assertEqual(probe.pixels(lines)["pixels"], 2073600)
        for bad in ([], lines[:-1], lines + lines[:1], [lines[0].replace("peak=0", "peak=1"), *lines[1:]]):
            with self.assertRaises(ValueError):
                probe.pixels(bad)

    def test_abba(self):
        rows = {k: dict(total=v) for k, v in enumerate([100, 85, 75, 100, 999], 4000)}
        data = probe.paired(rows)
        self.assertEqual(data["blocks"], 1)
        self.assertEqual(data["microseconds"]["total"], dict(A=100, B=80, paired_delta=20, wins=1))
        rows.pop(4002)
        with self.assertRaises(ValueError):
            probe.paired(rows)

    def test_program_sequence(self):
        stamps, labels, totals, writers = {}, {}, {}, {}
        for job in range(4000, 4004):
            stamps[job] = []
            writers[job, 0, 1] = 1
            totals[job] = {"span_ms": 1}
            for i, ps in enumerate(probe.CHAIN):
                idx = job % 2 + i
                programs = [dict(op="first-ps", shader=ps)]
                if 1 <= i <= 5:
                    programs.append(dict(op="ray-" + "ABBA"[job % 4], shader=ps))
                labels[job, idx] = programs
                stamps[job].append(SimpleNamespace(idx=idx, us=100, kind="R", start=i*100,
                    draws=1, w=640 if i < 6 else 1280, h=360 if i < 6 else 720, cfmt=81 if i < 6 else 80))
        with patch.object(probe, "read_log", return_value=(stamps, totals, labels, {}, writers)):
            self.assertEqual(probe.timings([])["microseconds"]["total"]["A"], 600)
            labels[4000, 3][1]["op"] = "ray-B"
            with self.assertRaisesRegex(ValueError, "Wrong variant"):
                probe.timings([])
            labels[4000, 3][1]["op"] = "ray-A"
            stamps[4001].pop()
            with self.assertRaisesRegex(ValueError, "Missing timestamp"):
                probe.timings([])
