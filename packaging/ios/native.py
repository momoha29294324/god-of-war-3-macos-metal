#!/usr/bin/env python3
"""Cross-build the ARM64 bootstrap and a Darwin integration test."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import os
from pathlib import Path
import subprocess

from compiler_deps import compile_object
from aot import HERE, SDKS, build_objects, configure, tool

REPO = HERE.parents[1]

def atrac_root():
    # A linked worktree can use the submodule at the same revision in the
    # main checkout without creating a second copy of its sources.
    rel = Path("third_party/LibAtrac9")
    path = REPO / rel
    if not (path / "C/src/libatrac9.h").is_file():
        common = subprocess.check_output(["git", "-C", REPO, "rev-parse", "--path-format=absolute",
                                           "--git-common-dir"], text=True).strip()
        path = Path(common).parent / rel
    if not (path / "C/src/libatrac9.h").is_file():
        raise ValueError("Initialize the LibAtrac9 submodule")
    return path


def static_dispatch(cpu, out):
    # The Mac runtime looks up this same entry via dlsym. Resolve it at
    # link time on iOS, keeping the original instruction coverage checks.
    source = (cpu / "recomp.c").read_text()
    begin = source.index('    const char *path = getenv("BB_RECOMP_LIB");',
                         source.index("void bbcpu_recomp_load("))
    end = source.index("    bbcpu_return_hook = return_hook;", begin)
    if "dlsym(library, BB_RECOMP_INIT)" not in source[begin:end]:
        raise ValueError("Unexpected upstream dispatch loader")
    code = source[:begin] + '''
    extern const RcFunction *bb_recomp_init(const RcApi *, size_t *);
    const char *path = "linked ARM64 text";
    const RcInit init = bb_recomp_init;
''' + source[end:]
    # The desktop reporter is a permanent timer thread. The mobile front end
    # reads the module-init result directly.
    code = code.replace("    pthread_t thread;\n    if (used && pthread_create(&thread, NULL, report, NULL) == 0) pthread_detach(thread);", "")
    boundary = "static int call_import(BbCpu *cpu, uint64_t target) {"
    if code.count(boundary) != 1:
        raise ValueError("Missing import boundary")
    code = code.replace(boundary, boundary + "\n    extern void gow3_ios_checkpoint(void);\n    gow3_ios_checkpoint();")
    # Play only. Both are off unless requested at launch.
    install = """        add(image_base + functions[i].offset, functions[i].fn);
        if (functions[i].direct && !no_direct()) *functions[i].direct = functions[i].fn;
"""
    if code.count(install) != 1:
        raise ValueError("Unexpected upstream function table")
    code = code.replace(install, """        const RcFn guest = g3_guest_wait(functions[i].offset, functions[i].size, functions[i].hash, functions[i].fn);
        add(image_base + functions[i].offset, guest);
        if (functions[i].direct && !no_direct()) *functions[i].direct = guest;
""")
    guest = "    if (!bbcpu_is_guest_code(target)) return 0;\n"
    if code.count(guest) != 1:
        raise ValueError("Unexpected upstream import call")
    code = code.replace(guest, "    if (!bbcpu_is_guest_code(target)) return g3_host_call(cpu, target);\n")
    declaration = "/* An import stub (jmp [rip+slot])"
    if code.count(declaration) != 1:
        raise ValueError("Missing import call comment")
    code = code.replace(declaration, '#include "GuestCalls.h"\n' + declaration)
    path = out / "static_dispatch.c"
    if not path.exists() or path.read_text() != code:
        path.write_text(code)
    return path


def compiler(sdk):
    return [tool(sdk, "-f", "clang"), "-target", SDKS[sdk],
            "-isysroot", tool(sdk, "--show-sdk-path")]


def eop_probe_flags(sdk):
    """Compile the optional writer/snapshot probe into both halves of Play."""
    if os.getenv("G3_EOP_PROBE_BUILD") != "1":
        return []
    return ["-DG3_IOS_EOP_PROBE=1" if sdk == "iphoneos" else "-DG3_HOST_EOP_PROBE=1"]


def renderer_sources():
    # OS adapters (App/TouchPad or tests/ios_play) are appended by the caller.
    return [HERE / name for name in ("Volumes.m", "Screen.m", "MetalReplay.m",
            "Timeline.m", "MetalPipelines.m", "MetalArchive.m", "Controller.m")]


def renderer_objects(sdk, out, flags, sources):
    out.mkdir(parents=True, exist_ok=True)
    return [compile_object([*compiler(sdk), *flags], src, out/(src.name+".o"),
                           [Path(__file__).resolve()]) for src in sources]


def runtime(resources, work, sdk, touchnx, jobs=3, *, playback=None, internal_proof=False, adaptive=False):
    first_battle = bool(sdk == "iphoneos" and playback and os.getenv("G3_IOS_FIRST_BATTLE_BUILD")=="1")
    out = work / sdk / ("play-runtime-first-battle" if first_battle else "play-runtime" if playback else "native")
    out.mkdir(parents=True, exist_ok=True)
    recomp = resources / "Recompiler"
    cpu = recomp / "Source/src/cpu"
    zydis = recomp / "ZydisSource"
    zycore = zydis / "dependencies/zycore"
    comp = compiler(sdk)
    atrac = atrac_root()
    includes = [REPO, REPO / "src", HERE, atrac.parents[1], cpu, cpu.parent, zydis / "include", zydis / "src",
                zycore / "include", touchnx / "core/resources"]
    flags = ["-DGOW3_ARM64=1", "-DGOW3_IOS=1", "-DGOW3_AOT_ONLY=1",
             "-DZYDIS_STATIC_BUILD", "-DZYCORE_STATIC_BUILD",
             "-O2", "-fno-omit-frame-pointer", "-ffp-contract=off", "-fno-strict-aliasing",
             *("-I" + str(path) for path in includes)]
    excluded = {"runtime_pad.c"}
    if playback:
        flags += ["-DGOW3_IOS_PLAY=1", "-I" + str(playback / "include"), *eop_probe_flags(sdk)]
    else:
        excluded.add("runtime_videodec.c")
    sources = [s for s in sorted((REPO / "src").glob("runtime*.c")) if s.name not in excluded]
    sources += [REPO / "src" / f for f in ("compat_macos.c", "probe.c", "isa_rewrite.c", "isa_emulate.c")]
    sources += sorted((atrac / "C/src").glob("*.c"))
    sources += [HERE / "Audio.c", HERE / "Bootstrap.c", HERE / "Mp3.c", HERE / "RenderDiagnostic.c"]
    sources += [HERE / "Events.c", HERE / "Gnm.cpp", HERE / "CommandStream.cpp", HERE / "TileLayout.mm", HERE / "Submit.c",
                    HERE.parent / "macos/headless_gpu.c"]
    sources += [HERE / "Blocks.c"]
    if adaptive:
        sources += [HERE / "TextureTrace.c"]
    if first_battle:
        flags += ["-DG3_IOS_FIRST_BATTLE=1"]
        sources += [HERE / "FirstBattleReplay.c"]
    if sdk == "iphoneos":
        sources += [HERE / "MobileLifecycle.c", HERE / "MobileLog.c", HERE / "NxTiming.c", HERE / "MobileEnv.c"]
    elif playback:
        sources += [HERE / "NxTiming.c"]
    sources += [p for p in sorted(cpu.glob("*.c")) if p.name not in ("recomp.c", "jit_arm64.c")]
    sources += [cpu / "hostcall.S", static_dispatch(cpu, out)]
    sources += [zydis / "src" / (n + ".c") for n in
                ("Decoder", "DecoderData", "SharedData", "Register", "Mnemonic", "MetaInfo", "Utils")]
    sources += [zycore / "src" / (n + ".c") for n in ("String", "Vector", "Allocator", "Format", "Zycore")]

    def compile_one(src):
        obj = out / (("atrac-" if atrac in src.parents else "") + src.name + ".o")
        command = [*comp, *flags]
        if adaptive and src.name in ("Bootstrap.c","Submit.c","probe.c","runtime_memory.c","runtime_file.c"):
            command.append("-DG3_PLAY_ASPECT=1")
        if adaptive and playback and src.name in ("Bootstrap.c","headless_gpu.c"):
            command.append("-DG3_MAC_PLAY_CLOCK=1")
        if internal_proof and src.name=="Submit.c":
            command.append("-DG3_INTERNAL_540_LOCAL_PROOF=1")
        if playback and src.name in ("Bootstrap.c","NxTiming.c"):
            command.append("-DG3_NATIVE_NX_TIMING=1")
        if src.suffix == ".c":
            command.append("-std=gnu11")
        elif src.suffix in (".cpp", ".mm"):
            command.extend(["-std=c++20", "-fno-exceptions", "-fno-rtti"])
        return compile_object(command, src, obj, [Path(__file__).resolve()])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        objects = list(pool.map(compile_one, sources))
    return objects


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("resources", "work", "touchnx"):
        p.add_argument("--" + arg, required=True, type=Path)
    p.add_argument("--sdk", choices=SDKS, required=True)
    p.add_argument("--profile", type=Path)
    a = p.parse_args()
    configure(a.work)
    objects = runtime(a.resources, a.work, a.sdk, a.touchnx)
    if a.sdk == "macosx":
        if not a.profile:
            p.error("Use --profile with the mobile profile for the host test")
        objects += build_objects(a.profile, a.resources, a.work, a.sdk, 3)
        subprocess.run([*compiler(a.sdk), *objects, "-fobjc-arc", "-fblocks", "-O2", "-I" + str(HERE),
                        "-I" + str(a.touchnx / "core/resources"), HERE / "Volumes.m", HERE / "Screen.m", HERE / "MetalReplay.m", HERE / "Timeline.m", HERE / "MetalPipelines.m", HERE / "MetalArchive.m",
                        HERE / "Controller.m", REPO / "tests/ios_metal4.m", "-framework", "GameController",
                        "-framework", "Metal", "-framework", "Foundation", "-framework", "AudioToolbox",
                        "-framework", "QuartzCore", "-framework", "MetalKit", "-framework", "AppKit", "-lcompression", "-lz",
                        "-Wl,-dead_strip", "-o", a.work / a.sdk / "native/boot-test"], check=True)
