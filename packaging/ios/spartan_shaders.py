# SPDX-License-Identifier: GPL-2.0-or-later
"""Specialize paired draw programs using only the reviewed SPSM and local game."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
import re
import sys
import tempfile

import prebake_index as index
from prebake_metal import PrebakeMetal


class Output(ct.Structure):
    _fields_ = [("source", ct.c_char_p), ("blob", ct.c_void_p), ("size", ct.c_size_t),
                ("single", ct.c_bool), ("changed_view", ct.c_bool), ("error", ct.c_char * 512)]


def compiler(path):
    fn = ct.CDLL(str(path)).g3SpartanFragment
    fn.restype = ct.c_int
    fn.argtypes = [ct.c_char_p, ct.c_size_t, ct.c_uint64, ct.c_uint64, ct.c_char_p, ct.c_uint32,
                   ct.c_char_p, ct.c_uint32, ct.c_uint32, ct.c_uint32, ct.POINTER(Output)]
    return fn


def read_codes(dump, programs, modules):
    """Check the exact local code behind each program. Do not open capture paths."""
    root = dump.resolve(strict=True)
    by_file = defaultdict(set)
    for module in modules:
        key = f"{module.program:016x}"
        p = programs[key]
        if p["stage"] != "fragment" or p["length"] != module.size or not p["abi_sha256"]:
            raise ValueError("Wrong local fragment identity for " + key)
        site = p["sites"][0]
        by_file[site["file"]].add((site["offset"], module.program))
    codes = {}
    for name, rows in sorted(by_file.items()):
        path = (root / name).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Invalid local program source")
        with path.open("rb") as src:
            for offset, program in sorted(rows):
                p = programs[f"{program:016x}"]
                src.seek(offset)
                code = src.read(p["length"])
                if len(code) != p["length"] or index.sha(code).hex() != p["code_sha256"]:
                    raise ValueError(f"Local fragment bytes differ for {program:016x}")
                codes[program] = code
    return codes


def specialize(fn, bank, objects, routes, module, fmt, code):
    """Match the runtime before selecting a Metal library, even for a unique digest."""
    code_hash = index.sha(code)
    existing, generated = set(), {}
    changed_view = False
    for i in routes:
        owner, at, _, size, _, length, stage, proof, digest, library = objects[i]
        if stage != 0 or length != len(code) or code_hash != proof:
            raise ValueError(f"Paired program disagrees for {module.program:016x}")
        bank.seek(at)
        packed = bank.read(size)
        if index.sha(packed) != digest:
            raise ValueError("Changed paired fragment blob")
        data = index.unpack_blob(packed)
        out = Output()
        status = fn(data, len(data), owner, module.program, code, length, module.flat,
                    len(module.flat), *fmt, ct.byref(out))
        changed_view |= out.changed_view
        if status == 1:
            existing.add(library.hex())
        elif status == 2:
            blob = ct.string_at(out.blob, out.size)
            generated[index.sha(blob)] = (blob, out.source, out.single)
        elif status != 0:
            raise ValueError(f"{module.program:016x}: {out.error.decode()}")
    return existing, generated, changed_view


ALPHA_FRAGMENT = 0xa43ce4305d4f73fb
ALPHA_SOURCE = bytes.fromhex("4ad8b50adf9edb8650612519bb74dbce2f201bf7472e520eef8adcc73f5e4cc0")


def uniform_alpha_sampling(source):
    """Keep implicit-LOD samples outside divergent control flow in the audited 1× material."""
    if index.sha(source) != ALPHA_SOURCE:
        raise ValueError("Unexpected single-sample alpha shader")
    # The rejected lanes only assigned dummy outputs before discarding.
    # Evaluate the read-only shading block for the whole quad, keeping the
    # original discard predicate, sample coordinates and output conversion.
    kill, = re.finditer(rb"^    if \((_[0-9]+)\)\n    \{\n        discard_fragment\(\);", source, re.M)
    guard = b"    if (!" + kill[1] + b")\n"
    begin = source.index(guard, 0, kill.start())
    body = begin + len(guard)
    otherwise = source.index(b"    else\n", body, kill.start())
    return source[:begin] + source[body:otherwise] + source[kill.start():]


def generate(work, deps, cache, jobs, dump, requirements, span, resolver, requests, missing_vs,
             *, uniform_alpha=False):
    """Prepend exact specializations. Keep the generic routes for all other draws."""
    import merge_prebakes
    import verify_prebake

    base = work / "original.bin"
    with base.open("wb") as stream:
        for block in span.chunks():
            stream.write(block)
    with base.open("rb") as stream:
        if index.HEADER.unpack(stream.read(index.HEADER.size))[1].hex() != requirements["sha256"]:
            raise ValueError("Local requirements differ from the paired image")
    codes = read_codes(dump, requirements["programs"], (m for m, fmt in requests))
    fn = compiler(work / "fragment.dylib")
    metal = PrebakeMetal(cache)
    compiled, objects, selected = {}, {}, {}
    changed_alpha = set()
    print(f"Specializing {len(requests)} fragment requests from {len(codes)} local programs",
          file=sys.stderr, flush=True)
    with base.open("rb") as bank, ThreadPoolExecutor(max_workers=jobs) as pool:
        for m, fmt in requests:
            code = codes[m.program]
            existing, generated, changed = specialize(
                fn, bank, resolver.objects, resolver.routes[m.program], m, fmt, code)
            if not changed and resolver.static(m, b""):
                continue
            if existing:
                if len(existing) != 1:
                    raise ValueError(f"Ambiguous compatible fragment for {m.program:016x}")
                selected[m, fmt] = existing.pop()
                continue
            for sha, (blob, src, single) in generated.items():
                if uniform_alpha and single and m.program == ALPHA_FRAGMENT:
                    src = uniform_alpha_sampling(src)
                    changed_alpha.add(sha)
                digest = index.sha(src)
                if digest not in compiled:
                    compiled[digest] = pool.submit(metal.compile, src, "fragment")
                key = f"{m.program:016x}"
                objects[sha] = dict(id=key, ids=[key], key=sha, blob=blob, blob_sha=sha, stage="fragment",
                                    code_sha256=index.sha(code).hex(), length=len(code),
                                    single_sample=single, source=digest)
            # Pipeline selection must use the same post-rewrite digest as the compiler.
            selected[m, fmt] = {objects[sha]["source"] for sha in generated}
        print(f"Compiling {len(compiled)} distinct iPhoneOS Metal 4 libraries", file=sys.stderr, flush=True)
        if uniform_alpha and not changed_alpha:
            raise ValueError("No matching 1× alpha specialization was generated")
        libraries = {}
        for i, (digest, future) in enumerate(compiled.items(), 1):
            path = future.result()
            libraries[digest] = (path, index.sha(path.read_bytes()))
            if i % 1000 == 0:
                print(f"Compiled {i}/{len(compiled)}", file=sys.stderr, flush=True)
    for item in objects.values():
        item["library"], item["lib_sha"] = libraries[item.pop("source")]
    for request, choice in selected.items():
        if isinstance(choice, set):
            choices = {libraries[d][1].hex() for d in choice}
            selected[request] = choices.pop() if len(choices) == 1 else None
    extra = work / "specialized.bin"
    index.write(extra, requirements["sha256"], objects.values())
    print("Verifying new GCN specializations and Metal argument layouts", file=sys.stderr, flush=True)
    inspection = index.inspect(extra, reflect=True)
    report = verify_prebake.verify(deps, extra, 0, extra.stat().st_size, requirements, inspection)
    report.update(single_sample=sum(bool(o.get("single_sample")) for o in inspection["objects"]),
                  requests=len(requests), programs=len(codes), fixed_only=len(requests)-len(selected),
                  unresolved=sum(v is None for v in selected.values()))
    if uniform_alpha:
        report["uniform_alpha"] = len(changed_alpha)
    vertex_objects = vertices(work, deps, work/"fragment.dylib", metal, dump, requirements, missing_vs)
    banks = [extra, base]
    stats = dict(fragments=report)
    if vertex_objects:
        vs = work / "vs.bin"
        index.write(vs, requirements["sha256"], vertex_objects)
        stats["vertices"] = verify_prebake.verify(
            deps, vs, 0, vs.stat().st_size, requirements, index.inspect(vs, reflect=True))
        banks.insert(0, vs)
    combined = work / "combined.bin"
    stats["bank"] = merge_prebakes.join(banks, combined, requirements)
    return combined, selected, stats


def vertices(work, deps, compiler, metal, dump, requirements, requests):
    """Compile only recorded fetch signatures that the paired library cannot serve."""
    from complete_shaders import linked_header
    from prebake_shaders import source_reader
    import static_vertex

    if not requests:
        return []
    source = source_reader(compiler)
    adapter = static_vertex.build(deps/"ps4-native-mac", deps/"shaders-macosx/gcn", work/"vs")
    result = []
    root = dump.resolve(strict=True)
    for (pid, signature), module in requests.items():
        ident = f"{pid:016x}"
        program = requirements["programs"][ident]
        site = program["sites"][0]
        path = (root / site["file"]).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Invalid vertex code path")
        prefix = min(site["offset"], 4096)
        with path.open("rb") as stream:
            stream.seek(site["offset"] - prefix)
            header = linked_header(stream.read(prefix), prefix, 1, program["abi_sha256"], program["usage"])
            code = stream.read(module.size)
        with tempfile.TemporaryDirectory(dir=work) as folder:
            blob = static_vertex.prebake_captured(adapter, folder, ident, header, code, program,
                                                  module.inputs, module.flat)
        msl = source(blob, dict(stage="vertex", id=ident, code=code))
        library = metal.compile(msl, "vertex")
        result.append(dict(id=ident, ids=[ident], key=signature, stage="vertex",
                           code_sha256=program["code_sha256"], length=len(code), blob=blob,
                           blob_sha=index.sha(blob), library=library, lib_sha=index.sha(library.read_bytes())))
    return result
