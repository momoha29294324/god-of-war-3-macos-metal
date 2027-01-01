#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Translate every draw program of the reviewed campaign capture for the guest's own sample count.

spartan_pso.py extends one particular converted image and reads multisampled
targets with a single sample. This one starts from the game files and keeps the
guest state, so its specializations are the ones a 2x draw asks for. Each
program comes from the verified inventory. The capture only supplies pairs,
vertex formats and the flattened resource tables. Nothing from a play session
is an input. The runtime still compares code and specialization before use.
"""
import argparse
from collections import Counter, defaultdict
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import pickle
import subprocess
import tempfile

import complete_shaders
import prebake_index as index
import shader_requirements
import spartan_pso
import spartan_shaders
import static_fragment
import static_vertex

# GNM data format, number format of the color targets named by the capture.
TARGETS = {81: (10, 9), 80: (10, 0)}


def bridge(path):
    lib = ct.CDLL(str(path))
    fn = lib.g3CampaignFragment
    fn.restype = ct.c_int
    fn.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_uint64, ct.c_uint64, ct.c_char_p, ct.c_uint32,
                   ct.c_char_p, ct.c_uint32, ct.POINTER(ct.c_uint32), ct.c_uint32,
                   ct.POINTER(spartan_shaders.Output)]
    return lib


class Game:
    """Headers and code of inventoried programs, checked against their digests."""

    def __init__(self, root, required):
        self.root, self.programs = root.resolve(strict=True), required["programs"]
        self.cache = {}

    def program(self, ident):
        if ident not in self.cache:
            p = self.programs[ident]
            site = p["sites"][0]
            path = (self.root / site["file"]).resolve(strict=True)
            if not path.is_relative_to(self.root):
                raise ValueError("Invalid program source")
            prefix = min(site["offset"], 4096)
            with path.open("rb") as stream:
                stream.seek(site["offset"] - prefix)
                data = stream.read(prefix + p["length"])
            code = data[prefix:]
            if len(code) != p["length"] or hashlib.sha256(code).hexdigest() != p["code_sha256"]:
                raise ValueError("Program bytes differ for " + ident)
            header = complete_shaders.linked_header(data[:prefix], prefix, int(p["stage"] == "vertex"),
                                                    p["abi_sha256"], p["usage"])
            self.cache[ident] = header, code
        return self.cache[ident]


def technique_index(required):
    """{(vertex, fragment): technique}, first by file order. Keep only what the translators read."""
    pairs, by_fragment = {}, defaultdict(list)
    for info in required["files"]:
        for item in info.get("techniques", ()):
            if "vertex" not in item or "fragment" not in item:
                continue
            key = item["vertex"], item["fragment"]
            if key not in pairs:
                pairs[key] = item
                by_fragment[item["fragment"]].append(item)
    return pairs, by_fragment


def requests(pipes):
    """Distinct (program pair, tables, targets) of the capture, by stage."""
    fragments, vertices, skipped = {}, {}, Counter()
    for key, vs, ps in pipes:
        if not ps:
            skipped["no-fragment"] += 1
            continue
        try:
            signature, _, _ = spartan_pso.vertex_state(vs.inputs)
            vertices.setdefault((vs.program, signature), vs)
        except spartan_pso.Unsupported as exc:
            skipped["vs " + str(exc)] += 1
        try:
            formats = spartan_pso.target_formats(spartan_pso.attachments(key))
        except spartan_pso.Unsupported as exc:
            skipped["ps " + str(exc)] += 1
            continue
        fragments.setdefault((vs.program, ps.program, ps.flat, formats), ps)
    return fragments, vertices, skipped


class Translator:
    def __init__(self, a, work):
        self.required = shader_requirements.load(a.requirements, shader_requirements.SCHEMA)
        self.game = Game(a.game, self.required)
        self.pairs, self.by_fragment = technique_index(self.required)
        self.lib = bridge(a.library)
        gcn = a.deps / "shaders-macosx/gcn"
        self.fragment_tool = static_fragment.build(a.deps/"ps4-native-mac", gcn, work/"fragment")
        self.vertex_tool = static_vertex.build(a.deps/"ps4-native-mac", gcn, work/"vertex")
        from prebake_shaders import source_reader
        self.source = source_reader(a.library)
        self.work = work
        self.bases = {}

    def base(self, vs, ps, color):
        """The WAD template of this linked pair: register state, not resources."""
        key = vs, ps, color
        if key not in self.bases:
            tech = self.pairs.get((vs, ps)) or next(iter(self.by_fragment.get(ps, ())), None)
            if not tech:
                raise ValueError("no linked technique")
            vh, _ = self.game.program(tech["vertex"])
            ph, code = self.game.program(ps)
            p = self.game.programs[ps]
            job = dict(id=ps, stage="fragment", technique=tech, vs_header=vh, ps_header=ph, code=code,
                       code_sha256=p["code_sha256"], abi_sha256=p["abi_sha256"],
                       semantics=self.required["semantics"], fragment_mode=color)
            with tempfile.TemporaryDirectory(dir=self.work) as folder:
                self.bases[key] = static_fragment.prebake(self.fragment_tool, job, Path(folder))
        return self.bases[key]

    def fragment(self, vs, ps, flat, formats):
        ident = f"{ps:016x}"
        blob = self.base(f"{vs:016x}", ident, "srgb" if formats[0] == 81 else "unorm")
        _, code = self.game.program(ident)
        words = [data | number << 8 for data, number in (TARGETS.get(f, (0, 0)) for f in formats)]
        out = spartan_shaders.Output()
        status = self.lib.g3CampaignFragment(blob, len(blob), ps, ps, code, len(code), flat, len(flat),
                                             (ct.c_uint32 * 2)(*words), 2, ct.byref(out))
        if status != 2:
            raise ValueError(out.error.decode(errors="replace"))
        return ct.string_at(out.blob, out.size), out.source

    def vertex(self, module):
        ident = f"{module.program:016x}"
        header, code = self.game.program(ident)
        with tempfile.TemporaryDirectory(dir=self.work) as folder:
            blob = static_vertex.prebake_captured(self.vertex_tool, folder, ident, header, code,
                                                  self.game.programs[ident], module.inputs, module.flat)
        return blob, self.source(blob, dict(stage="vertex", id=ident, code=code))


def translate(a):
    """Write one record per distinct (program, specialization). Resumable."""
    pipes = spartan_pso.capture(a.spm)
    fragments, vertices, skipped = requests(pipes)
    only = set(a.only.read_text().split()) if a.only else None
    print(len(fragments), "fragment and", len(vertices), "vertex requests;", dict(skipped), flush=True)
    store = a.out / "translated"
    store.mkdir(parents=True, exist_ok=True)
    errors, done = Counter(), Counter()
    with tempfile.TemporaryDirectory(dir=a.out) as tmp:
        t = Translator(a, Path(tmp))
        todo = [("f", f"{ps:016x}", (vs, ps, flat, fmt)) for vs, ps, flat, fmt in fragments]
        todo += [("v", f"{pid:016x}", module) for (pid, _), module in vertices.items()]
        todo.sort(key=lambda r: (r[1], r[0]))
        for i, (kind, ident, request) in enumerate(todo, 1):
            if only is not None and ident not in only or i % a.shards != a.shard:
                continue
            path = store / ident[:2] / f"{ident}-{request_key(kind, request)}.pkl"
            if path.is_file():
                done["reused"] += 1
                continue
            try:
                blob, source = t.fragment(*request) if kind == "f" else t.vertex(request)
            except (ValueError, KeyError, static_fragment.Unsupported, subprocess.CalledProcessError) as exc:
                errors[kind + " " + str(exc)[:110]] += 1
                continue
            p = t.game.programs[ident]
            record = dict(id=ident, stage="fragment" if kind == "f" else "vertex", blob=blob, source=source,
                          length=p["length"], code_sha256=p["code_sha256"])
            if kind == "f":
                record.update(vertex=f"{request[0]:016x}", formats=request[3])
            else:
                record.update(signature=spartan_pso.vertex_state(request.inputs)[0])
            path.parent.mkdir(exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_bytes(pickle.dumps(record))
            os.replace(temp, path)
            done[kind] += 1
            if sum(done.values()) % 1000 == 0:
                print(i, "/", len(todo), dict(done), sum(errors.values()), "errors", flush=True)
    print("done", dict(done), flush=True)
    for why, n in errors.most_common(25):
        print(f"{n:6d} {why}")


def learned(folder):
    """Records the renderer translated and accepted on this Mac (LiveRecord.h)."""
    import struct
    result = []
    for path in sorted(folder.glob("*.g3v")) if folder else ():
        data = path.read_bytes()
        magic, pid, stage, length, blob, source = struct.unpack_from("<8sQ4I", data)
        if (magic != b"G3LREC01" or len(data) != 64 + blob + source + 32 or
                hashlib.sha256(data[:-32]).digest() != data[-32:]):
            raise ValueError("Invalid learned record " + path.name)
        result.append(dict(id=f"{pid:016x}", stage="vertex" if stage else "fragment", length=length,
                           code_sha256=data[32:64].hex(), blob=data[64:64+blob], source=data[64+blob:64+blob+source],
                           learned=True))
    return result


def learned_pipelines(history, records, library):
    """Pipelines of this Mac's history, with learned programs named by their library in the bank."""
    import struct

    def name(stage, source):
        parts = b"G3-Mac-vs-v1" if stage == "vertex" else b"G3-Mac-ps-v1", source
        return "g3_live_" + hashlib.sha256(b"".join(struct.pack("<Q", len(p)) + p for p in parts)).hexdigest()

    names = {name(r["stage"], r["source"]): index.sha(r["source"]).hex() for r in records}
    rows, missing = [], 0
    for line in history.read_text().splitlines():
        if not line.startswith("R\t"):
            continue
        row = json.loads(line[2:])
        for i in (0, 1):
            bank, fn = row[1][i]
            if bank == 2:
                row[1][i] = [3, library[names[fn]]] if names.get(fn) in library else None
                row[1][2][9] = 3
        if None in row[1]:
            missing += 1
        else:
            rows.append(row)
    return rows, missing


def comparer(lib):
    fn = lib.g3CompareSpecialization
    fn.restype = ct.c_int
    fn.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_char_p, ct.c_size_t, ct.c_char_p, ct.c_size_t]
    why = ct.create_string_buffer(512)
    return lambda draw, candidate: fn(draw, len(draw), candidate, len(candidate), why, len(why))


def objects(a, required):
    """Distinct specializations per code family, with a route for every program id of the family.

    The id only narrows the runtime search. Programs with the same code and
    stage header differ by material name, so each can use the others' objects.
    """
    programs = required["programs"]

    def family(ident):
        p = programs[ident]
        return p["stage"], p["code_sha256"], p["abi_sha256"]

    members = defaultdict(list)
    for ident in programs:
        members[family(ident)].append(ident)
    groups, records = defaultdict(list), 0
    extra = learned(a.learned)
    translated = (pickle.loads(path.read_bytes()) for path in sorted((a.out / "translated").rglob("*.pkl")))
    for r in (*translated, *extra):
        p = programs[r["id"]]
        if (p["stage"], p["length"], p["code_sha256"]) != (r["stage"], r["length"], r["code_sha256"]):
            raise ValueError("Translated program differs from the inventory: " + r["id"])
        groups[family(r["id"])].append(r)
        records += 1
    accepts = comparer(bridge(a.library))
    result = []
    for fam, rows in groups.items():
        kept = []
        for r in rows:
            r["source_sha"] = index.sha(r["source"]).hex()
            # A learned record only adds what the capture cannot serve.
            twin = next((k for k in kept if (k["source_sha"] == r["source_sha"] or r.get("learned"))
                         and not accepts(r["blob"], k["blob"])), None)
            if twin:
                twin["uses"] += 1
                continue
            r.update(uses=1, ids=members[fam])
            kept.append(r)
        # The runtime tries candidates in index order.
        kept.sort(key=lambda r: -r["uses"])
        result += [dict(r, key=f"{i:06d}") for i, r in enumerate(kept)]
    print(sum(bool(r.get("learned")) for r in result), "specializations only known from this Mac")
    print(records, "records,", len(groups), "code families,", len(result), "specializations,",
          len({(r["stage"], r["source_sha"]) for r in result}), "Metal sources", flush=True)
    return result


def compile_bank(a):
    """Compile the distinct Metal sources and write the indexed bank."""
    from concurrent.futures import ThreadPoolExecutor
    from prebake_metal import PrebakeMetal
    required = shader_requirements.load(a.requirements, shader_requirements.SCHEMA)
    items = objects(a, required)
    metal = PrebakeMetal(a.out / "metal")
    sources = {}
    for r in items:
        sources.setdefault((r["stage"], r["source_sha"]), r["source"])
    libraries, failed = {}, {}

    def build(entry):
        (stage, digest), source = entry
        try:
            path = metal.compile(source, stage)
            return (stage, digest), (path, index.sha(path.read_bytes())), None
        except (ValueError, subprocess.CalledProcessError) as exc:
            detail = getattr(exc, "stderr", None) or str(exc).encode()
            return (stage, digest), None, detail.decode(errors="replace")[:300]

    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        for i, (key, built, why) in enumerate(pool.map(build, sources.items()), 1):
            if built:
                libraries[key] = built
            else:
                failed[key] = why
            if i % 500 == 0 or i == len(sources):
                print("compiled", i, "/", len(sources), len(failed), "failed", flush=True)
    for why, n in Counter(failed.values()).most_common(5):
        print(n, why)
    bank = []
    for r in items:
        built = libraries.get((r["stage"], r["source_sha"]))
        if built:
            bank.append(dict(id=r["id"], ids=r["ids"], key=r["key"], stage=r["stage"], blob=r["blob"],
                             blob_sha=index.sha(r["blob"]), code_sha256=r["code_sha256"], length=r["length"],
                             library=built[0], lib_sha=built[1]))
    index.write(a.out / "campaign.bin", required["sha256"], bank)
    (a.out / "libraries.json").write_text(json.dumps(
        {digest: built[1].hex() for (_, digest), built in libraries.items()}))
    print(len(bank), "objects,", (a.out / "campaign.bin").stat().st_size, "bytes")


def samples_for(colors):
    """Sample counts of the passes that use these targets when the guest keeps 2x scene targets."""
    first, second = colors[0], colors[1]
    if first[0] == 81 and not second[0]:
        # Partial write masks also occur in the resolved passes after the scene.
        return (2,) if first[-1] == 15 else (2, 1)
    if not first[0] and not second[0]:
        return 2, 1  # scene depth and shadow maps
    return (1,)


class StaticResolver(spartan_pso.Resolver):
    """Which packaged function the renderer picks first. The campaign bank serves the rest."""

    def load_prebakes(self, span, vertex_info):
        pass


def static_resolver(touchnx, image, pair):
    import plistlib
    import shader_image
    from shader_package import graphics_pins_for_inspection
    entries = dict(shader_image.resources(touchnx).dm_entries(image))
    pins = graphics_pins_for_inspection(plistlib.loads(pair.read_bytes()), image)
    native = shader_image.native_payload(b"".join(entries[shader_image.NATIVE].chunks()))
    native.setdefault("routes", {"checked": []})
    entries.setdefault(index.MEMBER, None)
    return StaticResolver(entries, native, pins, "")


def request_key(kind, request):
    tag = repr(request if kind == "f" else (request.program, request.inputs, request.flat)).encode()
    return hashlib.sha256(tag).hexdigest()[:24]


def library_table(a):
    """{translated record name: Metal source digest}"""
    table = {}
    for path in (a.out / "translated").rglob("*.pkl"):
        table[path.stem] = index.sha(pickle.loads(path.read_bytes())["source"]).hex()
    return table


def pipelines(resolver, pipes, table, library):
    """Descriptors of the campaign draws, most specific choice of each stage first.

    library maps a Metal source digest to the value stored for bank 3.
    """
    rows, skipped = {}, Counter()
    for i, (key, vs, ps) in sorted(enumerate(pipes), key=lambda p: (
            max(p[1][1].priority, p[1][2].priority if p[1][2] else 0), p[0])):
        if not ps:
            skipped["compute"] += 1
            continue
        try:
            colors = spartan_pso.attachments(key)
            signature, attrs, layouts = spartan_pso.vertex_state(vs.inputs)
        except spartan_pso.Unsupported as exc:
            skipped[str(exc)] += 1
            continue
        formats = spartan_pso.target_formats(colors)
        v = resolver.static(vs, signature)
        f = resolver.static(ps, b"")
        if not v:
            digest = table.get(f"{vs.program:016x}-" + request_key("v", vs))
            v = [3, library[digest]] if digest in library else None
        if not f:
            digest = table.get(f"{ps.program:016x}-" + request_key("f", (vs.program, ps.program, ps.flat, formats)))
            f = [3, library[digest]] if digest in library else None
        if not v or not f:
            skipped["no library"] += 1
            continue
        reflection = 3 if 3 in (v[0], f[0]) else 1
        for count in samples_for(colors):
            settings = [count, 0, 0, 1, 1, 3, 0, 0, 1, reflection, 0, 1]
            row = [f"campaign/{i}/{count}", [v, f, settings, colors, attrs, layouts]]
            rows.setdefault(json.dumps(row[1]), row)
    return list(rows.values()), skipped


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("translate", "count", "compile"))
    for name in ("requirements", "library", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("spm", "game", "deps"):
        parser.add_argument("--" + name, type=Path)
    parser.add_argument("--only", type=Path, help="File of program ids, for a focused run")
    parser.add_argument("--learned", type=Path, help="Folder of this Mac's accepted live records")
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--shard", type=int, default=0, help="Translate one of --shards parts")
    parser.add_argument("--shards", type=int, default=1)
    options = parser.parse_args()
    if options.step == "translate":
        translate(options)
    elif options.step == "count":
        objects(options, shader_requirements.load(options.requirements, shader_requirements.SCHEMA))
    else:
        compile_bank(options)
