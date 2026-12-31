#!/usr/bin/env python3
"""Rebuild locally discovered SPIR-V programs for a selected Metal SDK."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess

import shader_tuning
from aot import HERE, configure, tool
from shader_recipe import (TRIPLES, entry_key, linked_key, publish_receipt,
                           receipt_matches, recipe)


def entry_point(data):
    if len(data) < 24 or len(data) % 4 or data[:4] != b"\x03\x02#\x07":
        raise ValueError("Bad SPIR-V module")
    offset = 20
    while offset < len(data):
        op, count = struct.unpack_from("<HH", data, offset)
        end = offset + 4 * count
        if not count or end > len(data):
            raise ValueError("Truncated SPIR-V instruction")
        if op == 15 and count >= 4:
            stage = struct.unpack_from("<I", data, offset + 4)[0]
            value, terminator, _ = data[offset + 12:end].partition(b"\0")
            if stage > 5 or not terminator or not value:
                raise ValueError("Unsupported SPIR-V execution model or entry point")
            name = value.decode("ascii")
            return ("vert", "tesc", "tese", "geom", "frag", "comp")[stage], name
        offset = end
    raise ValueError("SPIR-V has no entry point")


def final_msl(source: bytes) -> bytes:
    """Same offline strict arithmetic pass on both SDKs; retain fma and its call sites."""
    source = source.replace(b"[[clang::optnone]] ", b"")
    # The desktop cache holds one variant for passes that write depth and one,
    # with early tests, for passes that do not. Their numbering follows discovery
    # order and this renderer always takes the first. Early tests would store the
    # depth of discarded texels (solid foliage cards), so let Metal choose.
    if b"discard_fragment" in source:
        source = source.replace(b"[[ early_fragment_tests ]] ", b"")
    return source


def cross_args(original, name, stage):
    return ["--msl", "--msl-ios", "--msl-version", "40000",
            "--rename-entry-point", original, name, stage, "-"]


def shader_toolchain(sdk, stage, cross):
    metal, linker = (tool(sdk, "-f", name) for name in ("metal", "metallib"))
    flags = ["-target", TRIPLES[sdk], "-std=metal4.0", "-fno-fast-math", "-c"]
    sdk_path = Path(tool(sdk, "--show-sdk-path"))
    settings = next(p for p in (sdk_path/"SDKSettings.json", sdk_path/"SDKSettings.plist") if p.is_file())
    options = shader_tuning.enabled()
    spec = recipe(HERE, sdk, stage, flags,
        {"metal":metal,"metallib":linker,**({"spirv-cross":cross} if cross else {})},
        settings, extra_generators=("shader_tuning.py",) if options else (), uses_cross=bool(cross))
    if options:
        spec["tuning"] = options
    return metal, linker, flags, spec


def compile_library(cache, work, jobs, sdk="iphoneos"):
    cross = shutil.which("spirv-cross")
    if not cross:
        raise RuntimeError("Install the spirv-cross CLI to convert the local shader cache")
    files = sorted(cache.glob("0x*.spv"))
    if not files:
        raise ValueError("Warm the Mac shader cache first")
    out = work / "shaders" if sdk == "iphoneos" else work / sdk / "shaders"
    out.mkdir(parents=True, exist_ok=True)
    metal, linker, flags, build_recipe = shader_toolchain(sdk, "base", cross)

    def translate(path):
        source = path.read_bytes()
        stage, orig = entry_point(source)
        ident = "g3_" + path.stem[2:]
        if not ident.isidentifier():
            raise ValueError("Unexpected SPIR-V cache filename")
        result = dict(stage=stage, function=ident, source=path.name,
                      sha256=hashlib.sha256(source).hexdigest())
        # Capture before the AIR cache check. An unchanged module can be
        # paired with a different table walk or vertex specialization.
        from resource_bindings import capture
        bindings = capture(path, result)
        if bindings is not None:
            result["bindings"] = bindings
        receipt = out / (ident + ".key")
        args = cross_args(orig, ident, stage)
        key = entry_key(build_recipe, ident, {"spv":source}, {"cross":args,"final_msl":True})
        air = out / (ident + ".air")
        ms = out / (ident + ".metal")
        if receipt_matches(receipt, key, (ms, air)):
            return result
        try:
            code = subprocess.run([cross, *args],
                                  input=source, capture_output=True, check=True).stdout
            ms.write_bytes(shader_tuning.tune(final_msl(code), ident, build_recipe.get("tuning", ())))
            subprocess.run([metal, *flags, ms.name, "-o", air.name],
                           cwd=out, capture_output=True, check=True)
            publish_receipt(receipt, key, (ms, air))
        except subprocess.CalledProcessError as exc:
            result["error"] = exc.stderr.decode(errors="replace")[:1600]
        return result

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = []
        for n, item in enumerate(pool.map(translate, files), 1):
            results.append(item)
            if n == 1 or n % 100 == 0:
                print(n, "/", len(files), "compiled", sum("error" not in x for x in results),
                      item.get("error", "")[:160], flush=True)
    skipped = [r for r in results if "error" in r]
    compiled = [r for r in results if "error" not in r]
    (work / "shader-errors.json").write_text(json.dumps(skipped, indent=2))
    if skipped or not compiled:
        raise ValueError("Some shaders did not compile. See shader-errors.json")
    lib = out / "guest.metallib"
    display = out / "display.metallib"
    display_air = out / "display.air"
    ds = HERE / "Display.metal"
    display_key = entry_key(build_recipe, "display", {"msl":ds.read_bytes()}, {})
    display_stamp = out / "display.key"
    if not receipt_matches(display_stamp, display_key, (display_air, display)):
        subprocess.run([metal, *flags, ds, "-o", display_air], cwd=out, check=True)
        subprocess.run([linker, display_air, "-o", display], cwd=out, check=True)
        publish_receipt(display_stamp, display_key, (display_air, display))
    metadata = dict(target=sdk, minimum_os="26.0", metal="4.0", title=os.environ.get("G3_TITLE_ID", "CUSA01740"), programs=compiled,
                    display_sha256=hashlib.sha256(display.read_bytes()).hexdigest(),
                    deferred=[r["source"] for r in skipped])
    members = [(n, json.loads((out/(n+".key")).read_text())["key"], out/(n+".air"))
               for n in (item["function"] for item in compiled)]
    stamp, manifest = out / "guest.key", out / "guest.json"
    closure = linked_key(build_recipe, members, json.dumps(metadata, sort_keys=True).encode())
    if not receipt_matches(stamp, closure, (lib, manifest)):
        subprocess.run([linker, *(p.name for _,_,p in members), "-o", lib.name], cwd=out, check=True)
        metadata["sha256"] = hashlib.sha256(lib.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(metadata, indent=2))
        publish_receipt(stamp, closure, (lib, manifest))
    print("Compiled", len(compiled), "Metal functions. Deferred", len(skipped), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--sdk", choices=TRIPLES, default="iphoneos")
    args = parser.parse_args()
    configure(args.work)
    compile_library(args.cache, args.work, args.jobs, args.sdk)
