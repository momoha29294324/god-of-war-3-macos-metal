#!/usr/bin/env python3
"""Build and test the CUSA01740 opening from a demo volume and shaders.img."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import compact
from aot import SUPPORTED, build_objects, configure
from build import add_bundle_suffix, build_app, ipa_name, pin
from mobile_profile import prepare
from native import REPO, compiler
from verify import build_host, verify_app

REQUIRED = {"eboot.bin", "sce_module/libc.prx", "sce_module/libSceFios2.prx",
            "sce_sys/param.sfo", "sce_sys/icon0.png", "sce_sys/pic1.png",
            "EXEC/WAD/PS4_LE/SHELL.WAD", "EXEC/WAD/PS4_LE/REGION.TXT",
            "EXEC/WAD/PS4_LE/DEPENDENCYGRAPH.IFF", "EXEC/INTRO/BOOT0_10.GNF", "EXEC/INTRO/BOOT1.GNF"}


EXTENDED = "rom-opening-extended.img"


def opening_volume(source):
    """Prefer the localized expansion, then the expansion, then a standalone demo."""
    for name in ("rom-opening-extended-zh.img", EXTENDED):
        candidate = source / name
        if candidate.exists() or candidate.is_symlink():
            return candidate
    return source / "rom-part.img"


def workspace(root):
    root.mkdir(parents=True, exist_ok=True)
    marker = root / ".gow3-part"
    if not any(root.iterdir()):
        marker.write_text("1\n")
    if marker.is_symlink() or not marker.is_file() or marker.read_text() != "1\n":
        raise ValueError("Choose a new, empty --root reserved for the opening test")
    for name in ("GOW3", "GOW3/GOW3", "GOW3-Data", "_ios-arm64-build", "iOS", "iOS-Play"):
        if (root / name).is_symlink():
            raise ValueError("Unexpected link in test directory")
    work = root / "_ios-arm64-build"
    configure(work)
    return work


def build_tools(recomp, out):
    src = recomp / "Source"
    zydis = recomp / "ZydisSource"
    zycore = zydis / "dependencies/zycore"
    out.mkdir(parents=True, exist_ok=True)
    args = [*compiler("macosx"), "-O2", "-std=gnu11", "-DZYDIS_STATIC_BUILD", "-DZYCORE_STATIC_BUILD",
            "-I" + str(zydis / "include"), "-I" + str(zydis / "src"), "-I" + str(zycore / "include"),
            "-Wl,-dead_strip"]
    decoder = [zydis / "src" / (n + ".c") for n in
               ("Decoder", "DecoderData", "SharedData", "Register", "Mnemonic", "MetaInfo", "Utils")]
    decoder += [zycore / "src" / (n + ".c") for n in ("String", "Vector", "Allocator", "Format", "Zycore")]
    cpu = sorted((src / "src/cpu").glob("*.c")) + [src / "src/cpu/hostcall.S"]
    for name, source, extra in (("scan", "scan.c", []), ("recomp", "bbrecomp.c", cpu)):
        subprocess.run([*args, src / "tools/recomp" / source, *decoder, *extra, "-o", out / ("gow3-aot-" + name)], check=True)


def toolchain(work, app):
    """Use the distribution's AOT tools with this checkout's regional support."""
    mac = app / "Contents/Resources"
    manifest = json.loads((mac / "build-manifest.json").read_bytes())
    resources = work / "toolchain"
    resources.mkdir(exist_ok=True)
    # Only use source and headers from the Mac distribution for the iOS build.
    # Build the two host tools here so no precompiled donor executable needs to run.
    recomp = resources / "Recompiler"
    if recomp.is_symlink():
        recomp.unlink()
    recomp.mkdir(exist_ok=True)
    links = {"Licenses": mac / "Licenses", "Runtime": REPO}
    for name in ("Source", "ZydisSource", "include"):
        links["Recompiler/" + name] = mac / "Recompiler" / name
    for name, src in links.items():
        if not src.is_dir():
            raise ValueError("Incomplete Mac development resources in " + str(app))
        target = resources / name
        if target.is_symlink() and target.resolve() != src:
            target.unlink()
        if not target.exists():
            target.symlink_to(src, target_is_directory=True)
    supported = json.dumps(SUPPORTED, sort_keys=True)
    (resources / "supported-game.json").write_text(supported)
    key = hashlib.sha256((manifest["preparation_recipe"] + supported).encode())
    for pattern in ("scripts/*.py", "packaging/macos/native/*.py", "packaging/macos/launcher/*.py",
                    "patches/God_of_War_III_Remastered.xml", "packaging/ios/mobile_profile.py"):
        for f in sorted(REPO.glob(pattern)):
            key.update(f.relative_to(REPO).as_posix().encode() + b"\0" + f.read_bytes())
    key.update(Path(__file__).read_bytes())
    key.update(subprocess.check_output([compiler("macosx")[0], "--version"]))
    recipe = key.hexdigest()[:24]
    stamp = resources / "build-manifest.json"
    host_tools = recomp / "bin"
    if (not stamp.exists() or json.loads(stamp.read_bytes()).get("preparation_recipe") != recipe or
            not all((host_tools / name).is_file() for name in ("gow3-aot-scan", "gow3-aot-recomp"))):
        print("Compiling Mac AOT tools from source", flush=True)
        build_tools(recomp, host_tools)
        stamp.write_text(json.dumps({"preparation_recipe": recipe}))
    return resources


def block_index(files):
    """Reconstruct logical lengths from a standalone seekable volume."""
    if compact.TABLE not in files:
        return {}, b""
    side = files[compact.TABLE]
    if not compact.HEADER.size <= side.size <= compact.MAX_TABLE:
        raise ValueError("Invalid part block index length")
    table = b"".join(side.chunks())
    magic, block, count, chunks, total = compact.HEADER.unpack_from(table)
    start = compact.HEADER.size + count * compact.FILE.size
    if (magic != compact.MAGIC or block != compact.BLOCK or not 0 < count < len(files)
            or start + chunks * compact.CHUNK.size != len(table) or total > 4 << 30):
        raise ValueError("Invalid part block index")
    records = {}
    for i in range(count):
        offset, length, first, n = compact.FILE.unpack_from(table, compact.HEADER.size + i * compact.FILE.size)
        records[offset] = (length, start + first * compact.CHUNK.size, n)
    logical = {k: SimpleNamespace(size=records.get(v.offset, (v.size,))[0])
               for k, v in files.items() if k != compact.TABLE}
    if len(records) != count or compact.checked_table(logical, files) != table:
        raise ValueError("Invalid part file layout")
    return records, table


def extract(rom, destination, desktop):
    """Materialize build inputs on the Mac. The mobile test mounts the image directly."""
    from tools.resource_files import dm_entries, safe
    pin(rom)
    files = dm_entries(rom)
    records, table = block_index(files)
    files.pop(compact.TABLE, None)
    if any(not name.startswith("romfs/") or not safe(name) for name in files):
        raise ValueError(f"Unexpected path in {rom.name}")
    entries = {name.removeprefix("romfs/"): span for name, span in files.items()}
    if not REQUIRED <= entries.keys() or (desktop and "EXEC/WAD/PS4_LE/POS050.WAD" not in entries):
        raise ValueError(f"Missing opening files in {rom.name}")
    codec = compact.Codec() if records else None
    with rom.open("rb") as src:
        for name, span in entries.items():
            if not desktop and name not in REQUIRED:
                continue
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as dst:
                if span.offset not in records:
                    for data in span.chunks():
                        dst.write(data)
                    continue
                length, first, count = records[span.offset]
                for i in range(count):
                    offset, size, crc = compact.CHUNK.unpack_from(table, first + i * compact.CHUNK.size)
                    src.seek(span.offset + offset)
                    n = min(compact.BLOCK, length - i * compact.BLOCK)
                    data = src.read(size)
                    if len(data) != size:
                        raise ValueError("Truncated part data in " + name)
                    dst.write(codec.unpack(data, n, crc))
    print(f"Read {len(entries)} image entries, {len(records)} seekable files", flush=True)


def desktop_test(root, app, profile, resources, work, jobs):
    """Use the desktop backend to check controls and level resources separately."""
    from session import environment
    objects = build_objects(profile, resources, work, "macosx", jobs)
    out = work / "desktop"
    (out / "aot").mkdir(parents=True, exist_ok=True)
    for name in ("boot-linked.bin", "analysis.json", "link.json", "native-inputs.json", "aot-patches.json"):
        shutil.copyfile(profile / name, out / name)
    library = out / "aot/libgow3-recompiled.dylib"
    subprocess.run([*compiler("macosx"), "-dynamiclib", *objects, "-o", library], check=True)
    selection = json.loads((profile / "profile.json").read_text())
    data = root / "Mac-Test"
    data.mkdir(exist_ok=True)
    _, env = environment(app / "Contents/Resources", data, root / "GOW3/GOW3", selection,
                         "native", "60", False, "en", (out, out, selection))
    env.update(GOW3_FULLSCREEN="0", GOW3_RETINA="0")
    print("Desktop test with the Mac renderer and independent save data in", data, flush=True)
    subprocess.run([sys.executable, "-B", REPO / "run.py"], env=env, cwd=work, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for k in ("input", "app", "root", "touchnx"):
        parser.add_argument("--" + k, required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--rom", type=Path, help="Use this exact opening image instead of the default in --input")
    parser.add_argument("--host", action="store_true", help="Run the iOS Metal 4 path on this Mac")
    parser.add_argument("--desktop", action="store_true", help="Play the opening with the separate Mac renderer")
    parser.add_argument("--extended", action="store_true", help="Continue iOS graphics diagnostics past the logo")
    parser.add_argument("--play", metavar="DEPS", type=Path,
                        help="Use native Metal 4 and the codecs prepared by play_deps.py")
    parser.add_argument("--shaders", type=Path,
                        help="Reuse a combined Play shaders.img independently of the ROM directory")
    parser.add_argument("--legacy-shaders",type=Path,help="Accept this exact previously released seeded image too")
    parser.add_argument("--frames", type=int, default=1200, help="Bound the --play --host run by output count")
    add_bundle_suffix(parser)
    args = parser.parse_args()
    root, app, tn, source = (p.resolve() for p in (args.root, args.app, args.touchnx, args.input))
    if (args.shaders or args.legacy_shaders) and not args.play:
        parser.error("--shaders and --legacy-shaders require --play")
    ready = args.shaders.resolve() if args.shaders else None
    rom = args.rom.resolve() if args.rom else opening_volume(source)
    shaders = ready or source / "shaders.img"
    if args.jobs < 1 or not rom.is_file() or not shaders.is_file():
        parser.error(f"Use a positive job count and provide both {rom} and {shaders}")
    print(f"Opening volume: {rom}", flush=True)
    if not (tn / "tools/resource_files.py").is_file():
        parser.error("Expected a TouchNX checkout")
    if args.play and (args.frames < 1 or args.extended or args.desktop):
        parser.error("Use --play with a positive frame count, separately from diagnostic and desktop modes")
    play_deps = args.play.resolve() if args.play else None
    sys.path.insert(0, str(tn))
    work = workspace(root)
    resources = toolchain(work, app)
    game = root / "GOW3/GOW3"
    game.parent.mkdir(exist_ok=True)
    pin(shaders)
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        staged = Path(tmp) / "game"
        extract(rom, staged, args.desktop)
        if (args.extended or play_deps) and (staged / "EXEC/WAD/PS4_LE/SHELL.WAD").stat().st_size <= 4096:
            parser.error("This mode needs the opening resources beyond the logo")
        if play_deps:
            from tools.resource_files import dm_entries
            files = dm_entries(rom)
            if not {"romfs/EXEC/WAD/PS4_LE/POS050.WAD", "romfs/EXEC/CINEMATICS/OPENINGINT.BSF"} <= files.keys():
                parser.error("The opening needs POS050.WAD and OPENINGINT.BSF")
        if game.exists():
            game.rename(Path(tmp) / "old")
        staged.rename(game)
    profile = prepare(root, resources, scan=True)
    release = root / ("iOS-Play" if play_deps else "iOS")
    release.mkdir(exist_ok=True)
    pins = build_app(resources, profile, work, tn, game, release, args.jobs,
                     part=rom, preview=not (args.extended or play_deps), play_deps=play_deps,
                     bundle_suffix=args.bundle_suffix,play_shaders=ready,play_legacy_shaders=args.legacy_shaders)
    checks = work / ("play-checks" if play_deps else "checks")
    checks.mkdir(exist_ok=True)
    ipa = release / ipa_name(bundle_suffix=args.bundle_suffix)
    if play_deps:
        # If migration preserved an in-place old input, verify the canonical
        # output selected by the new Pair, not that preserved historical file.
        shaders=next((path for path in (release/"shaders.img",release/"shaders-seedless.img")
                      if path.is_file() and pin(path)==pins["shaders"]),None)
        if shaders is None: raise ValueError("Cannot locate the new paired external graphics")
    bundle, programs, _ = verify_app(ipa, shaders, profile, pins, checks, bundle_suffix=args.bundle_suffix)
    print(f"Verified iOS 26 ARM64, {pins['functions']} functions, Metal 4, {len(programs)} shaders", flush=True)
    if args.host:
        user = checks / "host-user"
        user.mkdir(exist_ok=True)
        if play_deps:
            import play
            test = play.link("macosx", resources, profile, work, tn, args.jobs, play_deps, shaders)
            env = dict(os.environ, G3_HOST_FRAMES=str(args.frames), GOW3_GPU_USER_DIR=str(user))
            if any((checks / path).exists() for path in ("pad.txt", "finish", "snapshot")):
                parser.error("Unexpected replay control file in " + str(checks))
            subprocess.run([test, rom, shaders, bundle / "Pair.plist", bundle, user],
                           cwd=checks, check=True, timeout=max(240, args.frames//4), env=env)
        else:
            build_host(resources, tn, work, profile)
            subprocess.run([work / "macosx/native/boot-test", rom, shaders, bundle / "Pair.plist",
                            bundle, user], cwd=checks, check=True, timeout=120)
    if args.desktop:
        desktop_test(root, app, profile, resources, work, args.jobs)


if __name__ == "__main__":
    main()
