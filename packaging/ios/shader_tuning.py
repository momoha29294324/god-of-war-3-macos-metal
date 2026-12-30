# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional, structural SPIRV-Cross passes. No digest-specific IR IDs."""
from collections import defaultdict
import hashlib
import os
import re
import textwrap

MATRICES = {"d0b03eeba10c6e6b", "d5294e7831e9cdf7"}
PARTICLES = {"6641f8bcef756550", "c0fc9fb7dde36e11", "6bb8b90042c89056"}
FILTER = "107d87f9d56574cf"
# Limit the grouped reads to programs profiled in the opening battle.
# Variant numbers depend on the binding cache and are not stable.
MOTION_BONES = {"d0b03eeba10c6e6b"}
SHADOW_BONES = {"a80c854a2e2637ea"}
DEPTH_BONES = {
    "71f89d932abf2a24", "aed40011eb5259f3", "c689a7682abf2a24", "e05348402abf2a24",
}
LIT_BONES = {
    "04b45ffacfd0eb29", "14a95685d56cfc0c", "15b80f379ff9ec20", "1d6c4ac0e2d6eeda",
    "2155ed7a10b611ad", "21c0cc0ae12dbbde", "22c4583e1669e875", "29f62844a3a4414c",
    "346ea6b19ff9ec20", "3856738610b611ad", "3e8ae3f5a3a4414c", "3ea8243d8634f5c0",
    "40e116e7ed6d92cd", "53949bccdadafb01", "74ea02f0e2d6eeda", "7535b27210b611ad",
    "763c21dbd56cfc0c", "7b516c9ec5636fac", "7ee066d9c5636fac", "82c7aaf810b611ad",
    "8e1861c036b7546b", "913f4fdfe2d6eeda", "9220797410b611ad", "96deebe38da3d3cb",
    "97f3ebac071df2bd", "a08747899ff9ec20", "a3016e35e2d6eeda", "a43ce4308634f5c0",
    "a6446ca2d56cfc0c", "ae6d8bae8634f5c0", "b189b53bd56cfc0c", "b244a394dadafb01",
    "bc844fa1d56cfc0c", "c0b338c83356f8ae", "ccd66b14a73bc7d7", "d06158ff9ff9ec20",
    "d4b4653946a92be8", "d5812ae810b611ad", "d8d54865a3a4414c", "ee67e28b10b611ad",
    "f27debe4d56cfc0c", "f6a7b68d36b7546b", "fa174c1b36b7546b",
}
BONE_PROGRAMS = MOTION_BONES | DEPTH_BONES | LIT_BONES | SHADOW_BONES
LIGHT_PROGRAMS = LIT_BONES - {"a43ce4308634f5c0"}
RAY_PROGRAMS = {"f69be37a6077859a", "6bd6064f26080ea8"}
PASSES = {"focus": {"1b4f84d1cc5f5f9e"}, "volume": {"475a4146e3a74097"},
          "rays": RAY_PROGRAMS, "ray_zero": RAY_PROGRAMS,
          "skinning": BONE_PROGRAMS, "offsets": BONE_PROGRAMS, "lighting": LIT_BONES,
          "rigid_depth": DEPTH_BONES,
          "falloff": LIGHT_PROGRAMS, "packed_lights": LIGHT_PROGRAMS,
          "saturated_lights": LIGHT_PROGRAMS, "bounded_lights": LIGHT_PROGRAMS,
          "matrix": MATRICES, "cse": MATRICES, "filter": {FILTER}, "alpha": PARTICLES}


def enabled():
    # A supplied list replaces the default. An empty list disables all passes.
    # The focus pass improved isolated GPU time but not first-battle frame time.
    value = os.environ.get("G3_OFFLINE_TUNE", "alpha,lighting,offsets,skinning")
    result = set(value.split(",")) if value else set()
    if result - PASSES.keys() or (value and len(result) != len(value.split(','))):
        raise ValueError("Unknown or repeated G3_OFFLINE_TUNE pass")
    if {"rays", "ray_zero"} <= result:
        raise ValueError("Choose only one ray mask pass")
    if {"skinning", "matrix"} <= result:
        raise ValueError("Choose only one matrix load pass")
    if "rigid_depth" in result and not {"skinning", "offsets"} <= result:
        raise ValueError("rigid_depth requires skinning and offsets")
    lights = result & {"falloff", "packed_lights", "bounded_lights"}
    if len(lights) > 1:
        raise ValueError("Choose only one light loop pass")
    if lights and not {"lighting", "offsets"} <= result:
        raise ValueError(f"{next(iter(lights))} requires lighting and offsets")
    if "saturated_lights" in result and "packed_lights" not in result:
        raise ValueError("saturated_lights requires packed_lights")
    return sorted(result)


def lane(n):
    # A clamped addition gives UINT_MAX on wrap. Each separate scalar
    # also returns zero outside the reflected byte count.
    advance = "" if not n else rf"""    uint (?P<a{n}>_\d+) = (?P=i0) \+ {n}u;
    uint (?P<i{n}>_\d+) = \((?P=a{n}) < (?P=i0)\) \? 4294967295u : (?P=a{n});
"""
    idx = rf"(?P=i{n})" if n else r"(?P<i0>_\d+)"
    buf = r"(?P=buf)" if n else r"(?P<buf>ssbo_\d+)"
    return advance + rf"""    float (?P<t{n}>_\d+);
    if \({idx} < \(\({buf}BufferSize - 0\) / 4\)\)
    \{{
        (?P=t{n}) = (?P=buf)\.data\[(?P=i{n})\];
    \}}
    else
    \{{
        (?P=t{n}) = 0\.0;
    \}}
"""


TRIPLE = re.compile("".join(lane(i) for i in range(3)) +
                    r"    float4 (?P<dst>_\d+) = float4\(float3\((?P=t0), (?P=t1), (?P=t2)\), 0\.0\);")


def matrix(source):
    def load(m):
        b, i, d = m["buf"], m["i0"], m["dst"]
        # packed_float3 has size 12, alignment 4. A short final record
        # keeps the original scalar semantics; never touch a fourth lane.
        size = f"g3_len{d}"
        return f"""    uint {size} = {b}BufferSize / 4u;
    float4 {d} = float4(0.0);
    if ({i} < {size})
    {{
        if ({size} - {i} >= 3u)
            {d}.xyz = float3(*reinterpret_cast<const device packed_float3*>(&{b}.data[{i}]));
        else
        {{
            {d}.x = {b}.data[{i}];
            if ({size} - {i} > 1u) {d}.y = {b}.data[{i} + 1u];
        }}
    }}"""
    output, count = TRIPLE.subn(load, source)
    if count != 32:
        raise ValueError(f"Unexpected guarded matrix group count: {count}")
    return output


# Most programs synthesize w=0. The shadow projection uses all four words.
ROW_ADDRESS = (
    r'(?P<head>    uint (?P<row>_\d+) = (?:'
    r'(?P<first>_\d+) \* 16u|\((?P<later>_\d+) \* 16u\) \+ (?P<step>4|8|12)u);\n'
    r'    uint (?P<sum>_\d+) = (?P=row) \+ (?P<offset>buf\d+_dword_off);\n'
    r'    uint (?P<base>_\d+) = \((?P=sum) < (?P=row)\) \? 4294967295u : (?P=sum);\n)')
MATRIX_ROW = re.compile(ROW_ADDRESS + TRIPLE.pattern)
SHADOW_ROW = re.compile(
    ROW_ADDRESS + "".join(lane(i) for i in range(4)) +
    r"    float4 (?P<dst>_\d+) = float4\(float4\((?P=t0), (?P=t1), (?P=t2), (?P=t3)\)\);")


def require_scalar_buffer(source, buf, scalar):
    decl = re.search(rf'\bconst device (_\d+)& {buf} \[\[buffer\(\d+\)\]\]', source)
    if not decl or not re.search(
            rf'\bstruct {decl[1]}\s*\{{\s*{scalar} data\[\d+\];\s*\}};', source):
        raise ValueError(f"Expected a read-only {scalar} array for {buf}")
    return decl


def profiled_bone_variant(source, program):
    if program in MOTION_BONES:
        return re.search(r'\bint4 vs_in_attr4 \[\[attribute\(4\)\]\];', source) is not None
    if program in SHADOW_BONES:
        return re.search(r'\bint4 vs_in_attr2 \[\[attribute\(2\)\]\];', source) is not None
    return program in DEPTH_BONES or program in LIT_BONES


def snapshot_offsets(source, program):
    # Geometry.inc binds snapshots at the first descriptor byte. This also
    # holds for bone tables. Joint indices, descriptor lengths and load
    # guards remain dynamic even when Metal drops the unused push_data.
    if not profiled_bone_variant(source, program):
        return source
    # Use the guest offset slots, independent of whether SPIRV-Cross emits
    # a separate constant alias or a shared spvBufferAliasSet argument.
    if program in LIT_BONES:
        slots = (1, 2, 3)
    elif program in MOTION_BONES:
        slots = (0, 1, 2)
    elif program in SHADOW_BONES or program == "aed40011eb5259f3":
        slots = (0, 1)
    else:
        slots = (1, 2)
    for slot in slots:
        read = f'extract_bits(push_data.buf_offsets0.x, {slot * 8}u, 8u)'
        assignment = rf'^    uint buf{slot}_(?:dword_)?off = {re.escape(read)}(?: >> 2u)?;$'
        if source.count(read) != 1 or not re.search(assignment, source, re.M):
            raise ValueError(f"Unexpected snapshot offset for buffer {slot}")
        source = source.replace(read, '0u')
    return source


def skinning(source, program):
    if not profiled_bone_variant(source, program):
        return source
    shadow = program in SHADOW_BONES
    pattern = SHADOW_ROW if shadow else MATRIX_ROW
    lanes = 'xyzw' if shadow else 'xyz'
    width = len(lanes)
    suffix = '' if shadow else '.xyz'
    rows = list(pattern.finditer(source))
    if len(rows) != (32 if program in MOTION_BONES else 16):
        raise ValueError(f"Unexpected bone matrix row count: {len(rows)}")
    # Rows may be interspersed with arithmetic and other resource reads.
    # Only hoist loads from read-only bindings with immutable inputs.
    for buf in {m['buf'] for m in rows}:
        require_scalar_buffer(source, buf, 'float')
    indices = {m['first'] for m in rows if m['first']} | {m['offset'] for m in rows}
    for var in indices:
        if len(re.findall(rf'\b{var}\s*=(?!=)', source)) != 1:
            raise ValueError("Non-SSA bone matrix index")
    # Lit and depth programs interleave rows of different bones. Use the
    # row-zero address but insert all loads at the earliest use of each bone.
    edits = []
    groups = defaultdict(list)
    for m in rows:
        groups[m['buf'], m['offset'], m['first'] or m['later']].append(m)
    for ordered in groups.values():
        group = sorted(ordered, key=lambda m: int(m['step'] or 0))
        first = group[0]
        buf, base = first['buf'], first['base']
        if (any(m['base'] != m['i0'] for m in group) or
                [int(m['step'] or 0) for m in group] != [0, 4, 8, 12]):
            raise ValueError("Inconsistent bone matrix rows")
        count = 'g3_count' + base
        # Even a wrapped index * 16 is a multiple of 16. Adding up to
        # 15 cannot wrap it. Keep the original saturating buffer offset
        # addition, then subtract only for an in-range base.
        body = first['head']
        body += f"    uint {count} = {buf}BufferSize / 4u;\n"
        for m in group:
            body += f"    float4 {m['dst']} = float4(0.0);\n"
        body += f"    if ({base} < {count} && {count} - {base} >= {12 + width}u)\n    {{\n"
        for j, m in enumerate(group):
            body += (f"        {m['dst']}{suffix} = float{width}(*reinterpret_cast<const device packed_float{width}*>("
                     f"&{buf}.data[{base} + {4 * j}u]));\n")
        body += f"    }}\n    else if ({base} < {count})\n    {{\n"
        for j, m in enumerate(group):
            for k, lane in enumerate(lanes):
                i = 4 * j + k
                body += (f"        if ({count} - {base} > {i}u) "
                         f"{m['dst']}.{lane} = {buf}.data[{base} + {i}u];\n")
        for j, m in enumerate(ordered):
            edits.append((m.start(), m.end(), body + '    }' if j == 0 else ''))
    for a, b, text in sorted(edits, reverse=True):
        source = source[:a] + text + source[b:]
    return source


# Four scalar light components in the inner vertex loops. The first
# index is a byte address shifted right by two. Adding 1..3 to this
# index cannot overflow, even when the original byte address wrapped.
LIGHT_INDENT = ' ' * 12


def light_lane(i):
    first = (r'(?P<head>uint (?P<r0>_\d+) = (?:_\d+|\(_\d+ \+ (?:16|32)u\)) >> 2u;' if i == 0 else
             rf'uint (?P<r{i}>_\d+) = (?P=r0) \+ {i}u;')
    off = r'(?P<offset>buf\d+_dword_off)' if not i else r'(?P=offset)'
    buf = r'(?P<buf>ssbo_\d+)' if not i else r'(?P=buf)'
    addr = (first + rf'''
uint (?P<s{i}>_\d+) = (?P=r{i}) \+ {off};
uint (?P<i{i}>_\d+) = \((?P=s{i}) < (?P=r{i})\) \? 4294967295u : (?P=s{i});''')
    return (addr + (')' if not i else '') + rf'''
uint (?P<d{i}>_\d+);
if \((?P=i{i}) < \(\({buf}BufferSize - 0\) / 4\)\)
\{{
    (?P=d{i}) = (?P=buf)\.data\[(?P=i{i})\];
\}}
else
\{{
    (?P=d{i}) = 0u;
\}}''').replace('\n', '\n' + LIGHT_INDENT)


LIGHT_WORDS = re.compile('^' + LIGHT_INDENT + ('\n' + LIGHT_INDENT).join(
    light_lane(i) for i in range(4)), re.M)


def lighting(source):
    # All vertices use the same list of lights. Keep its binding and the
    # reflected byte count, but use the constant address space for both
    # vector and scalar reads. Bone indices still vary per vertex.
    buffers = {m['buf'] for m in LIGHT_WORDS.finditer(source)}
    if len(buffers) != 1:
        raise ValueError("Expected a single light buffer")
    buf, = buffers
    decl = require_scalar_buffer(source, buf, 'uint')
    if source.count(decl[0]) != 1:
        raise ValueError("Ambiguous light buffer declaration")
    source = source.replace(decl[0], decl[0].replace('const device ', 'constant ', 1))

    def replace(m):
        i = m['i0']
        count, v = 'g3_len' + i, 'g3_vec' + i
        body = f'''{m['head']}
uint {count} = {buf}BufferSize / 4u;
uint4 {v} = uint4(0u);
if ({i} < {count})
{{
    if ({count} - {i} >= 4u)
        {v} = uint4(*reinterpret_cast<constant packed_uint4*>(&{buf}.data[{i}]));
    else
    {{
        {v}.x = {buf}.data[{i}];
        if ({count} - {i} > 1u) {v}.y = {buf}.data[{i} + 1u];
        if ({count} - {i} > 2u) {v}.z = {buf}.data[{i} + 2u];
    }}
}}'''
        for j, lane in enumerate('xyzw'):
            body += f"\nuint {m['d' + str(j)]} = {v}.{lane};"
        return LIGHT_INDENT + body.replace('\n', '\n' + LIGHT_INDENT)

    output, count = LIGHT_WORDS.subn(replace, source)
    if count != 8:
        raise ValueError(f"Unexpected guarded light vector count: {count}")
    return output


def cse(source):
    # Only immutable scalar array-index expressions. Their definitions
    # dominate all folded uses. Never memoize loads, calls or FP operations.
    lines = source.splitlines(keepends=True)
    defined = {}
    count = 0
    for i, line in enumerate(lines):
        m = re.fullmatch(r'    uint (_\d+) = (\(?(_\d+) \* 16u(?:\) \+ (?:4|8|12)u)?);\n', line)
        if not m:
            continue
        dest, expression, index = m.groups()
        prior = defined.setdefault(expression, dest)
        if prior != dest:
            if any(len(re.findall(rf'\b{var}\s*=(?!=)', source)) != 1 for var in (index, prior)):
                raise ValueError("Non-SSA matrix index")
            lines[i] = f"    uint {dest} = {prior};\n"
            count += 1
    if not count:
        raise ValueError("No duplicate matrix indices")
    return ''.join(lines)


def split_fma(expr):
    if not expr.startswith('fma(') or not expr.endswith(')'):
        raise ValueError("Missing ordered sum")
    args, level, start = [], 0, 4
    for j in range(start, len(expr)-1):
        if expr[j] == '(':
            level += 1
        elif expr[j] == ')':
            level -= 1
        elif expr[j] == ',' and level == 0:
            args.append(expr[start:j].strip())
            start = j + 1
    if len(args) != 2 or level:
        raise ValueError("Unexpected ordered sum")
    return args[0], args[1], expr[start:-1].strip()


def schedule(source):
    # Split nested ordered sums into single operations at the first
    # available inputs. Preserve the exact FMA tree and all sample sites.
    lines = source.splitlines(keepends=True)
    ready, additions = {}, defaultdict(list)
    serial = 0

    def move(expr):
        nonlocal serial
        if not expr.startswith("fma(1.0, "):
            return expr
        _, left, right = split_fma(expr)
        left = move(left)
        refs = re.findall(r'\b(?:_\d+|g3sum\d+)\b', left + ' ' + right)
        if not refs or ".sample(" in expr or "[" in expr:
            raise ValueError("Unrecognized RGB accumulation")
        at = max(ready[r] for r in refs)
        serial += 1
        var = f"g3sum{serial}"
        ready[var] = at
        additions[at].append(f"    float {var} = fma(1.0, {left}, {right});\n")
        return var

    if source.count(".sample(") != 33:
        raise ValueError("Unexpected filter sample count")
    for i, line in enumerate(lines):
        m = re.fullmatch(r'    (?:float[24]?|bool) (_\d+) = (.*);\n', line)
        if m:
            var, expr = m.groups()
            if expr.startswith('fma(1.0, ') and expr.count('0.04044999') >= 4:
                ready[var] = ready[move(expr)]
                additions[ready[var]].append(f"    float {var} = g3sum{serial};\n")
                lines[i] = ''
            else:
                ready[var] = i
        elif line.startswith("    out.frag_color0.") and " = fma(0.03125, " in line:
            target, rhs = line.rstrip(';\n').split(' = ')
            scale, acc, bias = split_fma(rhs)
            lines[i] = f"    {target} = fma({scale}, {move(acc)}, {bias});\n"
    if serial != 93:
        raise ValueError(f"Unexpected filter chain length: {serial}")
    return ''.join(line + ''.join(additions[i]) for i, line in enumerate(lines))


def early_alpha(source):
    # Use the actual shader's predicate, including its precise comparison.
    # Keep the secondary sample inside the original branch.
    lines = source.splitlines(keepends=True)
    samples = [i for i, line in enumerate(lines) if ".sample(" in line]
    tests = [i for i, line in enumerate(lines) if '    bool ' in line and '-0.00999999' in line]
    if len(samples) not in (1, 2) or len(tests) != 1 or source.count('discard_fragment();') != 1:
        raise ValueError("Missing particle alpha clip")
    end = tests[0]
    predicate = lines[end].split()[1]
    first = samples[0]
    sample = re.fullmatch(r"    float4 (_\d+) = fs_img0\.sample\(.*\);\n", lines[first])
    if not sample or not first < end-1:
        raise ValueError("Unexpected first particle sample")
    alpha = re.fullmatch(r"    float (_\d+) = fma\(1\.0, fma\(in\.fs_in_attr0\.w, " +
                         sample[1] + r"\.w, 0\.0\), in\.fs_in_attr1\.w\);\n", lines[end-1])
    if (not alpha or re.findall(r'\b_\d+\b', lines[end]) != [predicate, alpha[1]] or
            f"    if (!{predicate})\n" not in lines or
            f"    if ({predicate})\n    {{\n        discard_fragment();\n    }}\n" not in source or
            (len(samples) == 2 and samples[1] <= end)):
        raise ValueError("Unrecognized particle clip shape")
    # No material reads are moved. Only the scalar alpha and its test
    # precede the long color conversion. Retain helper invocations.
    clip = lines[end-1:end+1]
    del lines[end-1:end+1]
    lines[first+1:first+1] = clip + [f"    if ({predicate}) {{ discard_fragment(); return out; }}\n"]
    return ''.join(lines).replace(f"    if ({predicate})\n    {{\n        discard_fragment();\n    }}\n", "")


# Restrict each reduction to its audited arithmetic graph. Normalize Cross
# temporaries, keeping every coefficient, sample site and channel selection.
FOCUS_GRAPH = "f69ac0f7b8cdcb921078da87e095c05d91cd3d8c6538b04765d718f84b5722b4"
VOLUME_GRAPH = "0d77ddaf885acc55b4efb7343c0fc365b23ef0dcac48a7381b5788abf384a1ca"


def arithmetic_graph(source):
    body = source[source.index("    constant uint& ssbo_"):].strip()
    ids = {}
    graph = re.sub(r'\b(?:g3_count)?_\d+\b',
                   lambda m: "_" + str(ids.setdefault(m[0], len(ids))), body)
    return hashlib.sha256(graph.encode()).hexdigest()


# The first two depth graphs use constant_alias_2, the last two use
# constant_alias_1. Each has a rigid and a weighted vertex input layout.
DEPTH_GRAPHS = {
    "a8940607405bff8ce1a370ed3e733399f54591dc6218d5a08cd292953eef0dd8",
    "58300fc406518062e61e9cbd4f239106ca1c08b35c094c0870ed3d4f046c0fc5",
    "1b3b1c89e0e29d0926fbe890c8dd5b0b14a2c0bda615f1c29c6c46b328b2a0fd",
    "979804986395f0d2d33dc6e03584847e59161cc19a5bc7513cadf9e5fef81b8a",
}


def rigid_depth(source):
    # Move the draw-wide skinning flag, including its bounded read, ahead
    # of the joint loads. Keep all per-component FMAs in their original order.
    # A single guest program also has unrelated vertex input layouts.
    # Only optimize the four audited graphs, regardless of cache numbering.
    if arithmetic_graph(source) not in DEPTH_GRAPHS:
        return source
    first = re.search(r"^    uint _\d+ = _\d+ \* 16u;", source, re.M).start()
    static_row = re.compile(r"^    uint _\d+ = 28u \+ buf[12]_dword_off;", re.M)
    constants = static_row.search(source, first).start()
    flag, = re.finditer(r"^    bool (_\d+) = (_\d+) != 0u;\n", source, re.M)
    pred, word = flag.groups()
    decl = source.index(f"    uint {word};\n", constants)
    # Cross emits a word offset and a saturating addition before the guard.
    index = source.rindex("    uint ", constants, decl)
    load = source.rindex("    uint ", constants, index)
    stop = source.index("    }\n", source.index("    else\n", decl)) + len("    }\n")
    selector = source[load:stop] + flag[0]
    body = source[constants:load] + source[stop:flag.start()] + source[flag.end():]
    terms = []

    def extract(match):
        name = f"g3Mix{len(terms)}"
        terms.append(f"    {name} = {match[1]};\n")
        return f"({pred} ? {name} : {match[2]})"

    body = re.sub(pred + r" \? (fma\(.*?\)) : (as_type<float>\(_\d+\))", extract, body)
    if len(terms) != 12:
        raise ValueError("Expected twelve weighted depth components")
    temps = "".join(f"    float g3Mix{i} = 0.0;\n" for i in range(12))
    branch = source[first:constants] + "".join(terms)
    return (source[:first] + selector + temps + f"    if ({pred}) {{\n" +
            textwrap.indent(branch, "    ") + "    }\n" + body)


FALLOFF_GRAPHS = {
    "cfbfffd1d0676a44424fd631adfb20b1db9c16d64c2ecbfc15deb9eae236def1",
    "9db053593930e0706f08722fadd6ed6fbd4f23b90a26b218cd3effd95a9a3e00",
}


def falloff_graph(source):
    start = source.index("    for (;;)\n")
    end = source.index("    out.gl_Position.", start)
    ids = {}
    graph = re.sub(r"\b(?:g3_vec|g3_len)?_\d+\b",
                   lambda m: "_" + str(ids.setdefault(m[0], len(ids))), source[start:end])
    return hashlib.sha256(graph.encode()).hexdigest()


def specialize_saturated_light(body):
    # Once the angle reaches the exact positive scale from the clamp, the
    # entire cosine expression has a constant input. Let Metal fold that
    # expression, including the guest's angle conversion. Do not assume
    # cos(pi) is exactly -1 or change the following accumulation.
    match, = re.finditer(
        r"^            float (_\d+) = fma\((\d+\.\d+), fast::clamp\(.*?, 0\.0, 1\.0\), 0\.0\);\n"
        r"            float (_\d+) = (fma\(1\.0, 1\.0, precise::cos\(.*?\)\));\n", body, re.M)
    angle, limit, result, expr = match.groups()
    constant, count = re.subn(rf"\b{angle}\b", limit, expr)
    if not count:
        raise ValueError("Missing clamped angle in light falloff")
    return (body[:match.start(3)] + result + ";\n" +
            f"            if ({angle} == {limit}) {{ {result} = {constant}; }}\n"
            f"            else {{ {result} = {expr}; }}\n" + body[match.end():])


def bounded_light_loop(body, address, stop, loads):
    # The audited loops test signed limits but address lights with uint.
    # A complete unsigned range also proves every byte multiply fits and
    # the signed termination test agrees. Negative starts must stay on
    # the original path, even if the upper limit is small.
    index = address[2]
    limit, = re.findall(rf"^        if \(int\((_[0-9]+)\) <= int\({index}\)\)$", body, re.M)
    end = body.index("\n    }\n", stop) + len("\n    }\n")
    original = "    for (;;)\n" + body[:end]
    fast = "    for (;;)\n" + body[:address.end()] + loads + body[stop:end]
    guard = (f"buf3_dword_off == 0u && {index} <= {limit} && "
             f"{limit} <= ssbo_4BufferSize / 48u")
    return (f"    if ({guard})\n    {{\n" + textwrap.indent(fast, "    ") +
            "    }\n    else\n    {\n" + textwrap.indent(original, "    ") + "    }\n" + body[end:])


def packed_lights(source, *, saturated=False, bounded=False):
    if falloff_graph(source) not in FALLOFF_GRAPHS:
        raise ValueError("Unexpected vertex light loops")
    separator = "    for (;;)\n"
    prefix, *loops = source.split(separator)
    # Each record contains 12 words. The five loops consume different
    # subsets in different orders. Only load a complete record directly
    # when the byte multiply cannot wrap and no base offset is applied.
    # Keep the original guarded loads for partial and overflowing ranges.
    rows = ((0, 4, 11), (0, 11), (0, 8, 4), (0, 8), (0, 8))
    for j, (body, blocks) in enumerate(zip(loops, rows, strict=True)):
        address, = re.finditer(r"^            uint (_\d+) = (_\d+) \* 48u;\n", body, re.M)
        stop = body.index("            float ", address.end())
        old = body[address.end():stop]
        index = address[2]
        inc, = re.findall(rf"^            _\d+ = {index} \+ 1u;\n", old, re.M)
        old = old.replace(inc, "")
        words = re.findall(r"^ +(?:uint )?(_\d+) = (?:g3_vec_\d+\.|ssbo_4\.data\[)", old, re.M)
        if len(words) != sum({0: 4, 4: 3, 8: 4, 11: 1}[b] for b in blocks):
            raise ValueError("Unexpected light components")
        code = inc
        for name in words:
            code += f"            uint {name};\n"
            old = old.replace(f"uint {name} =", f"{name} =").replace(f"            uint {name};\n", "")
        direct = f"                uint base = {address[1]} >> 2u;\n"
        for offset in blocks:
            if offset == 11:
                direct += f"                {words.pop(0)} = ssbo_4.data[base + 11u];\n"
                continue
            lanes = 3 if offset == 4 else 4
            direct += (f"                uint{lanes} row{offset} = uint{lanes}("
                     f"*reinterpret_cast<constant packed_uint{lanes}*>(&ssbo_4.data[base + {offset}u]));\n")
            for lane in "xyzw"[:lanes]:
                direct += f"                {words.pop(0)} = row{offset}.{lane};\n"
        if bounded:
            loads = code + textwrap.indent(textwrap.dedent(direct), "            ")
            loops[j] = bounded_light_loop(body, address, stop, loads)
            continue
        code += f"            if (buf3_dword_off == 0u && {index} < ssbo_4BufferSize / 48u)\n            {{\n"
        code += direct
        code += "            }\n            else\n            {\n"
        code += "".join("    " + line for line in old.splitlines(True)) + "            }\n"
        math = body[stop:]
        if saturated:
            math = specialize_saturated_light(math)
        loops[j] = body[:address.end()] + code + math
    return ("" if bounded else separator).join([prefix, *loops])


def reuse_falloff(source):
    # In both graphs the first two loops visit [0,a) and [a,b).
    # The next two visit exactly the same lights and repeat the same
    # distance, clamp and cosine. The final loop handles different lights.
    if falloff_graph(source) not in FALLOFF_GRAPHS:
        raise ValueError("Unexpected vertex light loops")
    separator = "    for (;;)\n"
    prefix, *loops = source.split(separator)
    prefix += "    float4 g3Falloff = float4(0.0);\n"
    for i, loop in enumerate(loops[:4]):
        counter, = re.findall(r"if \(int\(_\d+\) <= int\((_\d+)\)\)", loop)
        cosine, = re.finditer(r"^            float (_\d+) = fma\(1\.0, 1\.0, precise::cos\(.*?;\n",
                              loop, re.M)
        term = cosine[1]
        if i < 2:
            write = f"            if ({counter} < 4u) g3Falloff[{counter}] = {term};\n"
            loops[i] = loop[:cosine.end()] + write + loop[cosine.end():]
            continue
        # The third loop uses xyz deltas only for falloff. The fourth
        # still needs the distance and deltas for its normal dot product.
        start = cosine.start()
        for _ in range(4 if i == 2 else 1):
            start = loop.rindex("            float ", 0, start)
        original = loop[start:cosine.end()].replace(f"float {term} =", f"{term} =", 1)
        loops[i] = (loop[:start] + f"            float {term};\n"
                    f"            if ({counter} < 4u)\n            {{\n"
                    f"                {term} = g3Falloff[{counter}];\n"
                    "            }\n            else\n            {\n" +
                    textwrap.indent(original, "    ") + "            }\n" + loop[cosine.end():])
    return separator.join([prefix, *loops])


RAY_GRAPHS = {
    "cecb5b4decbd8c74020a192e6e3efe5d35833ff63a988251204c3a4b1f34a815": (3, 9),
    "6b3f534754bf96be8a757914582184df8ba59425a431901d8c9b399c3cd54250": (6, 0),
}


def ray_mask(source, *, zero=False):
    """Separate the three independent filter chains after all implicit-LOD samples."""
    shape = RAY_GRAPHS.get(arithmetic_graph(source))
    if not shape:
        raise ValueError("Unexpected ray mask graph")
    taps = re.findall(r"^    float4 (_\d+) = fs_img0\.sample\(", source, re.M)
    if len(taps) != 9:
        raise ValueError("Expected nine ray mask samples")
    start = source.index("    float4 " + taps[-1] + " =")
    end = source.index("    out.frag_color0.w", start)
    lines = source[start:end].splitlines(keepends=True)
    math = [x for x in lines if x.startswith("    float _") and " = fma(" in x]
    weights = [x.split()[1] for x in lines if " = as_type<float>" in x]
    outputs = [x for x in lines if x.startswith("    out.frag_color0.")]
    if (len(math), len(weights)) != shape or len(outputs) != 3:
        raise ValueError("Unexpected ray mask reduction")

    body = "".join(x for x in lines if x not in math and x not in outputs)
    if zero:
        # Exact +0 after filtering decodes to zero. Nonfinite guest weights
        # still need the original multiply-adds. Keep the alpha path intact.
        bits = " | ".join(f"as_type<uint3>({tap}.xyz)" for tap in taps)
        body += f"\n    uint3 present = {bits};\n"
        if weights:
            finite = " && ".join(f"isfinite({weight})" for weight in weights)
            body += f"    if (!({finite})) present = uint3(1u);\n"
        for i, lane in enumerate("xyz"):
            output = "zyx"[i]
            body += f"    if (present.{lane} != 0u) {{\n"
            body += "".join("    " + x for x in math[i::3])
            body += "    " + outputs[2-i]
            body += f"    }} else out.frag_color0.{output} = 0.0f;\n"
    else:
        # On this chain the three sRGB reductions are independent with identical
        # coefficients. Compare all nine taps *after* texture filtering. Only skip
        # work if both other lanes are bitwise identical to the first at every tap.
        # The RGB paths reverse BGR on export. Alpha has its own expression.
        bits = " | ".join(f"(as_type<uint2>({t}.yz) ^ as_type<uint2>({t}.xx))" for t in taps)
        body += f"    uint2 different = {bits};\n"
        body += "".join(math[::3]) + outputs[2]
        body += "    if (any(different != uint2(0u))) {\n"
        body += textwrap.indent("".join(math[1::3] + math[2::3] + outputs[:2]), "    ")
        body += "    } else out.frag_color0.xy = out.frag_color0.zz;\n"
    return source[:start] + body + source[end:]


def sharp_composite(source):
    if arithmetic_graph(source) != FOCUS_GRAPH:
        raise ValueError("Unexpected focus composite graph")

    # Use the bounded loads already emitted for these constant-buffer words.
    words = dict(re.findall(r'    uint _\d+ = (\d+)u \+ buf0_dword_off;\n'
                            r'    uint [^\n]+\n    uint (_\d+);', source))
    slopes = " | ".join(words[str(i)] for i in range(4, 8))
    # With zero slopes, ramps 0 and 1 saturated high and ramp 3 low,
    # min(r1,1-r0), min(r2,1-r1) and r3 all vanish. The exact output
    # is then the existing sharp sample's decoded BGR and zero alpha.
    # Branch uniformly before sampling the blur textures. Keep the full
    # expression for every other set of constants, including enabled DoF.
    start = source.rindex("    float4 ", 0, source.index("fs_img1.sample("))
    sharp = source.rindex("    float4 ", 0, source.index("fs_img3.sample("))
    end = source.rindex("    float4 ", 0, source.index("fs_img4.sample("))
    block = source[sharp:end]
    r, g, b = re.findall(r'    float (_\d+) = .*? \? fma\(', block)
    branch = f"""
    if (({slopes}) == 0u && as_type<float>({words['8']}) >= 1.0 && as_type<float>({words['9']}) >= 1.0 && as_type<float>({words['11']}) <= 0.0) {{
        out.frag_color0 = float4({b}, {g}, {r}, 0.0);
        return out;
    }}
"""
    return source[:start] + block + branch + source[start:sharp] + source[end:]


def volume_composite(source):
    # The two integer fetches, volume sample and tone mapping use only
    # draw constants and interpolants. The six sums are independent and
    # must retain every rounded addition, including the first one to zero.
    if arithmetic_graph(source) != VOLUME_GRAPH:
        raise ValueError("Unexpected volume composite graph")

    start = source.index("    bool _", source.index("    constant uint& ssbo_1BufferSize"))
    body = source.index("            uint2 ", start)
    end = source.index("    float ", source.index("            if (true)", body))
    count, = re.findall(r" = float\((_\d+)\);", source[end:])
    updates = list(re.finditer(r"^            (_\d+) = as_type<uint>\(fma\(.*;$",
                               source[body:end], re.M))
    if len(updates) != 6:
        raise ValueError("Expected six volume accumulators")
    invariant = source[body:body + updates[0].start()]
    invariant, removed = re.subn(r"^            _\d+ = _\d+ \+ 1u;\n", "", invariant, flags=re.M)
    if removed != 1:
        raise ValueError("Unexpected volume loop counter")
    loop = []
    for update in updates:
        target, = re.findall(r"as_type<float>\((_\d+)\)", update[0])
        loop.append(update[0].replace(update[1] + " =", target + " =", 1) + "\n")
    return (source[:start] + f"    if ({count}) {{\n" + invariant +
            f"        for (uint g3Step=0; g3Step<{count}; ++g3Step) {{\n" +
            "".join(loop) + "        }\n    }\n" + source[end:])


def tune(code, name, options):
    m = re.fullmatch(r'(?:clip_)?g3_([0-9a-f]{16})_[0-9]+', name)
    if not m:
        return code
    if name.startswith('clip_'):
        if 'skinning' in options and m[1] in PASSES['skinning']:
            code = skinning(code.decode(), m[1]).encode()
        if 'lighting' in options and m[1] in PASSES['lighting']:
            code = lighting(code.decode()).encode()
        if 'offsets' in options and m[1] in PASSES['offsets']:
            code = snapshot_offsets(code.decode(), m[1]).encode()
        if 'rigid_depth' in options and m[1] in PASSES['rigid_depth']:
            code = rigid_depth(code.decode()).encode()
        if 'falloff' in options and m[1] in PASSES['falloff']:
            code = reuse_falloff(code.decode()).encode()
        if 'bounded_lights' in options and m[1] in PASSES['bounded_lights']:
            code = packed_lights(code.decode(), bounded=True).encode()
        if 'packed_lights' in options and m[1] in PASSES['packed_lights']:
            code = packed_lights(code.decode(), saturated='saturated_lights' in options).encode()
    if "ray_zero" in options and m[1] in RAY_PROGRAMS:
        code = ray_mask(code.decode(), zero=True).encode()
    for option, operation in [('matrix', matrix), ('cse', cse), ('filter', schedule), ('alpha', early_alpha),
                              ('focus', sharp_composite), ('volume', volume_composite), ('rays', ray_mask)]:
        if option in options and m[1] in PASSES[option]:
            code = operation(code.decode()).encode()
    return code
