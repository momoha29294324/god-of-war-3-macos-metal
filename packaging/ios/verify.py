#!/usr/bin/env python3
"""Check the shipped IPA, both DMROMFS1 inventories and an ARM64 host launch."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess
import sys
import zipfile

import compact
from aot import HERE, configure
from build import GAME_DATA, IPA, add_bundle_suffix, check_target, info, ipa_name, pair, pin
from images import game_files
from mobile_profile import prepare
from native import atrac_root


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def build_host(resources, touchnx, work, profile):
    subprocess.run([sys.executable, "-B", HERE / "native.py", "--resources", resources,
                    "--touchnx", touchnx, "--work", work, "--profile", profile, "--sdk", "macosx"], check=True)


def verify_app(ipa, gpu, profile, expected, checks, *, bundle_suffix=None):
    from tools.resource_files import dm_entries
    graphics = dm_entries(gpu)
    programs = json.loads(b"".join(graphics["graphics/guest.json"].chunks()))["programs"]
    if len({p["function"] for p in programs}) != len(programs):
        raise ValueError("Duplicate Metal entry point")
    libraries = {name: b"".join(graphics["graphics/" + name].chunks())
                 for name in ("guest.metallib", "display.metallib")}
    if expected.get("play"):
        from shader_image import read_native
        if pin(gpu) != expected["shaders"]:
            raise ValueError("shaders.img index or size differs from Pair.plist")
        packed = read_native(None, gpu, expected)
        import prebake_index
        if span := graphics.get(prebake_index.MEMBER):
            prebake_index.inspect(gpu, span.offset, span.size)
        libraries["mobile.metallib"] = plistlib.loads(packed)["library"]
    for name, data in libraries.items():
        binary = checks / name
        binary.write_bytes(data)
        headers = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "metal-objdump", "--metallib",
                                           "--all-headers", binary]).splitlines()
        if b"Platform: IOS" not in headers or b"PlatformMajor: 26" not in headers:
            raise ValueError("Unexpected Metal target in " + name)

    prefix = "Payload/GOW3.app/"
    bundle = checks / "Game"
    bundle.mkdir(exist_ok=True)
    with zipfile.ZipFile(ipa) as z:
        if z.testzip() or len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Invalid archive")
        if any(not n.startswith(prefix) or ".." in Path(n).parts or n.endswith((".img", ".dylib", ".c"))
               for n in z.namelist()):
            raise ValueError("Unexpected contents in IPA")
        if plistlib.loads(z.read(prefix + "Info.plist")) != info(expected.get("part", False),
                                                               play=expected.get("play", False),
                                                               bundle_suffix=bundle_suffix):
            raise ValueError("Unexpected device, bundle or OS settings in IPA")
        if z.read(prefix + "Licenses/LibAtrac9-LICENSE") != (atrac_root() / "LICENSE").read_bytes():
            raise ValueError("Incorrect LibAtrac9 license")
        exe = checks / "GOW3"
        exe.write_bytes(z.read(prefix + "GOW3"))
        check_target(exe)
        if expected.get("play"):
            from shader_package import reject_embedded
            from pso_seed import bundled_archive
            from paired_profiles import verify_archive, verify_symbols
            reject_embedded(exe, z.namelist())
            if bundled_archive(z,prefix,expected):
                (bundle/"pso_manifest.tsv").write_bytes(z.read(prefix+"Game/pso_manifest.tsv"))
            paired=verify_archive(z,prefix,expected,required="internal_profiles" in expected)
            verify_symbols(exe,paired)
        if not ((z.getinfo(prefix + "GOW3").external_attr >> 16) & 0o111):
            raise ValueError("Missing execute bit")
        if subprocess.run(["codesign", "-d", exe], capture_output=True).returncode == 0:
            raise ValueError("Expected unsigned device build")
        pins = bundle / "Pair.plist"
        pins.write_bytes(z.read(prefix + "Game/Pair.plist"))
        if plistlib.loads(pins.read_bytes()) != expected:
            raise ValueError("App and volumes are from different builds")
        for name in GAME_DATA:
            data = z.read(prefix + "Game/" + name)
            if data != (profile / name).read_bytes():
                raise ValueError("Different loader data in IPA: " + name)
            (bundle / name).write_bytes(data)

    return bundle, programs, graphics


def verify(root, touchnx, run_host, check_compact=False, *, bundle_suffix=None):
    filename = ipa_name(bundle_suffix=bundle_suffix)
    if check_compact and bundle_suffix is not None:
        raise ValueError("Only the unsuffixed build can be shared across compact and full volumes")
    work = root / "_ios-arm64-build"
    checks = work / "checks"
    checks.mkdir(parents=True, exist_ok=True)
    configure(work)
    game = root / "GOW3/GOW3"
    profile = prepare(root)
    release = root / "iOS"
    rom, gpu, ipa = (release / n for n in ("romfs.img", "shaders.img", filename))
    lite = root / compact.LITE
    compact_rom = lite / "romfs.img" if check_compact else None
    expected = pair(touchnx, game, profile, rom, gpu, compact_rom)
    from tools.resource_files import dm_entries
    from aux_layout import from_entries
    expected["aux_layouts"] = from_entries(dm_entries(gpu), expected)
    inventory = dm_entries(rom)
    if {name: path.stat().st_size for name, path in game_files(game)} != {
            name: span.size for name, span in inventory.items()}:
        raise ValueError("Game inventory mismatch")
    if check_compact:
        for name in (IPA, "shaders.img"):
            if digest(release / name) != digest(lite / name):
                raise ValueError("Different full and compact builds of " + name)
        packed = dm_entries(compact_rom)
        table = compact.checked_table(inventory, packed)
        sampled = compact.check_samples(inventory, packed, table)
        _, _, files, chunks, _ = compact.HEADER.unpack_from(table)
        print(f"Compact: {len(packed)-1} game files, {files} packed, {chunks} blocks, "
              f"{sampled} compared against full image, {compact_rom.stat().st_size:,} bytes")
    bundle, programs, graphics = verify_app(ipa, gpu, profile, expected, checks, bundle_suffix=bundle_suffix)
    pins = bundle / "Pair.plist"
    print(f"iOS 26 ARM64, unsigned, {expected['functions']} guest functions, {len(programs)} Metal 4 functions")
    print(f"Game: {len(inventory)} files. Graphics: {len(graphics)} files.")
    print("IPA SHA-256", digest(ipa), flush=True)
    if run_host:
        resources = root / "God of War III.app/Contents/Resources"
        build_host(resources, touchnx, work, profile)
        reader = checks / "test-volumes"
        subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-fobjc-arc", "-O2",
                        "-I" + str(HERE), "-I" + str(touchnx / "core/resources"),
                        HERE / "Volumes.m", HERE / "Blocks.c", HERE.parents[1] / "tests/ios_volumes.m",
                        "-framework", "Foundation", "-lcompression", "-lz", "-o", reader], check=True)
        editions = [(rom, gpu, "host-user", [])]
        if check_compact:
            ranges = checks / "test-image-ranges"
            repo = HERE.parents[1]
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-O2", "-I" + str(repo),
                            "-I" + str(touchnx / "core/resources"), repo / "tests/ios_blocks.c",
                            HERE / "Blocks.c", "-lcompression", "-lz", "-o", ranges], check=True)
            names = ["EXEC/WAD/PS4_LE/SHELL.WAD"]
            for prefix, ext in (("EXEC/", ".WAD"), ("EXEC/", ".XVAG"), ("ENGLISH/", ".XVAG"),
                                ("JAPANESE/", ".XVAG"), ("EXEC/", ".BSF")):
                choices = [k for k in packed if k.startswith("romfs/" + prefix) and k.endswith(ext)]
                if choices:
                    names.append(max(choices, key=lambda k: inventory[k].size).removeprefix("romfs/"))
            subprocess.run([ranges, "sample", compact_rom, rom, *names], check=True)
            editions.append((compact_rom, lite / "shaders.img", "host-user-compact", ["--compact"]))
        for image, library, username, flags in editions:
            subprocess.run([reader, image, library, pins, *flags], check=True)
            user = checks / username
            user.mkdir(exist_ok=True)
            subprocess.run([work / "macosx/native/boot-test", image, library, pins, bundle, user],
                           cwd=checks, timeout=120, check=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--touchnx", type=Path, required=True)
    cli.add_argument("--host", action="store_true", help="Also run the native Metal 4 test on this Mac")
    cli.add_argument("--compact", action="store_true", help="Check both editions and the shared IPA")
    add_bundle_suffix(cli)
    args = cli.parse_args()
    if args.compact and args.bundle_suffix:
        cli.error("--compact shares the unsuffixed IPA; use a separate test build without --compact")
    verify(args.root.resolve(), args.touchnx.resolve(), args.host, args.compact, bundle_suffix=args.bundle_suffix)
