# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic scalar loads for the offline MSL optimizer and native Metal tests."""
import re


def scalar_row(width):
    block = ""
    for n in range(width):
        if n:
            block += f"    uint _1{n} = _0 + {n}u;\n    uint _{n} = (_1{n} < _0) ? 4294967295u : _1{n};\n"
        block += f"""    float _9{n};
    if (_{n} < ((ssbo_1BufferSize - 0) / 4))
    {{
        _9{n} = ssbo_1.data[_{n}];
    }}
    else
    {{
        _9{n} = 0.0;
    }}
"""
    if width == 4:
        return block + "    float4 _15 = float4(float4(_90, _91, _92, _93));\n"
    return block + "    float4 _15 = float4(float3(_90, _91, _92), 0.0);\n"


def bone_kernel(*, motion=True, shadow=False):
    # Each thread returns one row. Vary the declared byte count independently
    # of the actual allocation, including tails, misalignment and uint wrap.
    source = """#include <metal_stdlib>
using namespace metal;
struct _7 { float data[64]; };
struct Attributes { int4 vs_in_attr4 [[attribute(4)]]; };
kernel void g3_test_math(const device _7& ssbo_1 [[buffer(0)]],
                         device uint4* output [[buffer(1)]],
                         uint i [[thread_position_in_grid]]) {
    uint ssbo_1BufferSize = (i >> 5u) & 255u;
    uint scenario = i >> 13u;
    uint buf0_dword_off = scenario >= 24u ? 32u : scenario & 7u;
    uint bone = scenario >= 24u ? 0xffffffffu : (scenario >= 16u ? 0x10000000u : scenario >> 3u);
"""
    if shadow:
        assert not motion
        source = source.replace("attr4 [[attribute(4)", "attr2 [[attribute(2)")
    for joint in range(8 if motion else 4):
        source += f"    uint _{500 + joint} = bone + {joint % 2}u;\n"
    rows = range(32) if motion else [4 * j + lane for lane in (2, 1, 0, 3) for j in range(4)]
    for row in rows:
        index = 500 + row // 4
        expr = f"_{index} * 16u"
        if row % 4:
            expr = f"({expr}) + {4 * (row % 4)}u"
        head = (f"    uint _18 = {expr};\n    uint _19 = _18 + buf0_dword_off;\n"
                "    uint _0 = (_19 < _18) ? 4294967295u : _19;\n")
        source += re.sub(r"\b_(\d{1,2})\b", lambda m: f"_{1000 * row + int(m[1])}",
                         head + scalar_row(4 if shadow else 3))
        source += f"    if ((i & {len(rows) - 1}u) == {row}u) output[i] = as_type<uint4>(_{1000 * row + 15});\n"
    return source + "}\n"


def light_kernel():
    # Match the runtime-sized SSBO declaration from SPIRV-Cross. Exercise a
    # second group of records starting 64 KiB into the bound Metal buffer.
    source = """#include <metal_stdlib>
using namespace metal;
struct _7 { uint data[1]; };
kernel void g3_test_math(const device _7& ssbo_1 [[buffer(0)]],
                         device uint4* output [[buffer(1)]],
                         uint i [[thread_position_in_grid]]) {
    uint scenario = i >> 11u;
    uint start = (scenario >= 112u && scenario < 120u) ? 65536u : 0u;
    uint ssbo_1BufferSize = start + ((i >> 3u) & 255u);
    uint buf0_dword_off = scenario >= 120u ? 0xfffffffeu : scenario >> 3u;
    uint _400 = start + (scenario & 7u) * 4u;
"""
    for row in range(8):
        first = "_400" if row % 3 == 0 else f"(_400 + {16 * (row % 3)}u)"
        source += f"    if ((i & 7u) == {row}u) {{\n"
        for k in range(4):
            expr = f"{first} >> 2u" if not k else f"_10 + {k}u"
            source += f"""            uint _1{k} = {expr};
            uint _2{k} = _1{k} + buf0_dword_off;
            uint _3{k} = (_2{k} < _1{k}) ? 4294967295u : _2{k};
            uint _4{k};
            if (_3{k} < ((ssbo_1BufferSize - 0) / 4))
            {{
                _4{k} = ssbo_1.data[_3{k}];
            }}
            else
            {{
                _4{k} = 0u;
            }}
"""
        source += "        output[i] = uint4(_40, _41, _42, _43);\n    }\n"
    return source + "}\n"


def light_range_kernel():
    """Five synthetic record walks using the vertex loops' distinct field orders."""
    source = """#include <metal_stdlib>
using namespace metal;
struct Records { uint data[96]; };
kernel void g3_test_math(constant Records& ssbo_4 [[buffer(0)]], device uint *output [[buffer(1)]],
                         uint i [[thread_position_in_grid]]) {
    struct { float4 gl_Position; } out;
    uint ssbo_4BufferSize = min(i & 511u, 384u);
    uint mode = i >> 15u;
    uint buf3_dword_off = mode < 5u ? 0u : (mode == 7u ? 0xfffffffeu : mode - 4u);
    uint _2;
    uint first = (i >> 9u) & 7u;
    uint stop = (i >> 12u) & 7u;
    if (mode == 3u) first = 0xffffffffu;
    if (mode == 4u) stop = 0xffffffffu;
"""
    for i, fields in enumerate(("0123456b", "0123b", "012389ab456", "012389ab", "012389ab")):
        source += f"""    uint _{10+i} = first;
    uint _{30+i} = stop;
    uint sum{i} = 0u;
    for (;;)
    {{
        if (int(_{30+i}) <= int(_{10+i}))
        {{
            break;
        }}
        else
        {{
            uint _1 = _{10+i} * 48u;
            _2 = _{10+i} + 1u;
"""
        for j, field in enumerate(fields):
            source += f"""            uint addr{j} = (_1 >> 2u) + {int(field, 16)}u;
            uint _{100+j} = 0u;
            if (addr{j} + buf3_dword_off >= addr{j} && addr{j} + buf3_dword_off < ssbo_4BufferSize / 4u)
                _{100+j} = ssbo_4.data[addr{j} + buf3_dword_off];
"""
        source += "            float weight = 33.0f;\n"
        for j in range(len(fields)):
            source += f"            sum{i} = (sum{i} * uint(weight)) ^ _{100+j};\n"
        source += f"""            _{10+i} = _2;
        }}
    }}
    output[5*i+{i}] = sum{i};
"""
    # End marker used by the offline vertex graph matcher.
    return source + "    out.gl_Position.x = 0.0;\n}\n"
