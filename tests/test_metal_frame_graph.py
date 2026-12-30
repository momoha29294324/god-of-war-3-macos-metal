# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import metal_frame_graph as graph

TRACE = """job 50
begin 0 R 0
image color 0 a a 0 0 8 4 1 1 80 1
actions 0 0 2 1
end 0 0
image ps 0 a b 0 0 8 4 1 1 81 1
begin 1 R 1
image color 0 c c 0 0 8 4 1 1 80 1
actions 0 0 1 1
draw 0000000000000001 0000000000000002 3 1 0 0
break 7 0
end 1 1
eop 58 2 31
image output 2 c c 0 0 8 4 1 1 80 1
seal 58"""
LOG = """VideoOut guest-eop job=58 accepted=58 slot=2 writerSlot=2 storage=1 write=31 directMatch=1 retired=58 open=0
[graph-flip] 43 58 2 31
[gnm-program] F50 1 first-ps 0000000000000002 8 4 1
[gpuprof] F50 0 1.0 us render pass 80 8x4 colors 1 depth 0 loads 0 draws 0 start +0.0 seg 0 load 0 KB store 0 KB fmt 80/0
[gpuprof] F50 1 3.0 us render pass 81 8x4 colors 1 depth 0 loads 1 draws 1 start +2.0 seg 1 load 0 KB store 0 KB fmt 80/0
[gpuprof] frame 50: render 0.00 ms, compute / copy 0.00 ms over 2 encoders (2 render passes, attachments load 0.0 MB store 0.0 MB), first start to last end 0.01 ms"""


def fixture(trace=TRACE, log=LOG):
    job = graph.read_trace(trace.splitlines())[50]
    graph.join_job(job, graph.read_log(log.splitlines()))
    graph.dependencies(job)
    return job


SHADOW = """job 50
begin 0 R 0
image depth 0 a a 0 0 2048 2048 1 1 260 1
actions 0 0 2 1
image stencil 0 a a 0 0 2048 2048 1 1 260 1
actions 0 0 2 1
draw a80c854a2e2637ea a80c854a850abe7d 3 1 0 0
break 18 0
end 0 1
begin 1 R 1
image depth 0 a a 0 0 2048 2048 1 1 260 1
actions 0 0 1 1
draw 1 2 3 1 0 0
break 8 0
end 1 1
image ps 0 b b 0 0 1280 720 1 1 55 1
image ps 1 a d 0 0 2048 2048 1 1 260 1
begin 2 R 1
image color 0 c c 0 0 1280 720 1 2 80 1
actions 0 0 1 1
image stencil 0 e e 0 0 1280 720 1 2 260 1
actions 0 0 1 1
draw 78458896d381d0b6 78458896aae103da 4 1 0 0
break 0 0
end 2 1
eop 58 2 31
image output 2 c c 0 0 1280 720 1 2 80 1
seal 58"""


def shadow_job(trace):
    job = graph.read_trace(trace.splitlines())[50]
    for n in job["nodes"]:
        n.update(us=1, programs=[dict(shader=n["draws"][0]["ps"])])
    graph.dependencies(job)
    graph.annotate(job)
    return job


class FrameGraph(unittest.TestCase):
    def test_mesh_fields_require_a_real_depth_draw(self):
        trace = SHADOW.replace("draw 1 2", "mesh 3 40 6\ndraw 1 2")
        n = shadow_job(trace)["nodes"][1]
        self.assertEqual((n["mesh_draws"], n["mesh_fields"]), (1, 2))
        self.assertEqual(n["draws"][0]["mesh"], dict(attributes=3, stride=40, shared_mask=6))
        for marker in ("mesh 3 40 0", "mesh 3 40 7", "mesh 3 40 8", "mesh 3 48 6",
                       "mesh 13 40 6", "mesh 3 40 6\nmesh 3 40 6", "mesh 3 40 6\nquad"):
            with self.subTest(marker=marker), self.assertRaises(ValueError):
                graph.read_trace(trace.replace("mesh 3 40 6", marker).splitlines())
        with self.assertRaises(ValueError):
            graph.read_trace(SHADOW.replace("break 8", "mesh 3 40 6\nbreak 8").splitlines())
        with self.assertRaises(ValueError):
            graph.read_trace(TRACE.replace("draw ", "mesh 3 40 6\ndraw ").splitlines())

    def test_projection_follows_depth_load_to_its_clear(self):
        for vs, ps in graph.SHADOW_PROGRAMS:
            for samples in (1, 2):
                trace = SHADOW.replace("78458896d381d0b6 78458896aae103da", vs+" "+ps)
                job = shadow_job(trace.replace("1280 720 1 2", f"1280 720 1 {samples}"))
                self.assertEqual(job["shadow_chains"], [dict(depth=[0, 1], projection=2, resource="T001")])
                self.assertEqual([n["stage"] for n in job["nodes"]], ["阴影深度", "阴影深度", "阴影投影"])

    def test_reusing_one_shadow_texture_starts_a_new_version(self):
        body, end = SHADOW.split("eop ")
        second = body[body.index("begin "):]
        for index in range(3):
            for marker in ("begin", "end"):
                second = second.replace(f"{marker} {index} ", f"{marker} {index+3} ")
        job = shadow_job(body + second + "eop " + end)
        self.assertEqual([(c["depth"], c["projection"]) for c in job["shadow_chains"]],
                         [([0, 1], 2), ([3, 4], 5)])
        self.assertEqual({c["resource"] for c in job["shadow_chains"]}, {"T001"})

    def test_projection_rejects_wrong_plane_or_missing_producer(self):
        for old, new in [("ps 1 a", "ps 1 f"), ("ps 1 a", "ps 2 a"), ("break 18 0", "break 18 1"),
                         ("break 8 0", "break 0 0"), ("2048 2048", "1024 1024"), ("4 1 0 0", "3 1 0 0"),
                         ("78458896d381d0b6", "1"), ("1 2 80", "1 2 81")]:
            with self.subTest(old=old):
                self.assertEqual(shadow_job(SHADOW.replace(old, new))["shadow_chains"], [])

    def test_shadow_hold_is_inside_the_cleared_encoder(self):
        trace = SHADOW[:SHADOW.index("break 18")] + "shadow-hold 1\n" + SHADOW[SHADOW.index("draw 1 2"):]
        trace = trace.replace("end 1 1", "end 0 2").replace("begin 2 R", "begin 1 R").replace("end 2 1", "end 1 1")
        job = shadow_job(trace)
        self.assertEqual(job["nodes"][0]["shadow_hold"], 1)
        self.assertEqual(job["shadow_chains"][0]["depth"], [0])
        for old, new in [("shadow-hold 1", "shadow-hold 2"), ("2048", "512"), ("2 3 1 0 0", "2 3 1 1 0"),
                         ("shadow-hold 1", "shadow-hold 1\nshadow-hold 1")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                graph.read_trace(trace.replace(old, new).splitlines())

    def test_quad_hold_is_at_a_real_boundary_before_a_packed_draw(self):
        draw = "draw 558438755163cc2e 55843875f540132a 6 1 0 0"
        trace = TRACE.replace("break 7 0", f"quad-hold 1\nquad\n{draw}\nbreak 7 0").replace("end 1 1", "end 1 2")
        self.assertEqual(graph.read_trace(trace.splitlines())[50]["nodes"][1]["quad_hold"], 1)
        for invalid in ("quad-hold 2\nquad", "quad-hold 1", "quad-hold 1\nquad-hold 1\nquad"):
            with self.assertRaises(ValueError):
                graph.read_trace(trace.replace("quad-hold 1\nquad", invalid).splitlines())

    def test_quad_stream_marker_requires_exact_draw_and_attachments(self):
        draw = "draw 558438755163cc2e 55843875f540132a 6 1 0 0"
        trace = TRACE.replace("draw 0000000000000001 0000000000000002 3 1 0 0",
                              "image depth 0 d d 0 0 8 4 1 1 260 1\nactions 0 0 1 1\nquad\n" + draw)
        trace = trace.replace("8 4", "1280 720")
        n = graph.read_trace(trace.splitlines())[50]["nodes"][1]
        n["programs"] = [dict(op="first-ps", shader="55843875f540132a")]
        self.assertTrue(n["draws"][0]["interleaved"])
        self.assertEqual(graph.stage(n, set()), "末段四边形（交错顶点）")
        n["images"][0]["samples"] = 2
        with self.assertRaises(ValueError):
            graph.stage(n, set())
        for invalid in (draw.replace("6 1", "3 1"), draw.replace("5584", "5583"), "quad\n" + draw):
            with self.assertRaises(ValueError):
                graph.read_trace(trace.replace(draw, invalid).splitlines())

    def test_nine_input_prefix_counts_only_masked_intervals(self):
        lead = dict(vs="45ba1f549ca1c413", ps="45ba1f5416e28ec2")
        other = dict(vs="558438755163cc2e", ps="55843875f540132a")
        node = dict(overlay=[(1, 1), (5, 2), (6, 1)],
                    draws=[lead, lead, lead, other, lead, lead, lead])
        self.assertEqual(graph.overlay_prefix_ranges(node), [[2, 3], [5, 5], [7, 7]])

    def test_overlay_switches_keep_two_distinct_colors(self):
        draw = "draw 423cbad4798c023d 423cbad4a8ceedf0 3 1 0 0"
        trace = TRACE.replace("draw 0000000000000001 0000000000000002 3 1 0 0",
                              "image color 1 d d 0 0 8 4 1 1 80 1\nactions 0 0 1 1\n"
                              "image depth 0 e e 0 0 8 4 1 1 260 1\nactions 0 0 2 1\n"
                              "image stencil 0 e e 0 0 8 4 1 1 260 1\nactions 0 0 2 1\n"
                              f"{draw}\noverlay 1\n{draw}\noverlay 2\n{draw}")
        trace = trace.replace("end 1 1", "end 1 3").replace("8 4", "1280 720")
        node = graph.read_trace(trace.splitlines())[50]["nodes"][1]
        node["programs"] = [dict(op="first-ps", shader="423cbad4a8ceedf0")]
        self.assertEqual(node["overlay"], [(1, 1), (2, 2)])
        self.assertEqual(graph.stage(node, set()), "末段叠加（保留双目标）")
        node["draws"][1]["bindings"] = [dict(root="d")]
        with self.assertRaises(ValueError):
            graph.stage(node, set())
        for invalid in ("overlay 2", "overlay 1\noverlay 2"):
            with self.assertRaises(ValueError):
                graph.read_trace(trace.replace("overlay 1", invalid).splitlines())

    def test_particle_depth_requires_distinct_input_and_stencil_clear(self):
        source = dict(role="ps", format=260, root=4)
        node = dict(kind="R", count=3, programs=[dict(op="first-ps", shader="cf6a05f19eaf8a09")],
                    images=[dict(role="color", format=80, load=0, root=i) for i in (1, 2)] +
                           [dict(role=r, load=2, root=3) for r in ("depth", "stencil")],
                    draws=[dict(ps="cf6a05f19eaf8a09", indices=3, bindings=[source])] +
                          [dict(ps="2bde139bde4ef56e", indices=4, bindings=[]) for _ in range(2)])
        self.assertEqual(graph.stage(node, set()), "深度生成与双目标填充")
        node["count"] += 1
        node["draws"].append(dict(ps="30e354c9fa8dbe71"))
        self.assertEqual(graph.stage(node, set()), "深度生成、双目标填充与粒子绘制")
        source["root"] = 1
        with self.assertRaises(ValueError):
            graph.stage(node, set())
        source["root"] = 4
        node["images"][-1]["load"] = 1
        with self.assertRaises(ValueError):
            graph.stage(node, set())

    def test_particle_prefix_requires_two_full_strips_and_depth(self):
        node = dict(kind="R", count=3, programs=[dict(op="first-ps", shader="2bde139bde4ef56e")],
                    images=[dict(role="color", format=80, load=0, root=i) for i in (1, 2)] +
                           [dict(role="depth", load=1, root=3)],
                    draws=[dict(ps="2bde139bde4ef56e", indices=4, bindings=[]) for _ in range(2)] +
                          [dict(ps="30e354c9fa8dbe71")])
        self.assertEqual(graph.stage(node, set()), "双目标填充与粒子绘制")
        node["draws"].pop()
        node["count"] = 2
        self.assertEqual(graph.stage(node, set()), "双目标填充（未接入粒子）")
        node["images"][1]["root"] = 3
        with self.assertRaises(ValueError):
            graph.stage(node, set())

    def test_mapped_fills_keep_two_writers(self):
        trace = TRACE.replace("actions 0 0 2 1\nend 0 0",
                              "actions 0 0 0 1\nimage color 1 d d 0 0 8 4 1 1 81 1\nactions 0 0 0 1\nend 0 2")
        trace = trace.replace("begin 1 R", "image ps 1 d d 0 0 8 4 1 1 80 1\nbegin 1 R")
        label = "[gnm-program] F50 0 fullscreen 2bde139bde4ef56e 8 4 1\n"
        log = label*2 + LOG.replace("colors 1 depth 0 loads 0 draws 0", "colors 2 depth 0 loads 0 draws 2")
        job = fixture(trace, log)
        self.assertEqual(graph.stage(job["nodes"][0], set()), "双目标填充")
        self.assertEqual(len({edge[2] for edge in job["edges"] if edge[:2] == (0, 1)}), 2)
        for bad in (trace.replace("color 1 d d", "color 1 a a"),
                    trace.replace("actions 0 0 0 1", "actions 0 0 1 1"),
                    trace.replace("1 1 81 1", "1 1 80 1")):
            with self.assertRaises(ValueError):
                fixture(bad, log)
        with self.assertRaises(ValueError):
            fixture(trace, log[len(label):])

    def test_grade_attachment_load_and_lut(self):
        lut = dict(role="ps", slot=1, depth=32)
        node = dict(kind="R", count=1, programs=[dict(shader="a8c2265fd27a6203")],
                    images=[dict(role="color", format=80, load=1)], draws=[dict(bindings=[lut])])
        self.assertEqual(graph.stage(node, set()), "颜色分级（片上读取）")
        node["draws"][0]["bindings"].insert(0, dict(role="ps", slot=0, depth=1))
        self.assertEqual(graph.stage(node, set()), "颜色分级（快照采样）")

    def test_joined_output_requires_ordered_programs_and_distinct_input(self):
        trace = TRACE.replace("image ps 0 a b 0 0 8 4 1 1 81 1\n", "")
        trace = trace.replace("draw 0000000000000001 0000000000000002 3 1 0 0\nbreak 7 0\nend 1 1",
                              "image sample 0 a b 0 0 8 4 1 1 80 1\nend 1 2")
        log = LOG.replace("draws 1", "draws 2").replace(
            "first-ps 0000000000000002 8 4 1",
            "fullscreen 2bde139bde4ef56e 8 4 1\n[gnm-program] F50 1 fullscreen 6d2dc8a47f6d9c23 8 4 1")
        job = fixture(trace, log)
        self.assertEqual(job["draws"], 2)
        self.assertEqual(graph.stage(job["nodes"][1], set()), "全屏填充与输出转换")
        with self.assertRaises(ValueError):
            fixture(trace.replace("sample 0 a", "sample 0 c"), log)
        with self.assertRaises(ValueError):
            fixture(trace, log.replace("2bde139bde4ef56e", "6d2dc8a47f6d9c23"))

    def test_scene_color_follows_only_the_resolved_slot_and_loaded_versions(self):
        def color(name, slot=0, samples=2, store=1):
            return dict(resource=name, role="color", slot=slot, samples=samples, store=store)

        def render(*images):
            return dict(kind="R", programs=[], images=list(images))

        nodes = [render(color("scene")), render(color("scene")), render(color("scene")),
                 render(color("scene", store=3), color("other", 1, store=3),
                        dict(resource="flat", role="resolve", slot=0),
                        dict(resource="unused", role="resolve", slot=1)),
                 dict(kind="R", id=4, programs=[dict(shader="475a4146e3a74097")])]
        # Reusing the same storage after a clear must not classify the old pass.
        edges = [(1, 2, "scene", "color", "load"), (2, 3, "scene", "color", "load"),
                 (3, 4, "flat", "color", "ps")]
        job = dict(nodes=nodes, edges=edges)
        self.assertEqual(graph.scene_color_writers(job), {1: {"scene"}, 2: {"scene"}, 3: {"scene"}})
        nodes[3]["images"][0]["store"] = 1
        self.assertEqual(graph.scene_color_writers(job), {})
        # A direct single-sample writer needs no resolve.
        nodes[3] = render(color("flat", samples=1))
        self.assertEqual(graph.scene_color_writers(job), {3: {"flat"}})

    def test_exposure_tail_tracks_both_outputs(self):
        images = [dict(role=role, slot=i, width=w, height=h, samples=1, root=str(i), format=65)
                  for i, (role, w, h) in enumerate([("sample", 40, 45), ("write", 8, 9), ("write", 1, 1)])]
        node = dict(kind="C", count=0, images=images, programs=[dict(op="exposure-tail", shader="7c0bee17cbe29a81")])
        self.assertEqual(graph.stage(node, set()), "曝光缩减（线程组）")
        images[-1]["root"] = images[0]["root"]
        with self.assertRaises(ValueError):
            graph.stage(node, set())

    def test_resize_labels_follow_attachment(self):
        for role, label in (("color", "颜色缩放"), ("depth", "深度缩放")):
            node = dict(kind="R", count=1, images=[dict(role=role)], programs=[dict(op="resize")])
            self.assertEqual(graph.stage(node, set()), label)

    def test_flip_and_views(self):
        job = fixture()
        self.assertEqual((job["flip"], job["draws"], job["encoder_us"]), (43, 1, 4.0))
        self.assertEqual(job["edges"], [(0, 1, "T001", "color", "ps"), (1, 2, "T002", "color", "output")])
        self.assertEqual(job["inputs"], [(1, "T002", "color", "load", "external")])

    def test_joined_motion_prefix_preserves_draw_order(self):
        prefix = "29966d1be34790b4"
        trace = TRACE.replace("0000000000000002", prefix)
        log = LOG.replace("0000000000000002", prefix)
        self.assertEqual(graph.stage(fixture(trace, log)["nodes"][1], set()), "运动矢量准备")
        trace = trace.replace("break 7", "draw d0b03eeba10c6e6b d0b03eebc03ffde3 120 1 0 0\nbreak 7")
        combined = fixture(trace.replace("end 1 1", "end 1 2"), log.replace("draws 1", "draws 2"))
        node = combined["nodes"][1]
        self.assertEqual(graph.stage(node, set()), "运动矢量准备与绘制")
        self.assertEqual([d["indices"] for d in node["draws"]], [3, 120])
        self.assertEqual(combined["draws"], 2)

    def test_depth_and_stencil_views_remain_separate_dependencies(self):
        trace = TRACE.replace("image color 0 a a 0 0 8 4 1 1 80 1",
                              "image depth 0 a a 0 0 8 4 1 1 260 1\nactions 0 0 2 1\n"
                              "image stencil 0 a a 0 0 8 4 1 1 260 1")
        trace = trace.replace("image ps 0 a b 0 0 8 4 1 1 81 1\nbegin 1 R 1",
                              "begin 1 R 1\nimage sample 0 a a 0 0 8 4 1 1 260 1\n"
                              "image sample 1 a b 0 0 8 4 1 1 261 1")
        shader = "29966d1be34790b4"
        job = fixture(trace.replace("0000000000000002", shader), LOG.replace("0000000000000002", shader))
        node = job["nodes"][1]
        for plane in ("depth", "stencil"):
            self.assertIn((0, 1, "T001", plane, "sample"), job["edges"])
        self.assertEqual(graph.stage(node, set()), "运动矢量准备（直读深度和模板）")
        node["images"][1]["root"] = "another"
        self.assertEqual(graph.stage(node, set()), "运动矢量准备")
        node["images"].pop(1)
        node["programs"][0]["shader"] = "782d705bc1c01219"
        self.assertEqual(graph.stage(node, set()), "全分辨率深度转换（直读深度）")

    def test_discard_breaks_version(self):
        job = fixture(TRACE.replace("2 1\nend 0", "2 0\nend 0"))
        self.assertEqual(len(job["edges"]), 1)
        self.assertIn((1, "T001", "color", "ps", "discarded"), job["inputs"])

    def test_clear_without_timestamp_keeps_ordinal(self):
        log = "\n".join(line for line in LOG.splitlines() if "F50 0 " not in line)
        job = fixture(log=log)
        self.assertIsNone(job["nodes"][0]["us"])
        self.assertEqual(job["nodes"][1]["us"], 3.0)

    def test_query_counter_and_dispatch(self):
        job = fixture()
        producer, draw = job["nodes"]
        producer["visibility"] = [7, 13, 5]
        draw["id"] = 2
        draw["draws"][0].update(predicate=1, counter=[7, 16])
        job["nodes"].insert(1, dict(id=1, kind="C", programs=[dict(op="predicate")],
                                    count=0, images=[], draws=[], us=1.1))
        job["outputs"][0]["after"] = 3
        graph.dependencies(job)
        self.assertIn((0, 1, "Q7", "buffer", "visibility"), job["edges"])
        self.assertIn((1, 2, "indirect", "buffer", "predicate"), job["edges"])

    def test_six_separate_jobs_and_previous_flip(self):
        jobs, logs = {}, ["[graph-flip] 42 57 1 19"]
        for offset in range(6):
            text = TRACE.replace("job 50", f"job {50+offset}").replace("58", str(58+offset))
            text = text.replace("eop ", "commit 0 query\ncommit 1 present\neop ")
            jobs.update(graph.read_trace(text.splitlines()))
            line = LOG.replace("F50", f"F{50+offset}").replace("frame 50:", f"frame {50+offset}:")
            logs.extend(line.replace("58", str(58+offset)).replace("] 43 ", f"] {43+offset} ").splitlines())
        summary = dict(run_ok=True, anchor=40, pass_split_policy=dict(device="test"),
                       reference_inputs_within_tolerance=True)
        capture = jobs, graph.read_log(logs), summary
        comparison = graph.compare(capture)
        self.assertEqual(comparison["median_us"]["颜色绘制"], 3.0)
        self.assertEqual([r["flip"] for r in comparison["frames"]], list(range(43, 49)))
        self.assertTrue(all(r["prefix_draws"] == r["quad_draws"] == r["deferred_cuts"] == 0
                            for r in comparison["frames"]))
        with self.assertRaisesRegex(ValueError, "Previous flip"):
            graph.frame((jobs, graph.read_log(logs[1:]), summary), 50)

    def test_ping_pong_requires_binding_not_just_load(self):
        nodes = [dict(id=i, images=[dict(role="color", resource=r, width=8, height=4,
                                        samples=1, format=80)]) for i, r in enumerate("abab")]
        edges = [(0, 1, "a", "color", "ps"), (1, 2, "b", "color", "ps"), (2, 3, "a", "color", "load")]
        self.assertEqual(graph.ping_pong(dict(nodes=nodes, edges=edges)), {0, 1, 2})

    def test_stale_or_partial(self):
        for trace, log in [(TRACE[:-8], LOG), (TRACE, LOG.replace("directMatch=1", "directMatch=0")),
                           (TRACE.replace("a b 0 0", "a b 1 0"), LOG), (TRACE, LOG.replace("2 31", "2 30")),
                           (TRACE, LOG.replace("F50 0", "F50 1")), (TRACE, LOG.replace("F50 1 3.0", "bad")),
                           (TRACE.replace("end 1 1", "end 1 2"), LOG),
                           (TRACE.replace("output 2 c", "output 2 x"), LOG)]:
            with self.subTest(trace=trace, log=log), self.assertRaises(ValueError):
                fixture(trace, log)
