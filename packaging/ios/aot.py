#!/usr/bin/env python3
"""Compile private guest sources for iOS. Never load the Mac dylib on iOS."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "macos/launcher"))
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
from build_community import SUPPORTED
from community import SUBTITLE_UNIT, digest, enable_default_subtitles, valid_cache

SDKS = {"iphoneos": "arm64-apple-ios26.0", "macosx": "arm64-apple-macos26.0"}


def tool(sdk, *args):
    return subprocess.check_output(["xcrun", "--sdk", sdk, *args], text=True).strip()


def checked_profile(profile, resources, *, internal_proof=False):
    manifest = json.loads((resources / "build-manifest.json").read_text())
    if not valid_cache(profile, manifest["preparation_recipe"]):
        raise ValueError("Incomplete or mismatched prepared profile")
    report = json.loads((profile / "analysis.json").read_text())
    title = report["sfo"]["TITLE_ID"]
    settings = json.loads((profile / "profile.json").read_text())
    from paired_profiles import select_version
    select_version(report)
    if (settings["title_id"] != title or settings.get("dmem_mb") != 7104
            or settings["input"] != ([960,540] if internal_proof else [1280,720]) or settings["engine"] != 60):
        raise ValueError("Expected the CUSA01740 mobile profile")
    if internal_proof:
        manifest=json.loads((profile/"complete.json").read_text())
        files=manifest["files"]
        if (files.get("boot-linked.bin")!="4f55ba80b4d5db7336dbfef46e4b7e7b47fca00170561691ebb391a1787d3b49"
                or files.get("patches.bin")!="aa6520437a108f859128c69d41bd10b4d2c81a72b0d19afbcfb5e2c1ea5331d2"
                or settings.get("output")!=[960,540] or any(str(p.relative_to(profile)) not in files for p in (profile/"aot").glob("recomp*.c"))):
            raise ValueError("Unexpected sealed 540p local proof")
        from native_launch import validate_writes
        validate_writes((profile/"boot-linked.bin").read_bytes(),profile/"patches.bin")
    return title


def optimization(sdk, env=None, *, play=False):
    """Native Play defaults to -O3; the non-Play phone probe keeps -O1."""
    if sdk not in SDKS:
        raise ValueError("Unknown AOT target")
    env = os.environ if env is None else env
    if "G3_AOT_OPT" in env:
        level, source = env["G3_AOT_OPT"], "G3_AOT_OPT"
    elif sdk == "macosx" and "G3_MAC_AOT_OPT" in env:
        level, source = env["G3_MAC_AOT_OPT"], "G3_MAC_AOT_OPT"
    elif play and sdk == "iphoneos":
        level, source = "3", "native-play-default"
    else:
        level, source = ("3" if sdk == "macosx" else "1"), "pre-unification-default"
    if level not in ("1", "2", "3"):
        raise ValueError(source + " must be 1, 2 or 3")
    return level, source


def aot_options(play, env=os.environ):
    experiments = {}
    for key in ("G3_AOT_WAD_BUDGET", "G3_AOT_HALF_PARTICLES"):
        default = "1" if play and key == "G3_AOT_HALF_PARTICLES" else "0"
        setting = env.get(key, default)
        if setting not in ("0", "1"):
            raise ValueError(f"{key} must be 0 or 1")
        experiments[key] = setting == "1"
    layout = env.get("G3_AOT_SURFACE_CACHE", "0")
    if layout not in ("0", "verify", "1") or (layout != "0" and not play):
        raise ValueError("G3_AOT_SURFACE_CACHE must be 0, verify or 1 and requires Play")
    experiments["G3_AOT_SURFACE_CACHE"] = layout
    return experiments


def adaptive_sources(boot, base, recompiler, work):
    """Reuse normalized guest C across Play targets. Compiler policy stays per target."""
    import aot_vector_cache
    import isa_rewrite
    import play_aspect

    start = time.monotonic()
    files = (base/"aot/functions.tsv", base/"aot/offsets.txt", recompiler,
             HERE/"PlayAspect.def", HERE/"guest_version.py", Path(play_aspect.__file__), Path(isa_rewrite.__file__),
             Path(aot_vector_cache.__file__), Path(__file__))

    def inputs():
        env = {k: v for k, v in os.environ.items() if k.startswith(("BB_", "GOW3_AOT_"))}
        recipe = [hashlib.sha256(boot).hexdigest(), [digest(p) for p in files], env, sys.version]
        return hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()

    key = inputs()
    cache = work / "play-sources" / key
    if cache.is_dir():
        expected = json.loads((cache/"sources.json").read_text())
        actual = {p.name: digest(p) for p in cache.glob("recomp*.c")}
        if len(actual) != 37 or actual != expected:
            raise ValueError(f"Invalid cached Play sources: {cache}")
        action = "reused"
    else:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache.parent) as temp:
            stage = Path(temp)
            pins = play_aspect.emit(boot, base, recompiler, stage, "gow3PlayFocalScale", adaptive=True)
            if inputs() != key:
                raise ValueError("Play source inputs changed during generation")
            ready = stage/"sources"
            ready.mkdir()
            for name in pins:
                (stage/"aot"/name).rename(ready/name)
            (ready/"sources.json").write_text(json.dumps(pins, sort_keys=True))
            ready.rename(cache)
        action = "generated"
    print(f"Play AOT: {action} 37 sources in {time.monotonic()-start:.2f}s", flush=True)
    return cache


def build_objects(profile, resources, work, sdk, jobs, *, play=False, internal_proof=False,
                  aspect_base=None, train_aot=False):
    checked_profile(profile, resources, internal_proof=internal_proof)
    if aspect_base is not None:
        from paired_profiles import verify_profile
        verify_profile(profile)
        src = adaptive_sources((profile/"boot-linked.bin").read_bytes(), aspect_base,
                               (resources/"Recompiler/bin/gow3-aot-recomp").resolve(), work)
        from isa_rewrite import read_boot_linked
        spans, _ = read_boot_linked((profile/"boot-linked.bin").read_bytes())
        # Leading segment without the write flag. Zero keeps every load ordered.
        read_only = next((at + n for at, n, flags in spans if at == 0 and not flags & 2), 0)
        return compile_units(src, resources, work, sdk, jobs, play, play_options=play,
                             mac_clock=play, train_aot=train_aot, read_only=read_only)
    return compile_units(profile/"aot",resources,work,sdk,jobs,play,train_aot=train_aot)


def compile_units(src,resources,work,sdk,jobs,play,*,mac_clock=False,play_options=False,train_aot=False,read_only=0):
    sources = sorted(src.glob("recomp*.c"))
    if len(sources) < 2 or sources[0].name != "recomp.c":
        raise ValueError("Missing local guest C sources in " + str(src))
    include = resources / "Recompiler/include"
    # Keep the baseline objects available for repeatable Mac comparisons.
    # Preserve the recompiler's strict floating point and aliasing assumptions.
    level, selection = optimization(sdk, play=play)
    destination = work / sdk / ("aot" if level == "1" else "aot-O"+level)
    destination.mkdir(parents=True, exist_ok=True)
    flags = [tool(sdk, "-f", "clang"), "-target", SDKS[sdk],
             "-isysroot", tool(sdk, "--show-sdk-path"), "-std=gnu11", "-O"+level,
             "-fno-strict-aliasing", "-ffp-contract=off", "-fvisibility=hidden",
             "-I" + str(include / "src"), "-I" + str(include / "decoder")]
    experiments = aot_options(play)
    # The guard cookie only protects the translation's own register arrays, at
    # a load, store and compare per guest call. G3_AOT_STACK_GUARD=1 restores it.
    if play_options and os.getenv("G3_AOT_STACK_GUARD", "0") != "1":
        flags.append("-fno-stack-protector")
    cpu = os.getenv("G3_AOT_MCPU")  # local builds for one known Mac
    if cpu:
        if sdk != "macosx":
            raise ValueError("G3_AOT_MCPU is for Mac builds")
        flags.append("-mcpu=" + cpu)
    profile = os.getenv("G3_AOT_PROFILE")
    if train_aot and (sdk != "macosx" or profile is not None):
        raise ValueError("Train AOT only in Mac replay with G3_AOT_PROFILE unset")
    if (train_aot or profile is not None) and not (play and play_options and mac_clock and level == "3"):
        raise ValueError("AOT profiles require the shared adaptive Play translation at -O3")

    # The initializer address is pinned for CUSA01740. CUSA01623 keeps the game's default.
    if play and "L_f1d00: " in (src / SUBTITLE_UNIT).read_text():
        options = destination / "options" / SUBTITLE_UNIT
        options.parent.mkdir(exist_ok=True)
        options.write_text(enable_default_subtitles((src / SUBTITLE_UNIT).read_text()))
        sources = [options if p.name == SUBTITLE_UNIT else p for p in sources]

    if experiments["G3_AOT_WAD_BUDGET"]:
        import wad_budget
        tuned = destination / "wad"
        tuned.mkdir(exist_ok=True)
        for name in wad_budget.UNITS:
            (tuned/name).write_bytes(wad_budget.expand(src/name))
        sources = [tuned/p.name if p.name in wad_budget.UNITS else p for p in sources]

    if experiments["G3_AOT_HALF_PARTICLES"]:
        import particle_mode
        half = destination / "half" / particle_mode.UNIT
        half.parent.mkdir(exist_ok=True)
        half.write_bytes(particle_mode.enable_half_resolution(src/half.name))
        sources = [half if p.name == half.name else p for p in sources]

    if experiments["G3_AOT_SURFACE_CACHE"] != "0":
        import surface_layout
        sources = surface_layout.bind_sources(sources, destination / "surface-layout",
                                              experiments["G3_AOT_SURFACE_CACHE"])

    if play_options:
        import play_cheats
        import play_effects
        import play_texture_trace
        sources = play_cheats.bind_sources(sources, destination / "cheats")
        sources = play_effects.bind_sources(sources, destination / "effects")
        sources = play_texture_trace.bind_sources(sources, destination / "texture-trace")
        import grade_table
        sources = grade_table.bind_sources(sources, destination / "grade")

    if mac_clock:
        import mac_play_timing
        clock = destination / "clock" / mac_play_timing.UNIT
        unit, = (p for p in sources if p.name == clock.name)
        clock.parent.mkdir(exist_ok=True)
        clock.write_text(mac_play_timing.bind_clock(unit.read_text()))
        sources = [clock if p == unit else p for p in sources]

    # Last: the bindings above pin the original text.
    if play_options and os.getenv("G3_AOT_VECTOR_FENCES", "0") != "1":
        import guest_vector
        sources = guest_vector.bind_sources(sources, destination / "vector", read_only)

    version = subprocess.check_output([flags[0], "--version"])
    policy = {"sdk": sdk, "target": SDKS[sdk], "level": level, "selection": selection,
              "experiments": experiments, "compiler_flags": flags,
              "compiler_version": version.decode().splitlines()[0]}
    objects = destination
    if train_aot:
        flags.append("-fprofile-generate")
        objects = destination / "train"
    elif profile is not None:
        flags += ["-fprofile-use=" + profile, "-Werror=profile-instr-out-of-date"]
        objects = destination / "profiled"
    inputs = hashlib.sha256(json.dumps(flags).encode())
    inputs.update(version)
    headers = hashlib.sha256()
    for header in sorted(include.rglob("*.h")):
        entry = str(header.relative_to(include)).encode() + b"\0" + header.read_bytes()
        inputs.update(entry)
        headers.update(entry)
    if train_aot or profile is not None:
        import aot_profile
        identity = aot_profile.identity(sources, headers.hexdigest(), policy["compiler_version"])
        if train_aot:
            policy["training"] = identity
        else:
            value = aot_profile.verify(Path(profile), identity)
            inputs.update(value.encode())
            policy["profile_sha256"] = value
        objects.mkdir(exist_ok=True)
    (destination / "aot-policy.json").write_text(json.dumps(policy, indent=2) + "\n")

    def compile_source(source):
        extra = aot_profile.counter_flags(source) if train_aot else []
        signature = inputs.copy()
        if extra:
            signature.update(json.dumps(extra).encode())
        signature.update(source.read_bytes())
        target = objects / (source.stem + ".o")
        receipt = target.with_suffix(".json")
        if receipt.is_file() and target.is_file():
            saved = json.loads(receipt.read_text())
            if saved["key"] == signature.hexdigest() and saved["object"] == digest(target):
                return "reused"
        temp = target.with_suffix(".tmp")
        subprocess.run([*flags, *extra, "-c", source, "-o", temp], check=True)
        temp.replace(target)
        receipt.write_text(json.dumps({"key": signature.hexdigest(), "object": digest(target)}))
        return "built"

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        tasks = {pool.submit(compile_source, src): src for src in sources}
        for i, task in enumerate(as_completed(tasks), 1):
            print(sdk, i, "/", len(tasks), task.result(), tasks[task].name, flush=True)
    if profile is not None and aot_profile.sha(Path(profile)) != value:
        raise ValueError("Guest CPU profile changed during compilation")
    return [objects / (source.stem + ".o") for source in sources]


def configure(work):
    for key, name in (("TMPDIR", "tmp"), ("CLANG_MODULE_CACHE_PATH", "clang-cache")):
        path = work.resolve() / name
        path.mkdir(parents=True, exist_ok=True)
        os.environ[key] = str(path) + "/"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for path in ("resources", "profile", "work"):
        parser.add_argument("--" + path, type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--sdk", choices=SDKS, nargs="+", default=list(SDKS))
    args = parser.parse_args()
    configure(args.work)
    for sdk in args.sdk:
        build_objects(args.profile, args.resources, args.work, sdk, args.jobs)
