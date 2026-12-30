# SPDX-License-Identifier: GPL-2.0-or-later
"""Structural and accounting tests. Does not need game files."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'packaging/ios'))
sys.path.insert(0, str(ROOT / 'tools'))
from aot import aot_options
from bone_msl import bone_kernel, light_kernel, light_range_kernel, scalar_row
import particle_mode
import shader_tuning as tune
import wad_budget
from metal4_battle_ab import PAD, read_desktop, read_run


class Tuning(unittest.TestCase):
    def test_focus_composite(self):
        with patch.dict(os.environ, G3_OFFLINE_TUNE="alpha,focus,lighting,offsets,skinning"):
            self.assertIn("focus", tune.enabled())
        # Synthetic stand-in. Independent of guest code and Cross ID numbering.
        src = "    constant uint& ssbo_1BufferSize = sizes[1];\n"
        for i in range(4, 12):
            src += (f"    uint _{i} = {i}u + buf0_dword_off;\n"
                    f"    uint _{i+20} = 0;\n    uint _{i+40};\n")
        src += """    float4 _75 = fs_img1.sample(s, uv);
    float4 _80 = fs_img3.sample(s, uv);
    float _82 = test ? fma(x,y,z) : x;
    float _83 = test ? fma(x,y,z) : y;
    float _84 = test ? fma(x,y,z) : z;
    float4 _93 = fs_img4.sample(s, uv);
    return out;
"""
        name = "g3_1b4f84d1cc5f5f9e_0"
        with self.assertRaisesRegex(ValueError, "focus composite graph"):
            tune.tune(src.encode(), name, ["focus"])
        self.assertEqual(tune.tune(src.encode(), name, []), src.encode())
        self.assertEqual(tune.tune(src.encode(), "g3_0000000000000000_0", ["focus"]), src.encode())
        with patch.object(tune, "FOCUS_GRAPH", tune.arithmetic_graph(src)):
            for shader in [src, src.replace("_82", "_333")]:
                out = tune.tune(shader.encode(), name, ["focus"]).decode()
                self.assertIn("(_44 | _45 | _46 | _47) == 0u", out)
                for condition in ["(_48) >= 1.0", "(_49) >= 1.0", "(_51) <= 0.0"]:
                    self.assertIn(condition, out)
                self.assertIn("float4(_84, _83, " + ("_82" if shader == src else "_333") + ", 0.0)", out)
                self.assertEqual(out.count("fs_img3.sample"), 1)
                self.assertLess(out.index("fs_img3.sample"), out.index("return out"))
                self.assertLess(out.index("return out"), out.index("fs_img1.sample"))
                self.assertEqual(out.count("return out;"), 2)
            with self.assertRaises(ValueError):
                tune.sharp_composite(src.replace("fs_img3", "fs_img2"))

    def test_volume_composite_preserves_accumulation(self):
        name = "g3_475a4146e3a74097_1"
        with patch.dict(os.environ, G3_OFFLINE_TUNE="volume"):
            self.assertEqual(tune.enabled(), ["volume"])
        # Synthetic Cross-style loop, with the accumulator on either side.
        src = "    constant uint& ssbo_1BufferSize = sizes[1];\n"
        src += "    uint _2 = inputs.z;\n"
        src += "".join(f"    uint _{i} = 0u;\n" for i in range(10, 16))
        src += """    bool _3;
    for (;;)
    {
            uint2 _4 = uint2(inputs.xy);
            _5 = _6 + 1u;
            float _7 = texture.read(_4).x;
"""
        for i in range(10, 16):
            acc = f"as_type<float>(_{i})"
            operands = f"{acc}, _7" if i < 13 else f"_7, {acc}"
            src += f"            _{i+10} = as_type<uint>(fma(1.0, {operands}));\n"
        src += "            if (true) { continue; }\n    }\n    float _40 = float(_2);\n"
        self.assertEqual(tune.tune(src.encode(), name, []), src.encode())
        self.assertEqual(tune.tune(src.encode(), "g3_0000000000000000_0", ["volume"]), src.encode())
        with self.assertRaisesRegex(ValueError, "volume composite graph"):
            tune.tune(src.encode(), name, ["volume"])
        with patch.object(tune, "VOLUME_GRAPH", tune.arithmetic_graph(src)):
            for shader in (src, src.replace("_10", "_101")):
                out = tune.tune(shader.encode(), name, ["volume"]).decode()
                self.assertLess(out.index("if (_2)"), out.index("texture.read"))
                self.assertLess(out.index("texture.read"), out.index("for (uint g3Step"))
                self.assertIn("g3Step<_2", out)
                self.assertEqual(out.count("fma("), 6)
                self.assertIn("_11 = as_type<uint>(fma(1.0, as_type<float>(_11), _7))", out)
                self.assertIn("_15 = as_type<uint>(fma(1.0, _7, as_type<float>(_15)))", out)
                self.assertTrue(out.endswith("    float _40 = float(_2);\n"))
            with self.assertRaisesRegex(ValueError, "volume composite graph"):
                tune.volume_composite(src.replace("texture.read(_4)", "texture.read(_4 + _6)"))

    def test_rigid_depth_keeps_dynamic_selection(self):
        src = """    constant uint& ssbo_1BufferSize = sizes[1];
    uint _1 = _0 * 16u;
    float4 _2 = bones[_1];
    uint _3 = 28u + buf1_dword_off;
    uint _4 = 32u + buf1_dword_off;
    uint _5 = _4;
    uint _6;
    if (_5 < count)
    {
        _6 = constants[_5];
    }
    else
    {
        _6 = 0u;
    }
    bool _7 = _6 != 0u;
"""
        src += "".join(f"    float _{n} = _7 ? fma(_2.x, w, 0.0) : as_type<float>(_3);\n"
                       for n in range(8, 20))
        with patch.dict(os.environ, G3_OFFLINE_TUNE="rigid_depth,skinning,offsets"):
            self.assertIn("rigid_depth", tune.enabled())
            for option in ("rigid_depth", "rigid_depth,skinning", "rigid_depth,offsets"):
                os.environ["G3_OFFLINE_TUNE"] = option
                with self.assertRaises(ValueError):
                    tune.enabled()
        with patch.object(tune, "DEPTH_GRAPHS", {tune.arithmetic_graph(src)}):
            for code in (src, src.replace("_7", "_777")):
                out = tune.rigid_depth(code)
                self.assertLess(out.index("_6 = 0u"), out.index("    if (_7"))
                self.assertLess(out.index("    if (_7"), out.index("bones[_1]"))
                self.assertLess(out.index("g3Mix11 = fma"), out.index("28u + buf1"))
                self.assertEqual(out.count("fma("), 12)
                self.assertEqual(out.count(" : as_type<float>(_3)"), 12)
            other = src.replace("32u", "33u")
            self.assertEqual(tune.rigid_depth(other), other)
        incomplete = src.rsplit("    float _19", 1)[0]
        with patch.object(tune, "DEPTH_GRAPHS", {tune.arithmetic_graph(incomplete)}):
            with self.assertRaisesRegex(ValueError, "twelve"):
                tune.rigid_depth(incomplete)

    def test_packed_light_bounds_and_row_order(self):
        with patch.dict(os.environ, G3_OFFLINE_TUNE="packed_lights,lighting,offsets"):
            self.assertIn("packed_lights", tune.enabled())
            for invalid in ("packed_lights,offsets", "packed_lights,lighting",
                            "packed_lights,lighting,offsets,falloff"):
                os.environ["G3_OFFLINE_TUNE"] = invalid
                with self.assertRaises(ValueError):
                    tune.enabled()

        # Output positions follow the order of the reads, not the offsets.
        loops = []
        for fields in ("0123456b", "0123b", "012389ab456", "012389ab", "012389ab"):
            loads = "".join(f"            uint _{10+i} = ssbo_4.data[{int(field, 16)}];\n"
                            for i, field in enumerate(fields))
            loops.append("    for (;;)\n    {\n            uint _1 = _2 * 48u;\n" +
                         loads + """            _3 = _2 + 1u;
            float _30 = fma(2.75, fast::clamp(x, 0.0, 1.0), 0.0);
            float _31 = fma(1.0, 1.0, precise::cos(_30 * abs(_30)));
            float _300 = fma(scale, _31, sum);
    }
""")
        source = "".join(loops) + "    out.gl_Position.x = 0.0;\n"
        name = "clip_g3_53949bccdadafb01_1"
        with patch.object(tune, "FALLOFF_GRAPHS", {tune.falloff_graph(source)}):
            result = tune.tune(source.encode(), name, ["packed_lights"]).decode()
            self.assertEqual(result.count("buf3_dword_off == 0u && _2 < ssbo_4BufferSize / 48u"), 5)
            self.assertEqual(result.count("_3 = _2 + 1u;"), 5)
            self.assertEqual(result.count("packed_uint4"), 8)
            self.assertEqual(result.count("packed_uint3"), 2)
            self.assertEqual(result.count("_17 = ssbo_4.data[base + 11u];"), 1)
            self.assertEqual(result.count("_14 = ssbo_4.data[base + 11u];"), 1)
            self.assertIn("_17 = row8.w;", result)
            self.assertIn("_18 = row4.x;", result)
            self.assertIn("_20 = row4.z;", result)
            self.assertIn("_20 = ssbo_4.data[6];", result)
            options = ["packed_lights", "saturated_lights"]
            self.assertNotIn("if (_30 == 2.75)", result)
            folded = tune.tune(source.encode(), name, options).decode()
            self.assertEqual(folded.count("if (_30 == 2.75) { _31 = fma(1.0, 1.0, precise::cos(2.75 * abs(2.75))); }"), 5)
            self.assertEqual(folded.count("else { _31 = fma(1.0, 1.0, precise::cos(_30 * abs(_30))); }"), 5)
            self.assertEqual(folded.count("float _300 = fma(scale, _31, sum);"), 5)
            self.assertEqual(folded.count("packed_uint4"), 8)
            renumbered = source.replace("_30", "_91")
            self.assertEqual(tune.tune(renumbered.encode(), name, options).decode(), folded.replace("_30", "_91"))
            with self.assertRaisesRegex(ValueError, "light loops"):
                tune.packed_lights(source.replace("data[6]", "data[7]", 1))
            with self.assertRaisesRegex(ValueError, "light loops"):
                tune.tune(source.replace("2.75", "2.5", 1).encode(), name, options)
            for excluded in ("clip_g3_a43ce4308634f5c0_0", name[5:]):
                self.assertEqual(tune.tune(source.encode(), excluded, options), source.encode())

    def test_bounded_lights_check_each_range_before_the_loop(self):
        with patch.dict(os.environ, G3_OFFLINE_TUNE="bounded_lights,lighting,offsets"):
            self.assertIn("bounded_lights", tune.enabled())
            for invalid in ("bounded_lights,lighting", "bounded_lights,offsets",
                            "bounded_lights,lighting,offsets,falloff", "bounded_lights,lighting,offsets,packed_lights",
                            "bounded_lights,lighting,offsets,saturated_lights"):
                os.environ["G3_OFFLINE_TUNE"] = invalid
                with self.assertRaises(ValueError):
                    tune.enabled()

        source = light_range_kernel()
        name = "clip_g3_53949bccdadafb01_1"
        with patch.object(tune, "FALLOFF_GRAPHS", {tune.falloff_graph(source)}):
            out = tune.tune(source.encode(), name, ["bounded_lights"]).decode()
            self.assertEqual(out.count("for (;;)"), 10)
            self.assertEqual(out.count("float weight = 33.0f;"), 10)
            self.assertEqual(out.count("packed_uint4"), 8)
            self.assertEqual(out.count("packed_uint3"), 2)
            for i in range(5):
                guard = f"buf3_dword_off == 0u && _{10+i} <= _{30+i} && _{30+i} <= ssbo_4BufferSize / 48u"
                part = out.split(guard)[1].split(f"    output[5*i+{i}]")[0]
                fast, slow = part.split("\n    else\n")
                self.assertIn("packed_uint4", fast)
                self.assertNotIn("packed_uint4", slow)
                self.assertIn("ssbo_4.data[addr0 + buf3_dword_off]", slow)
                self.assertEqual(part.count(f"_{10+i} + 1u;"), 2)
            with self.assertRaisesRegex(ValueError, "light loops"):
                tune.tune(source.replace("48u", "44u", 1).encode(), name, ["bounded_lights"])

    def test_saturated_lights_is_explicit_and_requires_packed_reads(self):
        with patch.dict(os.environ, G3_OFFLINE_TUNE="lighting,offsets,packed_lights,saturated_lights"):
            self.assertIn("saturated_lights", tune.enabled())
            for invalid in ("lighting,offsets", "lighting,offsets,falloff", "packed_lights"):
                os.environ["G3_OFFLINE_TUNE"] = invalid + ",saturated_lights"
                with self.assertRaises(ValueError):
                    tune.enabled()
            del os.environ["G3_OFFLINE_TUNE"]
            self.assertNotIn("saturated_lights", tune.enabled())

    def test_reuse_first_four_light_falloffs(self):
        loops = []
        for i in range(5):
            loops.append(f"""    for (;;)
    {{
        if (int(_{10+i}) <= int(_{20+i})) break;
        else
        {{
            float dx = x;
            float dy = y;
            float dz = z;
            float distance = length(float3(dx, dy, dz));
            float angle = scale * distance;
            float _{30+i} = fma(1.0, 1.0, precise::cos(angle));
            accum += _{30+i};
        }}
    }}
""")
        source = "".join(loops) + "    out.gl_Position.x = accum;\n"
        with patch.dict(os.environ, G3_OFFLINE_TUNE="falloff,lighting,offsets"):
            self.assertIn("falloff", tune.enabled())
            for invalid in ("falloff", "falloff,lighting", "falloff,offsets"):
                os.environ["G3_OFFLINE_TUNE"] = invalid
                with self.assertRaisesRegex(ValueError, "falloff"):
                    tune.enabled()
        with patch.object(tune, "FALLOFF_GRAPHS", {tune.falloff_graph(source)}):
            name = "clip_g3_53949bccdadafb01_1"
            for text in (source, source.replace("_30", "_300")):
                result = tune.tune(text.encode(), name, ["falloff"]).decode()
                self.assertIn("if (_20 < 4u) g3Falloff[_20] =", result)
                self.assertIn("if (_21 < 4u) g3Falloff[_21] = _31;", result)
                self.assertIn("_32 = g3Falloff[_22];", result)
                self.assertIn("_33 = g3Falloff[_23];", result)
                self.assertEqual(result.count("precise::cos"), 5)
                self.assertIn(loops[-1], result)
            with self.assertRaisesRegex(ValueError, "light loops"):
                tune.reuse_falloff(source.replace("cos(angle)", "cos(-angle)", 1))
            for excluded in ("clip_g3_a43ce4308634f5c0_0", name[5:]):
                self.assertEqual(tune.tune(source.encode(), excluded, ["falloff"]), source.encode())

    def test_particle_defaults(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(tune.enabled(), ["alpha", "lighting", "offsets", "skinning"])
        self.assertEqual(aot_options(True, {}), {"G3_AOT_HALF_PARTICLES": True,
                                                "G3_AOT_SURFACE_CACHE": "0",
                                                "G3_AOT_WAD_BUDGET": False})
        self.assertFalse(aot_options(False, {})["G3_AOT_HALF_PARTICLES"])
        self.assertFalse(aot_options(True, {"G3_AOT_HALF_PARTICLES": "0"})["G3_AOT_HALF_PARTICLES"])
        with self.assertRaises(ValueError):
            aot_options(True, {"G3_AOT_HALF_PARTICLES": "auto"})

    @unittest.skipUnless(shutil.which('cc'), 'C compiler required')
    def test_half_particle_launch_override(self):
        fixture = b"""typedef int BbCpu;
static unsigned stores;
static void rc_st(unsigned long at, int size, int value) {
    if (at == 0x476300 + 4 * stores && size == 4 && value == 1) ++stores;
}
void f_198ba0(BbCpu *c) {
    unsigned long r[1], B=0;
    r[0] = ((B + 0x476304ull));
L_198bdb: return;
}
int main(void) { f_198ba0(0); return stores; }
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / particle_mode.UNIT
            path.write_bytes(fixture)
            with patch.object(particle_mode, 'DIGEST', hashlib.sha256(fixture).hexdigest()):
                source = particle_mode.enable_half_resolution(path)
            binary = Path(tmp) / 'particle'
            subprocess.run(['cc', '-x', 'c', '-', '-o', binary], input=source, check=True)
            for setting, expected in [(None, 2), ('1', 2), ('0', 0), ('10', 0)]:
                env = os.environ.copy()
                env.pop('G3_HALF_PARTICLES', None)
                if setting is not None:
                    env['G3_HALF_PARTICLES'] = setting
                self.assertEqual(subprocess.run([binary], env=env).returncode, expected)

    def test_options(self):
        with patch.dict(os.environ, G3_OFFLINE_TUNE=""):
            self.assertEqual(tune.enabled(), [])
            self.assertEqual(tune.tune(b"unmodified", "g3_107d87f9d56574cf_0", []), b"unmodified")
            os.environ["G3_OFFLINE_TUNE"] = "filter,cse"
            self.assertEqual(tune.enabled(), ["cse", "filter"])
            os.environ["G3_OFFLINE_TUNE"] = "matrix"
            self.assertEqual(tune.enabled(), ["matrix"])
            for bad in ["bogus", "cse,cse", "alpha,", "matrix,skinning"]:
                os.environ["G3_OFFLINE_TUNE"] = bad
                with self.assertRaises(ValueError):
                    tune.enabled()
        for fn in [tune.early_alpha, tune.matrix, tune.schedule, tune.cse]:
            with self.assertRaises(ValueError):
                fn("unexpected\n")

    def test_matrix(self):
        block = scalar_row(3)
        out = tune.matrix(block * 32)
        self.assertEqual(out.count("packed_float3"), 32)
        self.assertIn("g3_len_15 - _0 >= 3u", out)
        self.assertIn("g3_len_15 - _0 > 1u", out)
        self.assertNotIn("packed_float4", out)
        with self.assertRaises(ValueError):
            tune.matrix((block * 32).replace("ssbo_1.data", "ssbo_2.data", 1))

    def test_skinning(self):
        source = bone_kernel()
        name = "clip_g3_d0b03eeba10c6e6b_23"
        options = ["alpha", "skinning"]
        out = tune.tune(source.encode(), name, options).decode()
        self.assertEqual(out.count(">= 15u"), 8)
        self.assertEqual(out.count("packed_float3"), 32)
        self.assertEqual(out.count("float4(0.0)"), 32)
        self.assertEqual(out.count("if (g3_count_"), 96)
        self.assertIn("> 14u) _3015.z = ssbo_1.data[_0 + 14u];", out)
        self.assertNotIn(" + 15u]", out)
        for variant in (name.removeprefix("clip_"), "clip_g3_d5294e7831e9cdf7_0"):
            self.assertEqual(tune.tune(source.encode(), variant, options), source.encode())
        other = source.replace("int4 vs_in_attr4", "uint4 vs_in_attr4")
        self.assertEqual(tune.skinning(other, "d0b03eeba10c6e6b"), other)
        for old, new in [("+ 4u", "+ 8u"), ("(_500 *", "(_501 *"),
                         ("const device", "device"), ("_19 < _18", "_19 < _0"),
                         ("uint _18", "_500 = index;\n    uint _18")]:
            with self.subTest(change=new), self.assertRaises(ValueError):
                tune.skinning(source.replace(old, new, 1), "d0b03eeba10c6e6b")

    def test_interleaved_bones(self):
        source = bone_kernel(motion=False)
        out = tune.tune(source.encode(), "clip_g3_aed40011eb5259f3_0", ["skinning"]).decode()
        self.assertEqual(out.count(">= 15u"), 4)
        self.assertIn("_2015.z = ssbo_1.data[_0 + 10u];", out)
        self.assertLess(out.index("float4 _15 ="), out.index("output[i]"))
        with self.assertRaises(ValueError):
            tune.skinning(source.replace("(_500 *", "(_501 *", 1), "aed40011eb5259f3")

    def test_shadow_rows(self):
        name = "clip_g3_a80c854a2e2637ea_7"
        source = bone_kernel(motion=False, shadow=True).encode()
        out = tune.tune(source, name, ["skinning"])
        self.assertEqual(out.count(b" >= 16u)\n    {"), 4)
        self.assertEqual(out.count(b"packed_float4"), 16)
        self.assertEqual(out.count(b".w = ssbo_1.data["), 16)
        self.assertIn(b"> 15u) _3015.w = ssbo_1.data[_0 + 15u];", out)
        other = source.replace(b"int4 vs_in_attr2", b"uint4 vs_in_attr2")
        self.assertEqual(tune.tune(other, name, ["skinning", "offsets"]), other)
        with self.assertRaises(ValueError):
            tune.tune(source.replace(b"_92, _93", b"_92, _92", 1), name, ["skinning"])

    def test_snapshot_offsets(self):
        name = "clip_g3_3ea8243d8634f5c0_7"
        source = b"""constant _31& constant_alias_2 [[buffer(3)]]
    uint buf1_off = extract_bits(push_data.buf_offsets0.x, 8u, 8u);
    uint buf2_off = extract_bits(push_data.buf_offsets0.x, 16u, 8u);
    uint buf2_dword_off = buf2_off >> 2u;
    uint buf3_dword_off = extract_bits(push_data.buf_offsets0.x, 24u, 8u) >> 2u;
    if (index < ssbo_4BufferSize / 4u) word = ssbo_4.data[index];
"""
        expected = source.replace(b'extract_bits(push_data.buf_offsets0.x, 8u, 8u)', b'0u')
        expected = expected.replace(b'extract_bits(push_data.buf_offsets0.x, 16u, 8u)', b'0u')
        expected = expected.replace(b'extract_bits(push_data.buf_offsets0.x, 24u, 8u)', b'0u')
        self.assertEqual(tune.tune(source, name, ["offsets"]), expected)
        self.assertEqual(tune.tune(source, name[5:], ["offsets"]), source)
        self.assertEqual(tune.tune(source, name, []), source)
        for change in [source + source, source.replace(b"buf_offsets0.x", b"buf_offsets0.y"),
                       source.replace(b"24u", b"16u"), source.replace(b"buf2_off", b"buf1_off"),
                       source.replace(b"buf1_off", b"buf0_off")]:
            with self.assertRaises(ValueError):
                tune.tune(change, name, ["offsets"])

    def test_motion_and_depth_offsets(self):
        source = b"""constant _20& constant_alias_1 [[buffer(3)]]
    uint buf0_off = extract_bits(push_data.buf_offsets0.x, 0u, 8u);
    uint buf1_dword_off = extract_bits(push_data.buf_offsets0.x, 8u, 8u) >> 2u;
    uint buf2_off = extract_bits(push_data.buf_offsets0.x, 16u, 8u);
"""
        expected = source.replace(b'extract_bits(push_data.buf_offsets0.x, 8u, 8u)', b'0u')
        first = expected.replace(b'extract_bits(push_data.buf_offsets0.x, 0u, 8u)', b'0u')
        last = expected.replace(b'extract_bits(push_data.buf_offsets0.x, 16u, 8u)', b'0u')
        both = first.replace(b'extract_bits(push_data.buf_offsets0.x, 16u, 8u)', b'0u')
        depth = "clip_g3_aed40011eb5259f3_0"
        motion = "clip_g3_d0b03eeba10c6e6b_1"
        self.assertEqual(tune.tune(source, depth, ["offsets"]), first)
        self.assertEqual(tune.tune(source, "clip_g3_e05348402abf2a24_0", ["offsets"]), last)
        self.assertEqual(tune.tune(source, motion, ["offsets"]), source)
        decl = b"    int4 vs_in_attr4 [[attribute(4)]];\n"
        self.assertEqual(tune.tune(decl + source, motion, ["offsets"]), decl + both)
        for slot in (b"buf0_off", b"buf2_off"):
            with self.assertRaises(ValueError):
                tune.tune(decl + source.replace(slot, b"index"), motion, ["offsets"])
        shadow = "clip_g3_a80c854a2e2637ea_1"
        decl = b"    int4 vs_in_attr2 [[attribute(2)]];\n"
        self.assertEqual(tune.tune(decl + source, shadow, ["offsets"]), decl + first)

    def test_light_vectors(self):
        code = light_kernel().encode()
        name = "clip_g3_3ea8243d8634f5c0_0"
        out = tune.tune(code, name, ["lighting"])
        self.assertIn(b"constant _7& ssbo_1 [[buffer(0)]]", out)
        self.assertEqual(out.count(b"reinterpret_cast<constant packed_uint4*>"), 8)
        self.assertEqual(out.count(b">= 4u"), 8)
        self.assertIn(b"> 2u) g3_vec_30.z = ssbo_1.data[_30 + 2u];", out)
        self.assertEqual(tune.tune(code, name.removeprefix("clip_"), ["lighting"]), code)
        for old, new in [(b"uint data", b"float data"), (b"const device", b"device"),
                         (b"+ 3u", b"+ 4u"), (b"_22 < _12", b"_22 < _11"),
                         (b"ssbo_1.data", b"ssbo_2.data"), (b">> 2u", b">> 0u")]:
            with self.subTest(change=new), self.assertRaises(ValueError):
                tune.tune(code.replace(old, new, 1), name, ["lighting"])

    def test_light_buffer_binding(self):
        source = light_kernel().replace("ssbo_1", "ssbo_4")
        for index in [3, 4]:
            code = source.replace("buffer(0)", f"buffer({index})")
            with self.subTest(index=index):
                out = tune.lighting(code)
                self.assertIn(f"constant _7& ssbo_4 [[buffer({index})]]", out)
                self.assertIn("device uint4* output [[buffer(1)]]", out)
        with self.assertRaisesRegex(ValueError, "Ambiguous light buffer"):
            tune.lighting(source + source)
        first, rest = source.split("    if ((i & 7u) == 1u)", 1)
        with self.assertRaisesRegex(ValueError, "single light buffer"):
            tune.lighting(first.replace("ssbo_4", "ssbo_2") + "    if ((i & 7u) == 1u)" + rest)

    def test_immutable_index(self):
        src = "    uint _1 = x;\n    uint _2 = _1 * 16u;\n    uint _3 = _1 * 16u;\n"
        self.assertIn("_3 = _2;", tune.cse(src))
        with self.assertRaises(ValueError):
            tune.cse(src + "    _1 = y;\n")
        with self.assertRaises(ValueError):
            tune.cse(src + "    _2 = y;\n")

    def test_ordered_sum(self):
        src = "".join(f"    float _{i} = t.sample(s, uv).x;\n" for i in range(33))
        expr = "_0"
        for i in range(1, 32):
            expr = f"fma(1.0, {expr}, _{i})"
        for component in "xyz":
            src += f"    out.frag_color0.{component} = fma(0.03125, {expr}, _32);\n"
        out = tune.schedule(src)
        self.assertEqual(out.count(".sample("), 33)
        self.assertEqual(out.count("fma("), src.count("fma("))
        self.assertLess(out.index("g3sum1 = fma(1.0, _0, _1)"), out.index("float _2 ="))
        self.assertIn("g3sum31 = fma(1.0, g3sum30, _31);", out)

    def test_early_alpha(self):
        source = """    float4 _1 = fs_img0.sample(s, uv);
    float _2 = precise::log2(_1.x);
    float _3 = fma(1.0, fma(in.fs_in_attr0.w, _1.w, 0.0), in.fs_in_attr1.w);
    bool _4 = 0.0 > fma(1.0, -0.00999999977648258209228515625, _3);
    if (!_4)
    {
        float4 _5 = fs_img1.sample(s, uv);
    }
    if (_4)
    {
        discard_fragment();
    }
"""
        value = tune.early_alpha(source)
        self.assertLess(value.index("discard_fragment"), value.index("log2"))
        self.assertEqual(value.count("discard_fragment"), 1)
        self.assertEqual(value.count(".sample("), 2)
        with self.assertRaises(ValueError):
            tune.early_alpha(source.replace("_1.w", "_2.w"))

    def test_aot_qualification(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / particle_mode.UNIT
            f.write_text('void f_198ba0(BbCpu *c) {\nr[0] = ((B + 0x476304ull));\nL_198bdb: return;\n}')
            with self.assertRaises(ValueError):
                particle_mode.enable_half_resolution(f)
            with patch.object(particle_mode, "DIGEST", hashlib.sha256(f.read_bytes()).hexdigest()):
                source = particle_mode.enable_half_resolution(f)
                self.assertIn(b'getenv("G3_HALF_PARTICLES")', source)
                self.assertNotIn(b'rc_st', f.read_bytes())
            g = Path(tmp) / next(iter(wad_budget.UNITS))
            g.write_text('L_45: { extern RcFn d_1f3a80; call(); }\n')
            with self.assertRaises(ValueError):
                wad_budget.expand(g)
            with patch.dict(wad_budget.UNITS, {g.name: ({hashlib.sha256(g.read_bytes()).hexdigest()}, 1)}):
                value = wad_budget.expand(g)
                self.assertEqual(value.count(b"call();"), 1)
                self.assertIn(b"12000000", value)
                self.assertIn(b"!= 3", value)

    @unittest.skipUnless(shutil.which("c++"), "C++ compiler required")
    def test_copy_ranges(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "copy"
            subprocess.run(["c++", "-std=c++20", "-I", ROOT/"gpu/shadps4", "-x", "c++",
                            ROOT/"tests/copy_ranges.cpp", "-o", binary], check=True)
            subprocess.run([binary], check=True)

    def test_desktop_window(self):
        text = """GAIA_HIDDEN_WINDOW hidden=1 input_focus=0 audio_init=0
GPU: guest multisampling on
Test choice: confirm, dialog 'Load game', selected 0
GAIA_VULKAN_CHECKPOINT pinned_inode=1 bytes=278528 fixture_sha=1 complete=1 epoch=1
GAIA_VULKAN_RECEIVER exact_guest_vs_ps=1
BATCHES fc=260 count=15 width=1280 height=720
VKBENCH n=3011 fc=260 time=1000 exact=1
BATCHES fc=520 count=150 width=1280 height=720
VKBENCH n=3271 fc=520 time=5200001000 exact=1
"""
        result = read_desktop(text)
        self.assertEqual((result["fps"], result["batches"]), (50, 135))
        for old, new in [("count=150", "count=15"), ("n=3271", "n=3272"),
                         ("epoch=1", "epoch=0"), ("exact=1", "exact=0")]:
            with self.assertRaises(ValueError):
                read_desktop(text.replace(old, new, 1))

    def test_window(self):
        data = """AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1
AIR_GAIA_PREVIEW id=8 frame=1
G3 guest 2x surfaces use 2 host samples
LOAD0 time=10
STATS fc=1 draws=3 fx=2 v1=0 v2=0 time=20
STATS fc=260 draws=6 fx=3 v1=1 v2=1 time=30
STATS fc=520 draws=8 fx=4 v1=1 v2=2 time=40
MEASURE fc=260 frames=3000 drawn=2999 time=1000
MEASURE fc=520 frames=3260 drawn=3259 time=5200001000
End of bounded run
"""
        for frame, (mask, x, y, duration) in zip([1750, 2250, 2400, 2500, 2550, 2600, 2650, 2680], PAD):
            data += f"Pad at frame {frame}: buttons={mask:x} left={x},{y} hold={duration}\n"
        data += ''.join(f"Mac exact output {i}: 20000000 ns, drawn=1, changed=0, generated=0\n"
                        for i in range(3001, 3261))
        result = read_run(data)
        self.assertEqual((result["fps"], result["p95_output_ms"], result["new"]), (50, 20, 260))
        for old, new in [("generated=0", "generated=1"), ("3001:", "3002:"), ("drawn=3259", "drawn=3200"),
                         ("buttons=40 ", "buttons=0 "),
                         ("End of bounded run", ""), ("fc=520", "fc=519")]:
            with self.assertRaises(ValueError):
                read_run(data.replace(old, new, 1))
