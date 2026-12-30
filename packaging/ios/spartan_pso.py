#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Convert the reviewed SpartanPort SPSM capture into paired Play Metal 4 PSO predictions."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

from metal_exports import exports
import prebake_index as index
import pso_seed
import resource_bindings
import shader_image

HOST_CC = ["xcrun", "--sdk", "macosx", "clang++", "-O2", "-arch", "arm64", "-mmacosx-version-min=26.0"]
HERE = Path(__file__).resolve().parent
# SpartanPort e5a68b43, CUSA01623.spm. Raw key ABI and serialized structures
# are build-dependent. This pair was checked against the local CUSA01740
# catalogue and eboot (26,416 matching stage, length and XXH3 code hashes).
SOURCE = "afb6011620e5c0972d79097a75e63e766cc069881b7deb408c183b059d398158"
TARGET = shader_image.SPARTAN_SHADER_ID
EMPTY = 0xffffffff
STAGES = {(0, 0): "fragment", (1, 3): "vertex", (6, 5): "compute"}


class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.pos = 0

    def read(self, fmt):
        items = struct.unpack_from("<" + fmt, self.data, self.pos)
        self.pos += struct.calcsize("<" + fmt)
        return items[0] if len(items) == 1 else items

    def vector(self, unit=1):
        size = self.read("Q") * unit
        if size > 4 << 20 or self.pos + size > len(self.data):
            raise ValueError("Invalid SPSM vector length")
        self.pos += size
        return self.data[self.pos-size:self.pos]


@dataclass(frozen=True)
class Module:
    program: int
    stage: str
    size: int
    group: int
    priority: int
    inputs: tuple
    flat: bytes = b""


def capture(path):
    if path.stat().st_size != 3792404:
        raise ValueError("Unexpected SPSM length")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCE:
        raise ValueError("Unreviewed SPSM bytes or key ABI")
    magic, version, _, size = struct.unpack_from("<4sIQQ", raw)
    data = zlib.decompress(raw[24:])
    r = Reader(data)
    if ((magic, version, len(data)) != (b"SPSM", 1, size) or r.vector() != b"CUSA01623"
            or r.read("3I") != (8, 7, 5) or r.read("Q") != 26416):
        raise ValueError("Unexpected SPSM header")
    groups, programs = {}, []
    for _ in range(26416):
        program, hw, sw = r.read("QII")
        # Source path serves only as a locality hint. Never open it.
        source = bytes(r.vector())
        _, length, digest = r.read("QIQ")
        programs.append((program, STAGES[hw, sw], length, groups.setdefault(source, len(groups)), digest))

    modules = []
    for _ in range(r.read("Q")):
        ref, _, priority = r.read("IIB")
        program, stage, length, group, digest = programs[ref]
        r.vector()   # specialization serialized for the source backend
        user = r.vector(4)
        flat = r.vector(4)
        if stage != "compute" and (len(user) != 64 or not 64 <= len(flat) <= 4096 or user != flat[:64]):
            raise ValueError("Invalid SPSM draw binding snapshot")
        inputs = tuple(struct.iter_unpack("<4I", r.vector(16)))
        if r.read("IQ") != (length, digest) or priority > 1 or (inputs and stage != "vertex"):
            raise ValueError("Invalid module identity or inputs")
        modules.append(Module(program, stage, length, group, priority, inputs,
                              bytes(flat) if stage != "compute" else b""))

    pipes = []
    for _ in range(r.read("Q")):
        compute, key, slots = r.read("I"), bytes(r.vector()), r.read("8I")
        stages = {i: modules[s] for i, s in enumerate(slots) if s != EMPTY}
        signature = {i: m.stage for i, m in stages.items()}
        if compute == 1 and signature == {0: "compute"} and len(key) == 8:
            pipes.append((key, stages[0], None))
        elif compute == 0 and signature in ({3: "vertex"}, {3: "vertex", 0: "fragment"}):
            pipes.append((key, stages[3], stages.get(0)))
        else:
            raise ValueError("Unexpected SPSM stage slots")
    if len(modules) != 29116 or len(pipes) != 16341 or r.pos != size:
        raise ValueError("Invalid SPSM counts or trailing bytes")
    return pipes


class Unsupported(ValueError):
    """A known source state with no unambiguous counterpart in Play."""


# Geometry.inc g3VertexFormat and VertexInput.h g3VertexSlot. The reviewed
# input set contains only these formats, none requiring component remapping.
FORMATS = {0xe7: 31, 0xd7: 30, 0xb7: 29, 0x47: 28, 0xc7: 27,
           0xc1: 24, 0xa0: 9, 0xc5: 18, 0x57: 25}
SLOTS = (16, 17, 18, 19, 20, 21, 22, 23, 24, 26, 27, 29)


def vertex_state(inputs):
    attrs, layouts = [[0, 0, 0]] * 31, [[0, 1, 1]] * 31
    signature = bytearray()
    if len(inputs) > len(SLOTS):
        raise Unsupported("vertex-count")
    for i, (base, word, count, fmt) in enumerate(inputs):
        df, nf, stride = (fmt >> 15) & 15, (fmt >> 12) & 7, (word >> 16) & 0x3fff
        metal = FORMATS.get(df * 16 + nf)
        if not (metal and count and (base or word & 0xffff) and not word >> 31 and 0 < stride <= 2048):
            raise Unsupported("vertex-format")
        signature.append(int(nf == 5))  # signed integer vs float/normalized
        for j in range(4):
            component = (fmt >> (3 * j)) & 7
            signature.append(4 if df == 4 and component == 7 else component)
        attrs[i] = [metal, 0, SLOTS[i]]
        layouts[SLOTS[i]] = [stride, 1, 1]
    return bytes(signature), attrs, layouts


def u32(key, offset):
    return struct.unpack_from("<I", key, offset)[0]


def blend(word):
    factors = {6: 8, 7: 9, 8: 6, 9: 7, 13: 11, 14: 12, 19: 13, 20: 14}
    ops = (0, 1, 3, 4, 2)

    def factor(n):
        if n <= 5 or n == 10:
            return n
        if n not in factors:
            raise Unsupported("blend-factor")
        return factors[n]

    def channel(v):
        op = (v >> 5) & 7
        if op >= len(ops):
            raise Unsupported("blend-op")
        return [factor(v & 31), factor((v >> 8) & 31), ops[op]]

    if not word & (1 << 30):
        return [0, 1, 0, 0, 1, 0, 0]
    return [1] + channel(word) + channel(word >> 16 if word & (1 << 29) else word)


def attachments(key):
    # GraphicsPipelineKey, pinned little-endian capture only. Depth/stencil,
    # viewport and primitive restart are dynamic on Play. Source write masks
    # already include ApplyMask(BGRA), unlike the GNM masks in g3Blend.
    if len(key) != 1592 or u32(key, 344) & 31 not in (4, 6):
        raise Unsupported("primitive")
    n = u32(key, 180)
    if n not in (1, 2) or u32(key, 316) != 0xcc or u32(key, 336) or key[320] != 1:
        raise Unsupported("render-target-state")
    colors = [[0, *blend(0), 15]] * 8
    for i in range(n):
        mask = u32(key, 280 + 4*i)
        if not mask and not key[322+i]:
            continue
        fmt = u32(key, 184 + 8*i) & 1023
        pixel = {0x24a: 81, 0xa: 80, 0x1c5: 65, 0x1c4: 55}.get(fmt)
        if not pixel or not 0 < mask <= 15 or key[322+i] != 1:
            raise Unsupported("color-format")
        if pixel in (80, 81):
            if key[187+8*i:192+8*i].find(b"\x06\x05\x04\x07") < 0:
                raise Unsupported("swizzle")
            mask = ((mask & 1) << 2) | (mask & 10) | ((mask & 4) >> 2)
        elif mask != 15:
            raise Unsupported("post-mask")
        mask &= (u32(key, 312) >> (i * 4)) & 15
        colors[i] = [pixel, *blend(u32(key, 248 + 4*i)), ((mask & 7) << 1) | (mask >> 3)]
    return colors


def target_formats(colors):
    return colors[0][0], colors[1][0]


class Resolver:
    def __init__(self, entries, native, pins, vertex_info):
        def read(name):
            return b"".join(entries["graphics/" + name].chunks())

        programs = {p["function"]: p for p in json.loads(read("guest.json"))["programs"]}
        recipes = {n: read("ShaderCatalog/"+n[3:]+".recipe") for n in programs
                   if "graphics/ShaderCatalog/"+n[3:]+".recipe" in entries}
        table = resource_bindings.validate(pins, programs, recipes, native["layouts"])
        self.layouts = {**recipes, **table["layouts"], **native["layouts"]}
        for n in table["live"] + native["routes"]["checked"]:
            self.layouts.pop(n, None)
        self.fetch = {**native["fetches"], **table["fetches"]}
        self.alias = native["variants"]
        self.fragments = {}
        self.banks = (exports(read("guest.metallib")), exports(native["library"]), {})
        self.load_prebakes(entries[index.MEMBER], vertex_info)

    def load_prebakes(self, span, vertex_info):
        routes, self.objects = index.tables(span)
        libraries = index.library_stages(self.objects)
        if not self.banks[2].items() <= libraries.items():
            raise ValueError("Lost original prebake libraries")
        self.banks = (*self.banks[:2], libraries)
        self.routes = defaultdict(list)
        for program, i, reserved in routes:
            if reserved or i >= len(self.objects):
                raise ValueError("Invalid route")
            self.routes[program].append(i)
        self.vertex = {int(i): bytes.fromhex(v) for i, v in
                       (line.split("\t") for line in vertex_info.splitlines())}
        if self.vertex.keys() != {i for i, o in enumerate(self.objects) if o[6] == 1}:
            raise ValueError("Incomplete vertex specialization inspection")

    def static(self, module, signature):
        # Screen.m indexes only linked layouts. Geometry.inc takes the first
        # compatible VS variant, preferring clip exports over guest aliases.
        prefix = f"g3_{module.program:016x}_"
        if module.stage != "compute" and prefix + "0" not in self.layouts:
            return None
        for k in range(32 if module.stage == "vertex" else 1):
            name = prefix + str(k)
            if module.stage == "vertex":
                plan = self.layouts.get(name)
                if not plan or plan[15] * 5 != len(signature):
                    continue
                fetch = self.fetch.get(name)
                if fetch:
                    if fetch[:5] != b"G3V1" + bytes([plan[15]]) or len(fetch) != 5+9*plan[15]:
                        raise ValueError("Bad vertex recipe")
                    if any(fetch[5+9*j:14+9*j] != bytes(4) + signature[5*j:5*j+5]
                           for j in range(plan[15])):
                        continue
                elif plan[15] and plan[-plan[15]:] != signature[::5]:
                    continue
                if "clip_" + name in self.banks[1]:
                    return [1, "clip_" + name]
            if name in self.alias and module.stage != "compute":
                return [0, self.alias[name]]
            bank = int(name in self.banks[1])
            if self.banks[bank].get(name) == module.stage:
                return [bank, name]
        return None

    def function(self, module, signature=b"", *, color_format=None):
        fixed = self.static(module, signature)
        if fixed:
            return fixed
        if module.stage == "fragment":
            library = self.fragments.get((module, color_format))
            if not library:
                raise Unsupported("fragment-specialization")
            return [3, library]
        choices = self.paired(module, signature)
        if len(choices) != 1:
            raise Unsupported(module.stage + ("-ambiguous" if choices else "-unmatched"))
        return [3, choices.pop()]

    def paired(self, module, signature):
        choices = set()
        for i in self.routes.get(module.program, ()):
            obj = self.objects[i]
            if (index.STAGES[obj[6]] == module.stage and obj[5] == module.size and
                    (module.stage != "vertex" or self.vertex[i] == signature)):
                choices.add(obj[-1].hex())
        return choices

    def descriptors(self, key, vs, ps):
        if vs.stage == "compute":
            return "C", [["C", self.function(vs)]]
        if not ps:
            raise Unsupported("missing-fragment")
        colors = attachments(key)
        sig, attrs, layouts = vertex_state(vs.inputs)
        fmt = target_formats(colors)
        v, f = self.function(vs, sig), self.function(ps, color_format=fmt)
        vertices, fragments = [v], [f]
        # Viewport orientation is dynamic and absent from the SPSM key.
        # Without clip exports Geometry.inc can select the adjusted VS.
        if v[0] != 3 and not v[1].startswith("clip_"):
            adjusted = self.paired(vs, sig)
            if len(adjusted) == 1:
                vertices.append([3, adjusted.pop()])
        # Geometry.inc retries the fragment if the fixed texture view cannot
        # bind. Include that path only for a recorded change in image type.
        if f[0] != 3 and (alternate := self.fragments.get((ps, fmt))):
            fragments.append([3, alternate])
        variants = []
        for vertex in vertices:
            for fragment in fragments:
                reflection = 3 if vertex[0] == 3 or fragment[0] == 3 else 1
                settings = [key[320], 0, 0, 1, 1, 3, 0, 0, 1, reflection, 0, 1]
                variants.append([vertex, fragment, settings, colors, attrs, layouts])
        return "R", variants


def candidates(resolver, pipes):
    skipped, counts, rows = Counter(), Counter(), {}
    for i, (key, first, second) in sorted(enumerate(pipes), key=lambda p: (
            max(p[1][1].priority, p[1][2].priority if p[1][2] else 0), p[0])):
        try:
            kind, variants = resolver.descriptors(key, first, second)
        except Unsupported as e:
            skipped[str(e)] += 1
            continue
        # Only the primary descriptor contributes to the source row count.
        for j, candidate in enumerate(variants):
            ident = pso_seed.canonical(kind, candidate)
            counts[ident] += int(j == 0)
            if ident in rows:
                continue
            group = (second or first).group
            row = [f"sp/{group}/{i}", candidate] + (["C"] if kind == "C" else [])
            pso_seed.validate(kind, row, resolver.banks)
            rows[ident] = (kind, row)
    return rows, counts, skipped


def span_args(entries, *names):
    return [str(n) for name in names for n in (entries[name].offset, entries[name].size)]


def build_tools(work, deps):
    from play_deps import shader_libraries
    src = deps / "ps4-native-mac/3rdparty/gcn-recompiler"
    gcn = deps / "shaders-macosx/gcn"
    includes = [src/"include", src/"src", src, gcn]
    includes.extend(src/"externals"/d for d in (
        "fmt/include", "magic_enum/include", "boost", "sirit/include", "sirit/src",
        "sirit/externals/SPIRV-Headers/include", "sirit/externals/SPIRV-Headers/include/spirv/unified1"))
    cc = HOST_CC
    gcn_flags = [*cc, "-std=c++23", "-DNDEBUG", "-DFMT_USE_NONTYPE_TEMPLATE_ARGS=0",
                 "-Wno-invalid-offsetof", "-Wno-unknown-attributes", "-Wno-deprecated-declarations",
                 "-Wno-ignored-attributes", *["-I"+str(d) for d in includes]]
    subprocess.run([*gcn_flags, HERE/"SpartanVertex.cpp", gcn/"libgcn_recompiler.a",
                    "-lz", "-o", work/"vertex"], check=True)
    objc = ["-fobjc-arc", "-fblocks"]
    subprocess.run([*gcn_flags, *objc, "-I"+str(deps/"spirv-cross"), "-dynamiclib",
                    HERE/"SpartanFragment.mm", *shader_libraries(deps, "macosx"), "-framework", "Metal",
                    "-framework", "Foundation", "-lz", "-o", work/"fragment.dylib"], check=True)
    build_probe(work)


def build_probe(work):
    cc = HOST_CC
    objc = ["-fobjc-arc", "-fblocks"]
    subprocess.run([*cc, *objc, "-std=c++20", "-c", HERE/"SpartanProbe.mm", "-o", work/"probe.o"], check=True)
    subprocess.run([*cc, *objc, HERE/"MetalPipelines.m", HERE/"MetalArchive.m", work/"probe.o",
                    "-framework", "Metal", "-framework", "Foundation", "-lz", "-o", work/"probe"], check=True)


def probe_descriptors(work, image, entries, rows):
    return subprocess.check_output([work/"probe", image, *span_args(
        entries, "graphics/guest.metallib", shader_image.NATIVE, index.MEMBER)],
        text=True, input="".join(k[2:] + "\n" for k in rows)).splitlines()


def shader_requests(pipes, resolver):
    fragments, vertices = {}, {}
    for key, vs, ps in pipes:
        if not ps:
            continue
        try:
            fmt = target_formats(attachments(key))
            signature, _, _ = vertex_state(vs.inputs)
        except Unsupported:
            continue  # counted by candidates(), along with other unsupported states
        if resolver.routes.get(ps.program):
            fragments[ps, fmt] = None
        try:
            resolver.function(vs, signature)
        except Unsupported as exc:
            if str(exc) == "vertex-unmatched":
                vertices.setdefault((vs.program, signature), vs)
    return fragments, vertices


def convert(a, work):
    from shader_package import graphics_pins_for_inspection
    import shader_requirements
    import spartan_shaders
    pipes = capture(a.spm)
    pins = graphics_pins_for_inspection(plistlib.loads(a.pair.read_bytes()), a.image)
    if not pins.get("play") or pins["shader_id"] != TARGET:
        raise ValueError("Expected the verified CUSA01740 Play Pair for this conversion")
    native = shader_image.native_payload(shader_image.read_native(a.touchnx, a.image, pins))
    entries = shader_image.resources(a.touchnx).dm_entries(a.image)
    required = shader_requirements.load(a.requirements, shader_requirements.SCHEMA)
    build_tools(work, a.deps)
    vertex = subprocess.check_output([work/"vertex", a.image, *span_args(entries, index.MEMBER)], text=True)
    resolver = Resolver(entries, native, pins, vertex)
    observations = [pso_seed.parse(pso_seed.read_bounded(path), pso_seed.CAPTURE_MAGIC, TARGET, resolver.banks)
                    for path in a.capture]
    combined, resolver.fragments, stats = spartan_shaders.generate(
        work, a.deps, a.cache, a.jobs, a.dump, required, entries[index.MEMBER], resolver,
        *shader_requests(pipes, resolver), uniform_alpha=a.uniform_alpha)
    return probe(a, work, pipes, pins, native, resolver, observations, combined, stats)


def probe(a, work, pipes, pins, native, resolver, observations, combined, stats):
    image = work / "shaders.img"
    new = shader_image.pack(a.touchnx, a.image, None, image, prebake=combined, requirements=a.requirements)
    entries = shader_image.resources(a.touchnx).dm_entries(image)
    # Only the specialization bank can change. The observed prefix and the
    # static/vertex choices are valid only while all original routes survive.
    extra = shader_image.native_payload(b"".join(entries[shader_image.NATIVE].chunks()))
    if extra != native:
        raise ValueError("Repacking changed the native library, layouts or checked routes")
    vertex = subprocess.check_output([work/"vertex", image, *span_args(entries, index.MEMBER)], text=True)
    resolver.load_prebakes(entries[index.MEMBER], vertex)
    rows, counts, skipped = candidates(resolver, pipes)
    print(f"Probing {len(rows)} unique pipelines. Skipped {dict(skipped)}", file=sys.stderr, flush=True)
    results = probe_descriptors(work, image, entries, rows)
    for path, pair in ((a.image, pins), (image, new)):
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").digest() != pair["shader_image_sha256"]:
                raise ValueError("Paired shaders.img changed during conversion")
    data, report = finish(rows, counts, skipped, results, resolver.banks, observations, new["shader_id"])
    report.update(**stats, fingerprint=new["seed_fingerprint"], base_shader_id=TARGET,
                  image_sha256=new["shader_image_sha256"].hex())
    return data, report


def finish(rows, counts, skipped, results, banks, observations=(), shader_id=TARGET):
    if len(results) != len(rows) or set(results) - {"ok", "rejected"}:
        raise ValueError("Incomplete native Metal results")
    base = pso_seed.parse(shader_image.repository_seed(TARGET), pso_seed.SEED_MAGIC, TARGET, banks)
    known = {pso_seed.canonical(k, r[1]) for k, r in base}
    accepted = {k: rows[k] for k, result in zip(rows, results) if result == "ok"}
    if not accepted:
        raise ValueError("No Metal pipelines compiled")
    matched = sum(counts[k] for k in accepted)
    rejected = sum(counts.values()) - matched
    merged = pso_seed.merge_rows([base, accepted.values()])
    bundle = pso_seed.encode(merged, shader_id)
    # Keep all compiled predictions separate from observed demand. A future
    # review can change the captured prefix without re-running the converter.
    data = pso_seed.encode(pso_seed.merge_rows([accepted.values()]), shader_id)
    primary = sum(counts[k] > 0 for k in accepted)
    report = dict(shader_id=shader_id, source_sha256=SOURCE, source_rows=sum(counts.values())+sum(skipped.values()),
                  skipped=dict(skipped), matched_source_rows=matched, compile_rejected_source_rows=rejected,
                  unique_tested=len(rows), unique_compiled=len(accepted), duplicates=matched-primary,
                  additional_variants=len(accepted)-primary,
                  unique_by_kind=dict(Counter(k for k, _ in accepted.values())),
                  already_captured=len(known.intersection(accepted)), new=len(accepted.keys()-known),
                  bundled_rows=len(merged), bundled_bytes=len(bundle),
                  bundled_sha256=hashlib.sha256(bundle).hexdigest(), prediction_sha256=hashlib.sha256(data).hexdigest())
    if observations:
        observed = {pso_seed.canonical(k, row[1]) for group in observations for k, row in group}
        report["observed_unique"] = len(observed)
        report["observed_exact"] = len(observed.intersection(accepted))
    return data, report


def publish(a, work, data, report):
    sid = report["shader_id"]
    filename = shader_image.graphics_filename(report["fingerprint"])
    base = pso_seed.iter_rows(shader_image.repository_seed(TARGET), pso_seed.SEED_MAGIC, TARGET)
    predictions = pso_seed.iter_rows(data, pso_seed.SEED_MAGIC, sid)
    bundle = pso_seed.encode(pso_seed.merge_rows([base, predictions]), sid)
    if (hashlib.sha256(data).hexdigest() != report["prediction_sha256"] or
            hashlib.sha256(bundle).hexdigest() != report["bundled_sha256"]):
        raise ValueError("PSO seed changed during conversion")
    with tempfile.TemporaryDirectory(dir=a.out.parent) as d:
        stage = Path(d) / "result"
        stage.mkdir()
        image = stage / filename
        shutil.copyfile(work / "shaders.img", image)
        with image.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != report["image_sha256"]:
                raise ValueError("Changed shader image on publication")
        (stage / (sid + ".tsv")).write_bytes(bundle)
        (stage / "spartan.tsv").write_bytes(data)
        if shader_image.bundled_seed(a.touchnx, image, sid) != bundle:
            raise ValueError("Packaged PSO seed does not match the conversion")
        (stage / "conversion.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        stage.rename(a.out)
    print(f"Graphics package: {a.out / filename}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("spm", "touchnx", "image", "pair", "deps", "work", "dump", "requirements", "cache", "out"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=6)
    parser.add_argument("--uniform-alpha", action="store_true",
                        help="Experimentally shade whole quads before discard in the verified 1× material")
    parser.add_argument("--capture", type=Path, action="append", default=[],
                        help="Compare immutable demand descriptors without adding them to the predictions")
    a = parser.parse_args()
    if not a.work.is_dir() or not 1 <= a.jobs <= 32:
        parser.error("Use an existing Mac work directory and 1 to 32 workers")
    if a.out.exists() or a.out.is_symlink() or not a.out.parent.is_dir():
        parser.error("--out must name a new result directory under an existing parent")
    with tempfile.TemporaryDirectory(dir=a.work) as tmp:
        work = Path(tmp)
        data, report = convert(a, work)
        publish(a, work, data, report)
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
