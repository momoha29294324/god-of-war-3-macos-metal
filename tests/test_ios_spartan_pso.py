# SPDX-License-Identifier: GPL-2.0-or-later
from collections import Counter
import hashlib
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging/ios"))
import pso_seed
import spartan_pso as sp
import spartan_shaders as fragments


def key(mask=15, blend=0, samples=1):
    data = bytearray(1592)
    for offset, value in ((180, 1), (184, 0x824a), (188, 0x07040506), (248, blend),
                          (280, mask), (312, 15), (316, 0xcc), (344, 4)):
        struct.pack_into("<I", data, offset, value)
    data[320] = data[322] = samples
    return bytes(data)


class SpartanPSO(unittest.TestCase):
    def test_uniform_alpha_retains_discard_and_earlier_branch(self):
        earlier = b"    if (!_2)\n    {\n        v = uv;\n    }\n"
        samples = b"    {\n        value = tex.sample(s, v);\n    }\n"
        discard = b"    if (_8)\n    {\n        discard_fragment();\n    }\n    return value;\n"
        source = (earlier + b"    if (!_8)\n" + samples +
                  b"    else\n    {\n        value = 0;\n    }\n" + discard)
        with patch.object(fragments, "ALPHA_SOURCE", hashlib.sha256(source).digest()):
            self.assertEqual(fragments.uniform_alpha_sampling(source), earlier + samples + discard)
            with self.assertRaisesRegex(ValueError, "alpha shader"):
                fragments.uniform_alpha_sampling(source.replace(b"v = uv", b"v = pos"))

    def test_uniform_alpha_selects_the_compiled_library(self):
        module = Mock(program=fragments.ALPHA_FRAGMENT)
        request = (module, (0, 1))
        resolver = Mock(routes={module.program: [0]})
        header = fragments.index.HEADER.pack(fragments.index.MAGIC, bytes(32), 1, 1)
        span = Mock()
        span.chunks.return_value = [header]
        requirements = dict(sha256=bytes(32).hex(), programs={})
        candidates = {fragments.index.sha(b"blob"): (b"blob", b"original", True)}
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(fragments, "compiler"),
            patch.object(fragments, "read_codes", return_value={module.program: b"code"}),
            patch.object(fragments, "specialize", return_value=(set(), candidates, True)),
            patch.object(fragments, "uniform_alpha_sampling", return_value=b"revised"),
            patch.object(fragments, "PrebakeMetal") as metal,
            patch.object(fragments.index, "write", side_effect=lambda path, *_: path.touch()),
            patch.object(fragments.index, "inspect", return_value={"objects": []}),
            patch("verify_prebake.verify", return_value={}),
            patch.object(fragments, "vertices", return_value=[]),
            patch("merge_prebakes.join"),
        ):
            root = Path(tmp)
            library = root / "fragment.metallib"
            library.write_bytes(b"compiled")
            metal.return_value.compile.return_value = library
            _, selected, stats = fragments.generate(
                root, root, root, 1, root, requirements, span, resolver, [request], [], uniform_alpha=True)
            metal.return_value.compile.assert_called_once_with(b"revised", "fragment")
            self.assertEqual(selected[request], hashlib.sha256(b"compiled").hexdigest())
            self.assertEqual(stats["fragments"]["uniform_alpha"], 1)

    def test_checked_in_spartan_predictions(self):
        data = pso_seed.read_bounded(sp.shader_image.spartan_seed_path())
        self.assertEqual(hashlib.sha256(data).hexdigest(),
                         "acf4581443b393d8096557541ade5390f955f1c01a545185931f34d53cc9db41")
        kinds = Counter()
        for kind, row in pso_seed.iter_rows(data, pso_seed.SEED_MAGIC, sp.TARGET):
            self.assertRegex(row[0], r"^sp/[0-9]+/[0-9]+$")
            kinds[kind] += 1
        self.assertEqual(kinds, {"R": 13640, "C": 3})

    def test_reject_truncation_and_unknown_abi_before_decoding(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)/"test.spm"
            for size in (24, 3792404):
                p.write_bytes(bytes(size))
                with self.assertRaisesRegex(ValueError, "SPSM"):
                    sp.capture(p)

    def test_bgra_masks_separate_alpha_and_unsupported_state(self):
        self.assertEqual(sp.attachments(key(1))[0], [81, 0, 1, 0, 0, 1, 0, 0, 8])
        self.assertEqual(sp.attachments(key(4, 0x61000504))[0], [81, 1, 4, 5, 0, 0, 1, 0, 2])
        self.assertEqual(sp.attachments(key(7))[0][-1], 14)
        self.assertEqual(sp.blend(0x6041140d), [1, 11, 14, 0, 1, 0, 3])
        for state in (key(samples=2), key(blend=0x4000001f), key()[:64]):
            with self.assertRaises(sp.Unsupported):
                sp.attachments(state)

    def test_vertex_signature_stride_and_reserved_slots(self):
        fetch = (1, 20 << 16, 10, (13 << 15) | (7 << 12) | 0xfac)
        sig, attrs, layouts = sp.vertex_state([fetch] * 12)
        self.assertEqual(sig, bytes([0, 4, 5, 6, 7]) * 12)
        self.assertEqual(attrs[0], [30, 0, 16])
        self.assertEqual(attrs[11], [30, 0, 29])
        self.assertEqual(layouts[29], [20, 1, 1])
        self.assertEqual(layouts[25], [0, 1, 1])
        for inputs in ([fetch]*13, [(0, 0, 0, 0)]):
            with self.assertRaises(sp.Unsupported):
                sp.vertex_state(inputs)

    def test_select_unique_compatible_payload_not_first_hit(self):
        module = sp.Module(42, "vertex", 16, 0, 0, ())
        r = sp.Resolver.__new__(sp.Resolver)
        r.layouts = {}
        r.routes = {42: [0, 1, 2]}
        r.objects = [(0, 0, 0, 0, 0, 16, 1, bytes([n])*32) for n in (1, 2, 2)]
        r.vertex = {0: b"a", 1: b"b", 2: b"b"}
        self.assertEqual(r.function(module, b"b"), [3, "02"*32])
        with self.assertRaisesRegex(sp.Unsupported, "unmatched"):
            r.function(module, b"c")
        r.vertex[0] = b"b"
        with self.assertRaisesRegex(sp.Unsupported, "ambiguous"):
            r.function(module, b"b")

    def test_exact_flat_bindings_and_color_target_select_the_fragment(self):
        a, b = (sp.Module(42, "fragment", 16, 0, 0, (), bytes([x])*64) for x in [1, 2])
        r = sp.Resolver.__new__(sp.Resolver)
        r.layouts = {}
        r.fragments = {(a, (81, 0)): "a"*64, (a, (80, 0)): "b"*64, (b, (80, 0)): "c"*64,
                       (a, (80, 80)): "d"*64}
        self.assertEqual(r.function(a, color_format=(81, 0)), [3, "a"*64])
        self.assertEqual(r.function(a, color_format=(80, 0)), [3, "b"*64])
        self.assertEqual(r.function(b, color_format=(80, 0)), [3, "c"*64])
        self.assertEqual(r.function(a, color_format=(80, 80)), [3, "d"*64])
        with self.assertRaisesRegex(sp.Unsupported, "fragment-specialization"):
            r.function(b, color_format=(81, 0))

    def test_fixed_fragment_retry_keeps_the_primary_and_does_not_count_twice(self):
        vs = sp.Module(1, "vertex", 16, 0, 0, ())
        ps = sp.Module(2, "fragment", 16, 1, 0, (), bytes(64))
        r = sp.Resolver.__new__(sp.Resolver)
        r.static = lambda m, sig: [0, m.stage]
        r.routes = {2: [0]}
        r.banks = ({"vertex": "vertex", "fragment": "fragment"}, {}, {"a"*64: "fragment"})
        pipes = [(key(), vs, ps)] * 2
        requests, missing = sp.shader_requests(pipes, r)
        self.assertEqual((requests, missing), ({(ps, (81, 0)): None}, {}))
        r.fragments = {}
        self.assertEqual(len(sp.candidates(r, pipes)[0]), 1)
        r.fragments = {(ps, (81, 0)): "a"*64}
        rows, counts, skipped = sp.candidates(r, pipes)
        self.assertEqual(list(counts.values()), [2, 0])
        self.assertEqual([(d[1], d[2][9]) for _, (_, d) in rows.values()],
                         [([0, "fragment"], 1), ([3, "a"*64], 3)])
        with patch.object(sp.shader_image, "repository_seed", return_value=pso_seed.encode([], sp.TARGET)):
            _, report = sp.finish(rows, counts, skipped, ["ok", "ok"], r.banks)
        self.assertEqual(report["additional_variants"], 1)
        self.assertEqual(report["matched_source_rows"], 2)
        self.assertEqual(report["duplicates"], 1)

    def test_viewport_variant_requires_unadjusted_vertex_and_unique_signature(self):
        vs = sp.Module(1, "vertex", 16, 0, 0, ())
        ps = sp.Module(2, "fragment", 16, 1, 0, (), bytes(64))
        r = sp.Resolver.__new__(sp.Resolver)
        r.static = lambda m, sig: [0, m.stage]
        r.fragments = {}
        r.routes = {1: [0, 1]}
        r.objects = [(0, 0, 0, 0, 0, 16, 1, bytes([n])*32) for n in (1, 2)]
        r.vertex = {0: b"", 1: b"different"}
        kind, rows = r.descriptors(key(), vs, ps)
        self.assertEqual(kind, "R")
        self.assertEqual([(d[0], d[2][9]) for d in rows], [([0, "vertex"], 1), ([3, "01"*32], 3)])
        self.assertEqual(rows[0][3:], rows[1][3:])
        r.static = lambda m, sig: [1, "clip_vertex"] if m == vs else [0, "fragment"]
        self.assertEqual(len(r.descriptors(key(), vs, ps)[1]), 1)
        r.static = lambda m, sig: [0, m.stage]
        r.vertex[1] = b""
        self.assertEqual(len(r.descriptors(key(), vs, ps)[1]), 1)

    def test_local_code_identity_and_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code = bytes(range(16))
            (root/"file").write_bytes(b"pad"+code)
            m = sp.Module(42, "fragment", len(code), 0, 0, (), bytes(64))
            program = dict(stage="fragment", length=len(code), code_sha256=hashlib.sha256(code).hexdigest(),
                           abi_sha256="c"*64, sites=[dict(file="file", offset=3)])
            programs = {f"{m.program:016x}": program}
            self.assertEqual(fragments.read_codes(root, programs, [m, m]), {42: code})
            program["sites"][0]["offset"] = 2
            with self.assertRaisesRegex(ValueError, "bytes differ"):
                fragments.read_codes(root, programs, [m])
            program["sites"][0]["file"] = str(Path(__file__).resolve())
            with self.assertRaisesRegex(ValueError, "program source"):
                fragments.read_codes(root, programs, [m])

    def test_source_weighted_rejections_and_descriptor_dedup(self):
        banks = ({"c": "compute", "d": "compute"}, {}, {})
        a, b = (["C", [0, name]] for name in ("c", "d"))
        rows = {pso_seed.canonical("C", d): ("C", ["label", d, "C"]) for d in (a, b)}
        counts = Counter(dict(zip(rows, (3, 2))))
        base = pso_seed.encode([pso_seed.canonical("C", ["capture", a, "C"])], sp.TARGET)
        with patch.object(sp.shader_image, "repository_seed", return_value=base):
            data, result = sp.finish(rows, counts, Counter({"skipped": 1}), ["ok", "rejected"], banks,
                                     [list(rows.values())])
        self.assertEqual(result["source_rows"], 6)
        self.assertEqual(result["duplicates"], 2)
        self.assertEqual(result["already_captured"], 1)
        self.assertEqual(result["compile_rejected_source_rows"], 2)
        self.assertEqual(result["new"], 0)
        self.assertEqual((result["observed_exact"], result["observed_unique"]), (1, 2))
        self.assertEqual(len(pso_seed.parse(data, pso_seed.SEED_MAGIC, sp.TARGET, banks)), 1)

    def test_publication_preserves_predictions_separately_from_recorded_prefix(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = SimpleNamespace(out=root/"out", touchnx=None)
            (root/"shaders.img").write_bytes(b"test")
            sid = "4"*64
            rows = [pso_seed.canonical("C", [n, ["C", [0, n]], "C"]) for n in ("recorded", "predicted")]
            base = pso_seed.encode(rows[:1], sp.TARGET)
            data = pso_seed.encode(rows[1:], sid)
            merged = pso_seed.encode(rows, sid)
            report = dict(shader_id=sid, fingerprint="cecd1c" + "0"*58,
                          bundled_sha256=hashlib.sha256(merged).hexdigest(),
                          prediction_sha256=hashlib.sha256(data).hexdigest(),
                          image_sha256=hashlib.sha256(b"test").hexdigest())
            with patch.object(sp.shader_image, "repository_seed", return_value=base), \
                    patch.object(sp.shader_image, "bundled_seed", return_value=merged):
                with self.assertRaisesRegex(ValueError, "seed changed"):
                    sp.publish(args, root, merged, report)
                with self.assertRaisesRegex(ValueError, "fingerprint"):
                    sp.publish(args, root, data, dict(report, fingerprint="cecd1c"))
                self.assertFalse(args.out.exists())
                sp.publish(args, root, data, report)
            self.assertEqual([p.name for p in args.out.glob("*.img")], ["shaders-cecd1c.img"])
            self.assertEqual((args.out/"shaders-cecd1c.img").read_bytes(), b"test")
            self.assertEqual((args.out/"spartan.tsv").read_bytes(), data)
            self.assertEqual((args.out/(sid+".tsv")).read_bytes(), merged)


if __name__ == "__main__":
    unittest.main()
