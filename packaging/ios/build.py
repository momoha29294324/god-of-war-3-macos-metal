#!/usr/bin/env python3
"""Build a local CUSA01740 ARM64 app and pair it with two TouchNX volumes."""
import argparse
from datetime import date, datetime, timezone
import os
import hashlib
import json
import plistlib
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import compact
from aot import HERE, build_objects, configure
from mobile_profile import prepare
from native import REPO, atrac_root, compiler, renderer_objects, renderer_sources, runtime

sys.path.insert(0, str(REPO / "scripts"))
from native_launch import require_arm64, validate_writes

HEADER = struct.Struct("<8sQQQ")
BUNDLE = "org.gow3apple.ios"
IPA = "GOW3-CUSA01740.ipa"
GAME_DATA = ("boot-linked.bin", "content.bin", "patches.bin")
SHADERS = {"library": "guest.metallib", "meta": "guest.json", "display": "display.metallib",
           "programs": "AssetIndex/programs.tsv"}


def pin(image):
    size = image.stat().st_size
    with image.open("rb") as f:
        header = f.read(HEADER.size)
        if len(header) != HEADER.size:
            raise ValueError("Missing image header")
        magic, offset, length, count = HEADER.unpack(header)
        if (magic != b"DMROMFS1" or count == 0 or offset < HEADER.size or offset + length != size
                or not count * 24 <= length <= 8 << 20):
            raise ValueError("Invalid DMROMFS1 header in " + str(image))
        f.seek(offset)
        index = f.read(length)
        if len(index) != length:
            raise ValueError("Image truncated during verification")
        return {"bytes": size, "index": hashlib.sha256(index).digest()}


def pair(touchnx, game, profile, romfs, shaders, compact_rom=None, *, part=False):
    sys.path.insert(0, str(touchnx))
    from tools.resource_files import dm_entries
    pins = {"romfs": pin(romfs)}
    files = dm_entries(romfs)
    if compact.TABLE in files:
        if not part or compact_rom:
            raise ValueError("Expected the full romfs.img in the iOS directory")
        pins["compact"] = pins.pop("romfs")
        pins["compact"]["table"] = hashlib.sha256(b"".join(files[compact.TABLE].chunks())).digest()
    if not part and "romfs/eboot.bin" in files:
        raise ValueError("Build rom-part.img with part.py")
    inventories = [files]
    if compact_rom is not None:
        pins["compact"] = pin(compact_rom)
        packed = dm_entries(compact_rom)
        table = compact.checked_table(files, packed)
        pins["compact"]["table"] = hashlib.sha256(table).digest()
        inventories.append(packed)
    for key, name in (("sfo", "sce_sys/param.sfo"), ("art", "sce_sys/pic1.png"),
                      ("shell", "EXEC/WAD/PS4_LE/SHELL.WAD")):
        span = files["romfs/" + name]
        length = 4096 if key == "shell" else span.size
        if span.size < length or length > 16 << 20:
            raise ValueError("Invalid length of " + name)
        with (game / name).open("rb") as src:
            data = src.read(length)
        for inventory in inventories:
            item = inventory["romfs/" + name]
            with item.path.open("rb") as f:
                f.seek(item.offset)
                if len(data) != length or data != f.read(length):
                    raise ValueError("Different game data in " + name)
        pins[key] = hashlib.sha256(data).digest()
    pins.update(shader_pins(touchnx, profile, shaders))
    return pins


def shader_pins(touchnx, profile, shaders):
    sys.path.insert(0, str(touchnx))
    from tools.resource_files import dm_entries
    pins = {"shaders": pin(shaders)}
    graphics = dm_entries(shaders)
    for key, name in SHADERS.items():
        span = graphics["graphics/" + name]
        digest = hashlib.sha256()
        for chunk in span.chunks():
            digest.update(chunk)
        pins[key] = digest.digest()
    meta = json.loads(b"".join(graphics["graphics/guest.json"].chunks()))
    if (meta["target"] not in ("iphoneos", "macosx") or meta["title"] not in ("CUSA01740", "CUSA01623") or not meta["programs"]
            or meta.get("metal") != "4.0" or meta.get("minimum_os") != "26.0" or meta["deferred"]
            or meta["display_sha256"] != pins["display"].hex()
            or meta["sha256"] != pins["library"].hex()):
        raise ValueError("Invalid Metal library in shaders.img")
    table = (profile / "aot/functions.tsv").read_text().splitlines()
    if len(table) < 2 or table[0] != "offset\tsize":
        raise ValueError("Invalid ARM64 function table")
    pins["functions"] = len(table) - 1
    return pins


def bundled_play_pins(touchnx, profile, image, legacy_image=None, *, binding_cache=None, source_dir=None):
    """Prepare signed application PSO and allow only the exact original paired image."""
    from shader_image import image_pins, resources, bundled_seed
    from graphics_integrity import runtime_pins, span_digest
    from pso_seed import MEMBER, LIMIT

    entries=resources(touchnx).dm_entries(image)
    if MEMBER in entries:
        raise ValueError("New Play graphics must not contain a pipeline seed")
    pins=dict(shader_pins(touchnx,profile,image),play=True,**image_pins(touchnx,image))
    from aux_layout import from_entries
    from air_cache import AirCache
    with AirCache.local() as cache:
        pins["aux_layouts"]=from_entries(entries,pins,air_cache=cache)
    from resource_bindings import from_entries as binding_plans
    from shader_image import NATIVE, native_payload
    extra = native_payload(b"".join(entries[NATIVE].chunks()))
    pins["resource_bindings"] = binding_plans(entries, pins, extra, binding_cache)
    pins["graphics_integrity"]=runtime_pins(entries)
    seed=bundled_seed(touchnx,image,pins["shader_id"],source_dir=source_dir)
    import prebake_index
    if prebake_index.MEMBER in entries:
        from pso_rewrites import expand
        seed, predictions = expand(seed, image, entries, pins)
        total = seed.count(b"\nR\t") + seed.count(b"\nC\t")
        print(f"Play PSO rewrites {predictions}, final seed {total} rows", file=sys.stderr)
    pins["bundled_pso"]={"version":1,"bytes":len(seed),"sha256":hashlib.sha256(seed).digest()}
    if legacy_image is not None:
        old=resources(touchnx).dm_entries(legacy_image)
        legacy=image_pins(touchnx,legacy_image)
        if (set(old)!=(set(entries)|{MEMBER}) or MEMBER not in old or
                any(legacy[k]!=pins[k] for k in ("shader_id","seed_fingerprint","native"))):
            raise ValueError("Legacy graphics do not match the seed-free release")
        def full_member_hash(span):
            h=hashlib.sha256()
            for chunk in span.chunks(): h.update(chunk)
            return h.digest()
        if any(old[k].size!=span.size or full_member_hash(old[k])!=full_member_hash(span) for k,span in entries.items()):
            raise ValueError("Legacy graphics differ from the new image beyond the PSO seed")
        pins["legacy_graphics"]={"shaders":pin(legacy_image),
                                 "shader_image_sha256":legacy["shader_image_sha256"],
                                 "seed":span_digest(old[MEMBER],LIMIT)}
    return pins,seed


def check_bundle_suffix(suffix):
    if suffix is not None and (suffix == "part" or not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?", suffix)):
        raise ValueError("Use a 1–32 character lowercase bundle suffix (letters, digits, internal hyphens); part is reserved")
    return suffix


def add_bundle_suffix(parser):
    def suffix_arg(value):
        try:
            return check_bundle_suffix(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(str(exc)) from exc
    parser.add_argument("--bundle-suffix", type=suffix_arg, metavar="SUFFIX",
                        help="Use an isolated test ID such as org.gow3apple.ios.test")


def ipa_name(*, bundle_suffix=None, signed=False):
    suffix = check_bundle_suffix(bundle_suffix)
    stem = Path(IPA).stem
    if suffix:
        kind = "Device" if signed else "Unsigned"
        return f"{stem}-Test-{suffix}-{kind}.ipa"
    return stem + ("-Device" if signed else "") + ".ipa"


def info(part=False, *, play=False, bundle_suffix=None):
    scene = {"UISceneConfigurationName": "Main", "UISceneDelegateClassName": "G3Scene"}
    suffix = check_bundle_suffix(bundle_suffix) or ("part" if part and not play else None)
    return dict(CFBundleExecutable="GOW3", CFBundleIdentifier=BUNDLE + ("." + suffix if suffix else ""), CFBundleName="GOW3",
                CFBundleDisplayName="战神 III 测试" if suffix else "战神 III",
                CFBundlePackageType="APPL", CFBundleInfoDictionaryVersion="6.0",
                CFBundleShortVersionString="0.1.5" if play else "0.1.0",
                CFBundleVersion=("17" if os.getenv("G3_IOS_FIRST_BATTLE_BUILD")=="1" else "28") if play else "1",
                CFBundleDevelopmentRegion="zh_CN",
                CFBundleSupportedPlatforms=["iPhoneOS"],
                **({"LSSupportsGameMode": True, "CADisableMinimumFrameDurationOnPhone": True} if play else {}),
                CFBundleIconFiles=["Icon.png"], UILaunchScreen={}, MinimumOSVersion="26.0",
                UIDeviceFamily=[1, 2], LSRequiresIPhoneOS=True, UIRequiredDeviceCapabilities=["arm64", "metal"],
                UIFileSharingEnabled=True, LSSupportsOpeningDocumentsInPlace=True,
                # SpringBoard chooses the initial scene before UIKit asks the delegates.
                # As in TouchNX, leave portrait on regular phone windows to the runtime.
                UISupportedInterfaceOrientations=["UIInterfaceOrientationLandscapeRight",
                                                  "UIInterfaceOrientationLandscapeLeft"],
                **{"UISupportedInterfaceOrientations~ipad": ["UIInterfaceOrientation" + part for part in
                    ("Portrait", "LandscapeLeft", "LandscapeRight")]},
                UIApplicationSceneManifest={"UIApplicationSupportsMultipleScenes": False,
                    "UISceneConfigurations": {"UIWindowSceneSessionRoleApplication": [scene]}})


def link(sdk, resources, profile, work, touchnx, jobs):
    native = runtime(resources, work, sdk, touchnx, jobs)
    aot = build_objects(profile, resources, work, sdk, jobs)
    frameworks = ("Foundation", "UIKit", "Metal", "MetalKit", "GameController", "AudioToolbox", "UniformTypeIdentifiers",
                  "QuartzCore", "CoreGraphics", "AVFAudio", "MetricKit")
    binary = work / sdk / "linked"
    flags = ["-O2", "-fobjc-arc", "-fblocks", "-I" + str(touchnx / "core/resources")]
    objects = renderer_objects(sdk, work/sdk/"linked-renderer", flags, [HERE/"App.m", *renderer_sources()])
    command = [*compiler(sdk), "-fobjc-arc", "-fblocks", *objects, *native, *aot,
               *(arg for name in frameworks for arg in ("-framework", name)), "-lcompression", "-lz",
               "-Wl,-dead_strip", "-o", binary]
    # A volume change only affects pins; real transitive headers and compiler
    # flags were verified when building each input object.
    inputs = [*native, *aot, *objects]
    key = hashlib.sha256(json.dumps(list(map(str, command))).encode())
    key.update(subprocess.check_output([command[0], "--version"]))
    for path in inputs:
        key.update(hashlib.sha256(path.read_bytes()).digest())
    receipt = binary.with_suffix(".json")
    if binary.is_file() and receipt.is_file():
        cached = json.loads(receipt.read_text())
        if cached["inputs"] == key.hexdigest() and cached["binary"] == hashlib.sha256(binary.read_bytes()).hexdigest():
            return binary
    subprocess.run(command, check=True)
    receipt.write_text(json.dumps(dict(inputs=key.hexdigest(), binary=hashlib.sha256(binary.read_bytes()).hexdigest())))
    return binary


def check_target(binary):
    require_arm64(binary)
    build = subprocess.check_output(["xcrun", "vtool", "-show-build", binary], text=True)
    fields = [line.split() for line in build.splitlines()]
    if ["platform", "IOS"] not in fields or ["minos", "26.0"] not in fields:
        raise ValueError("Expected an iOS 26 device executable")
    imports = subprocess.check_output(["xcrun", "nm", "-u", binary], text=True)
    if any(name in imports for name in ("_dlopen", "_pthread_jit_write_protect_np")):
        raise ValueError("Unexpected dynamic code import")
    if "_dlsym" in imports:
        raise ValueError("Unexpected dynamic lookup in device binary")
    from metal_guard import check_graphics
    check_graphics(binary)


def launcher_art():
    # The short playable volumes omit the opening credits. Use the same
    # local export for full, compact and part builds, including worktrees.
    root = Path(os.environ.get("GOW3_LAUNCHER_ART", Path.home() / "Library/Application Support/GOW3/Launcher"))
    assets = [root / name for name in ("Backdrop.jpg", "Title.png", "Stroke.png")]
    if not all(path.is_file() and path.stat().st_size for path in assets):
        raise ValueError(f"Missing launcher artwork in {root}. See docs/ios-launcher-preview/README.md")
    return assets


def stage_launcher(app, assets):
    target = app / "Launcher"
    target.mkdir()
    for path in assets:
        shutil.copyfile(path, target / path.name)
    revision = subprocess.check_output(["git", "rev-parse", "--short=7", "HEAD"], cwd=REPO, text=True).strip()
    metadata = {"revision": revision, "date": date.today().strftime("%Y.%m.%d"),
                "built": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
    (target / "Build.plist").write_bytes(plistlib.dumps(metadata))


def archive(app, release, *, bundle_suffix=None):
    output = release / ipa_name(bundle_suffix=bundle_suffix)
    temporary = app.parent / output.name
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for path in sorted(app.rglob("*")):
            if path.is_file():
                z.write(path, "Payload/" + path.relative_to(app.parent).as_posix())
    with zipfile.ZipFile(temporary) as z:
        if any(name.lower().endswith((".img", ".dylib", ".prx", ".spv", ".key", ".c")) for name in z.namelist()):
            raise ValueError("Unexpected local input in IPA")
        exe = z.getinfo("Payload/GOW3.app/GOW3")
        if not ((exe.external_attr >> 16) & 0o111) or z.testzip() is not None:
            raise ValueError("Invalid IPA contents or permissions")
    temporary.replace(output)
    print("Verified", output, output.stat().st_size, "bytes")


def publish_companions(release, lite, work):
    """Stage just the shared IPA and shader volume, leaving both game images in place."""
    with tempfile.TemporaryDirectory(dir=work) as temp:
        names = ("shaders.img", IPA)
        for name in names:
            staged = Path(temp) / name
            shutil.copyfile(release / name, staged)
            with staged.open("rb") as copy, (release / name).open("rb") as src:
                if hashlib.file_digest(copy, "sha256").digest() != hashlib.file_digest(src, "sha256").digest():
                    raise ValueError("Incomplete copy of " + name)
        for name in names:
            (Path(temp) / name).replace(lite / name)
            print("Verified", lite / name)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--touchnx", type=Path, required=True)
    p.add_argument("--profile", type=Path)
    p.add_argument("--resources", type=Path, help="Use the exact local prepared recompiler toolchain")
    from paired_profiles import game_versions
    p.add_argument("--game-version", choices=[v.key for v in game_versions()],
                   help="Require this Play revision (default: detect from the prepared profile)")
    p.add_argument("--game", type=Path, help="Use the exact authorized local CUSA01740 game folder")
    p.add_argument("--play-deps", type=Path, help="Native Play dependency tree")
    p.add_argument("--play-shaders", type=Path, help="Verified paired native Play shaders.img")
    p.add_argument("--play-legacy-shaders", type=Path, help="Also accept this exact previously published seeded image")

    p.add_argument("--sdk", choices=["iphoneos"], default="iphoneos")
    p.add_argument("--jobs", type=int, default=3)
    p.add_argument("--compact", action="store_true",
                   help="Pair the existing compact and full volumes with one IPA and publish both sets")
    add_bundle_suffix(p)
    args = p.parse_args()
    if bool(args.play_deps)!=bool(args.play_shaders):
        p.error("Native Play requires --play-deps and --play-shaders together")
    if args.play_deps and (args.compact or not args.profile):
        p.error("Native Play requires the verified --profile; game volumes stay external")
    if args.game_version and not args.play_deps:
        p.error("--game-version requires Native Play")
    if args.play_legacy_shaders and not args.play_shaders:
        p.error("--play-legacy-shaders requires Native Play")
    if args.compact and args.bundle_suffix:
        p.error("--compact shares the unsuffixed IPA; use a separate test build without --compact")
    sdk = args.sdk
    root = args.root.resolve()
    work, release = root / "_ios-arm64-build", root / ("iOS-Play" if args.play_deps else "iOS")
    compact_rom = root / compact.LITE / "romfs.img" if args.compact else None
    if compact_rom is not None and not compact_rom.is_file():
        p.error("Create the compact volume first with packaging/ios/compact.py")
    resources = args.resources or root / "God of War III.app/Contents/Resources"
    game = args.game or root / "GOW3/GOW3"
    profile = args.profile or prepare(root)
    touchnx = args.touchnx.resolve()
    build_app(resources, profile, work, touchnx, game, release, args.jobs,
              compact_rom=compact_rom, sdk=sdk, bundle_suffix=args.bundle_suffix,
              game_version=args.game_version, play_deps=args.play_deps,play_shaders=args.play_shaders,play_legacy_shaders=args.play_legacy_shaders)


def build_app(resources, profile, work, touchnx, game, release, jobs, *, compact_rom=None,
              sdk="iphoneos", part=None, preview=False, play_deps=None, bundle_suffix=None, play_shaders=None, play_legacy_shaders=None, game_version=None):
    if os.getenv("G3_IOS_FIRST_BATTLE_BUILD")=="1" and (not play_deps or sdk!="iphoneos" or bundle_suffix not in (None,"battle-replay")):
        raise ValueError("First-battle diagnostics require a dedicated iOS play build")
    if compact_rom is not None and bundle_suffix is not None:
        raise ValueError("Only the unsuffixed build can be shared across compact and full volumes")
    app_info = info(bool(part), play=bool(play_deps), bundle_suffix=bundle_suffix)
    configure(work)
    play_release=bool(play_deps and sdk=="iphoneos" and not preview and os.getenv("G3_IOS_FIRST_BATTLE_BUILD")!="1")
    artwork = launcher_art() if play_release else None
    if play_deps:
        import play
        from paired_profiles import build_version
        version = build_version(profile, game, game_version)
        from shader_image import has_legacy_seed
        shaders = release / "shaders.img"
        source = play_shaders or (part.with_name("shaders.img") if part else shaders)
        if source.is_file() and has_legacy_seed(touchnx,source):
            play_legacy_shaders=play_legacy_shaders or source
            if source.resolve()==shaders.resolve():
                shaders=release/"shaders-seedless.img" # retain the original, never strip it in place
        play.prepare_shaders(work, touchnx, jobs, source, shaders, prebuilt=play_shaders is not None)
        binary = play.link(sdk, resources, profile, work, touchnx, jobs, play_deps, shaders)
    else:
        binary = link(sdk, resources, profile, work, touchnx, jobs)
    check_target(binary)
    if play_deps:
        from paired_profiles import verify_symbols
        verify_symbols(binary,play_release)
    validate_writes((profile / "boot-linked.bin").read_bytes(), profile / "patches.bin")
    rom = part if part else release / "romfs.img"
    if play_deps:
        # Only the static program and Metal libraries belong to this build.
        # The game volume is interchangeable, including repacked test images.
        # Prebuilt libraries predate embedded compiler records. Only import
        # their own cache, never the independently numbered supplement.
        base = game.parent.parent if game.parts[-2:] == ("GOW3", "GOW3") else work.parent
        cache = Path(os.environ.get("GOW3_IOS_BINDING_CACHE", base / "GOW3-Data/User/cache/CUSA01740"))
        if "GOW3_IOS_BINDING_CACHE" in os.environ and not cache.is_dir():
            raise ValueError("Missing GOW3_IOS_BINDING_CACHE")
        pins,seed=bundled_play_pins(touchnx,profile,shaders,play_legacy_shaders,
                                    binding_cache=cache,source_dir=source.parent)
    else:
        pins = pair(touchnx, game, profile, rom, rom.with_name("shaders.img"), compact_rom, part=bool(part))
        from aux_layout import from_entries
        from tools.resource_files import dm_entries
        pins["aux_layouts"] = from_entries(dm_entries(rom.with_name("shaders.img")), pins)
        if part:
            pins.update(part=True, preview=preview)
    if play_release:
        pins["internal_profiles"]=version.manifest
    with tempfile.TemporaryDirectory(dir=work / sdk) as staging:
        app = Path(staging) / "GOW3.app"
        (app / "Game").mkdir(parents=True)
        (app / "Licenses").mkdir()
        if artwork:
            stage_launcher(app, artwork)
        if play_deps:
            shutil.copyfile(HERE / "third_party/nxnative/dm/gfx/msl/fgwarp.LICENSE", app / "Licenses/fgwarp.txt")
            shutil.copytree(HERE / "Settings.bundle", app / "Settings.bundle")
        for name in GAME_DATA:
            shutil.copyfile(profile / name, app / "Game" / name)
        if play_deps:
            (app / "Game/pso_manifest.tsv").write_bytes(seed)
        (app / "Game/Pair.plist").write_bytes(plistlib.dumps(pins, fmt=plistlib.FMT_BINARY))
        (app / "Info.plist").write_bytes(plistlib.dumps(app_info, fmt=plistlib.FMT_BINARY))
        shutil.copyfile(game / "sce_sys/icon0.png", app / "Icon.png")
        for name in ("Zycore-LICENSE", "Zydis-LICENSE", "bloodborne-recomp-LICENSE", "gow3-LICENSE"):
            shutil.copyfile(resources / "Licenses" / name, app / "Licenses" / name)
        shutil.copyfile(HERE / "third_party/nxnative/LICENSE", app / "Licenses/nxnative-metal.txt")
        shutil.copyfile(HERE / "third_party/ps4-native-mac/LICENSE", app / "Licenses/ps4-native-mac.txt")
        shutil.copyfile(touchnx / "licenses/nxnative.txt", app / "Licenses/nxnative.txt")
        shutil.copyfile(atrac_root() / "LICENSE", app / "Licenses/LibAtrac9-LICENSE")
        if play_deps:
            for license_file in play.licenses(play_deps):
                shutil.copyfile(license_file, app / "Licenses" / (license_file.parent.name + "-" + license_file.name))
        shutil.copyfile(binary, app / "GOW3")
        (app / "GOW3").chmod(0o755)
        # Do not select a development team or install a profile on the user's behalf.
        if subprocess.run(["codesign", "-d", app / "GOW3"], capture_output=True).returncode == 0:
            subprocess.run(["codesign", "--remove-signature", app / "GOW3"], check=True)
        check_target(app / "GOW3")
        if play_deps:
            play.graphics_filename_alias(shaders,pins)
        archive(app, release, bundle_suffix=bundle_suffix)
    if compact_rom is not None:
        publish_companions(release, compact_rom.parent, work)
    return pins


if __name__ == "__main__":
    main()
