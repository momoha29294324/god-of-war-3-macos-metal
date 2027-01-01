# SPDX-License-Identifier: GPL-2.0-or-later
"""Link the native GNM to Metal 4 renderer for the mobile game."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from shader_image import graphics_filename, has_legacy_seed, image_pins, pack, resources as image_resources
from supplement import compile_extra
from play_deps import shader_libraries

from metal_guard import check_graphics
from aot import HERE, build_objects
from native import REPO, compiler, eop_probe_flags, renderer_objects, renderer_sources, runtime


def prepare_shaders(work, touchnx, jobs, source, output, *, prebuilt=False):
    """Produce the same external image for iPhone and Apple Silicon replay."""
    cache = os.environ.get("GOW3_IOS_SHADER_CACHE")
    prebake = os.environ.get("GOW3_IOS_PREBAKE")
    manifest = os.environ.get("GOW3_IOS_SHADER_REQUIREMENTS")
    requirements = Path(manifest) if manifest and prebake else None
    if prebake and not prebuilt and not cache:
        return pack(touchnx, source, None, output, prebake=Path(prebake), requirements=requirements)
    if prebuilt or not cache:
        # A verified combined release is sufficient for app-only rebuilds.
        pins = image_pins(touchnx, source)
        if has_legacy_seed(touchnx, source):
            return pack(touchnx, source, None, output)
        if output.resolve() != source.resolve():
            if not output.is_symlink() and output.is_file() and output.stat().st_size == source.stat().st_size:
                with output.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").digest() == pins["shader_image_sha256"]:
                        print(f"Verified existing shaders.img [{pins['seed_fingerprint'][:6]}] {output}", flush=True)
                        return pins
            output.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
                stage = Path(tmp) / "shaders.img"
                shutil.copyfile(source, stage)
                if image_pins(touchnx, stage) != pins:
                    raise ValueError("Source shaders.img changed during copy")
                stage.replace(output)
        print(f"Reused shaders.img [{pins['seed_fingerprint'][:6]}] {output}", flush=True)
        return pins
    meta = image_resources(touchnx).dm_entries(source)["graphics/guest.json"]
    known = {p["sha256"]: p["function"] for p in json.loads(b"".join(meta.chunks()))["programs"]}
    native = compile_extra(work, "iphoneos", jobs, cache, known)
    return pack(touchnx, source, native, output, prebake=Path(prebake) if prebake else None,
                requirements=requirements)


def graphics_filename_alias(image, pins):
    """Require a numbered Play image without duplicating its storage."""
    alias = image.with_name(graphics_filename(pins.get("seed_fingerprint")))
    if image.is_symlink() or not image.is_file():
        raise ValueError(f"Missing or unsafe graphics image: {image}")
    try:
        os.link(image, alias, follow_symlinks=False)
    except FileExistsError:
        # Older packages can share the short label. Never replace one.
        if alias.is_symlink() or not alias.is_file():
            raise
        if not alias.samefile(image):
            with alias.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").digest() != pins["shader_image_sha256"]:
                    raise FileExistsError(f"Different graphics image at {alias}. Use a new output directory.")
    print(f"Graphics package: {alias}", flush=True)
    return alias


def build_host_library(sdk, out, source, *, precise=()):
    # Host presentation code travels with the app, independent of shaders.img.
    from shader_recipe import TRIPLES
    library = out / (source.stem + ".metallib")
    metal = ["xcrun", "--sdk", sdk, "metal", "-target", TRIPLES[sdk], "-std=metal4.0"]
    if not precise:
        subprocess.run([*metal, source, "-o", library], check=True)
    else:
        # Keep fast math on existing compute kernels. The post shaders
        # need the original rounding at every multiply and add.
        kernels = out / (source.stem + ".air")
        subprocess.run([*metal, "-c", source, "-o", kernels], check=True)
        post = []
        for shader in precise:
            post.append(out / (shader.stem + ".air"))
            subprocess.run([*metal, "-fno-fast-math", "-ffp-contract=off", "-c", shader, "-o", post[-1]], check=True)
        subprocess.run(["xcrun", "--sdk", sdk, "metallib", kernels, *post, "-o", library], check=True)
    return library


def link(sdk, resources, profile, work, touchnx, jobs, deps, shaders=None, *, internal_proof=False,
         raster_metrics=False, train_aot=False):
    device = sdk == "iphoneos"
    ff = deps / ("ff-" + sdk) / "dist"
    if not (ff / "lib/libavcodec.a").is_file():
        raise ValueError("Prepare the video decoder with play_deps.py first")
    if not shaders:
        raise ValueError("Play builds require a combined shaders.img")
    pins = image_pins(touchnx, shaders)
    # Both Play hosts share the live camera bindings. Fixed diagnostic
    # executables keep their original, separately identified AOT inputs.
    adaptive = not internal_proof and os.getenv("G3_IOS_FIRST_BATTLE_BUILD")!="1"
    aspect_base = profile if adaptive else None
    native = runtime(resources, work, sdk, touchnx, jobs, playback=ff,internal_proof=internal_proof,
                     adaptive=adaptive)
    aot = build_objects(profile, resources, work, sdk, jobs, play=True, internal_proof=internal_proof,
                        aspect_base=aspect_base, train_aot=train_aot)
    frameworks = ["Foundation", "Metal", "MetalKit", "MetalFX", "GameController", "CoreHaptics", "AudioToolbox",
                  "QuartzCore", "CoreGraphics", "IOSurface", "CoreVideo", "CoreFoundation", "CoreMedia"]
    frameworks += ["UIKit", "UniformTypeIdentifiers", "AVFAudio", "MetricKit"] if device else ["AppKit", "IOKit"]
    binary = work / sdk / ("play-linked" if device else "play-test")
    link_map = binary.with_suffix(".map")
    sources = [*renderer_sources(), *([HERE / "App.m", HERE / "TouchPad.m"] if device else [REPO / "tests/ios_play.m"])]
    flags = ["-O2", "-DGOW3_IOS_PLAY=1", "-DG3_NATIVE_NX_TIMING=1", "-fobjc-arc", "-fblocks", "-I" + str(HERE),
             "-I" + str(touchnx / "core/resources"), *eop_probe_flags(sdk)]
    if adaptive:
        flags.append("-DG3_PLAY_ASPECT=1")
        sources.append(HERE / "TextureCapture.m")
    if train_aot:
        flags.append("-DG3_TRAIN_AOT=1")
    if internal_proof:
        flags.append("-DG3_INTERNAL_540_LOCAL_PROOF=1")
    if raster_metrics:
        flags.append("-DG3_INTERNAL_RASTER_METRICS=1")
    if device and os.getenv("G3_IOS_FIRST_BATTLE_BUILD")=="1":
        flags.append("-DG3_IOS_FIRST_BATTLE=1")
    libraries = shader_libraries(deps, sdk)
    if not all(path.is_file() for path in libraries):
        raise ValueError("Prepare the pinned GCN and SPIRV-Cross libraries with play_deps.py first")
    live_flags = ["-std=c++23", "-O2", "-DGOW3_IOS_PLAY=1", "-I" + str(deps/"ps4-native-mac/3rdparty/gcn-recompiler/include"),
                  "-I" + str(deps/"spirv-cross")]
    live_objects = renderer_objects(sdk, work/sdk/"play-renderer", live_flags,
                                    [HERE/"LiveShader.cpp", HERE/"ComputeShader.cpp"])
    # Invalidate serialized translations on translator changes, not unrelated app relinks.
    translator = hashlib.sha256()
    for path in [live_objects[0], *libraries]:
        with Path(path).open("rb") as stream:
            translator.update(hashlib.file_digest(stream, "sha256").digest())
    # G3_TRANSLATOR_ID keeps translations already on this Mac. Only valid when the
    # translator's output did not change, for example after a cache size change.
    kept = os.environ.get("G3_TRANSLATOR_ID", "")
    if kept and not re.fullmatch("[0-9a-f]{64}", kept):
        raise ValueError("G3_TRANSLATOR_ID must be a SHA-256")
    flags.append(f'-DG3_TRANSLATOR_ID="{kept or translator.hexdigest()}"')
    objects = renderer_objects(sdk, work/sdk/"play-renderer", flags, sources) + live_objects
    command = [*compiler(sdk), "-fobjc-arc", "-fblocks", *objects, *native, *aot, *libraries,
                    *(ff / "lib" / ("lib" + n + ".a")
                                                for n in ("avcodec", "swscale", "avutil")),
                    *(arg for name in frameworks for arg in ("-framework", name)),
                    "-lc++", "-lcompression", "-lz", "-Wl,-dead_strip", "-Xlinker", "-map", "-Xlinker", link_map, "-o", binary]
    if train_aot:
        command.append("-fprofile-generate")
    if adaptive:
        flow = build_host_library(sdk, work / sdk, HERE / "third_party/nxnative/dm/gfx/msl/fgwarp.metal")
        depth = build_host_library(sdk, work / sdk, HERE / "DepthOnly.metal",
                                   precise=(HERE / "DirectDepth.metal", HERE / "GradeFetch.metal", HERE / "Exposure.metal"))
        for section, lib in (("__g3flow", flow), ("__g3depth", depth)):
            command += ["-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", section,
                        "-Xlinker", lib]
    if device:
        command += ["-Wl,-no_adhoc_codesign"]
    subprocess.run(command, check=True)
    check_graphics(binary, link_map)
    proof_store = os.environ.get("G3_INCREMENTAL_COVERAGE_STORE")
    if (proof_store and device and adaptive and
            not internal_proof and not raster_metrics and os.getenv("G3_IOS_FIRST_BATTLE_BUILD") != "1"):
        from incremental_coverage import attest_link
        attest_link(proof_store, binary, [*objects, *native, *aot, *libraries, flow, depth,
                    *(ff / "lib" / ("lib" + n + ".a") for n in ("avcodec", "swscale", "avutil"))], frameworks)
    # Keep the build receipt local. Guest shaders remain external.
    (work/sdk/"shader-image.json").write_text(json.dumps(dict(
        binary=hashlib.sha256(binary.read_bytes()).hexdigest(),
        image=str(shaders.resolve()), touchnx=str(touchnx.resolve()),
        sha256=pins["shader_image_sha256"].hex(), shader_id=pins["shader_id"],
        seed_fingerprint=pins["seed_fingerprint"]), sort_keys=True) + "\n")
    return binary


def licenses(deps):
    gcn = deps / "ps4-native-mac/3rdparty/gcn-recompiler"
    return [deps / "ffmpeg/COPYING.LGPLv2.1", gcn / "LICENSE", deps / "spirv-cross/LICENSE",
            *(gcn / "externals" / path for path in ("boost/LICENSE_1_0.txt", "fmt/LICENSE",
                                                    "magic_enum/LICENSE", "sirit/LICENSE.txt")),
            gcn / "externals/sirit/externals/SPIRV-Headers/LICENSE",
            *sorted((deps/"spirv-cross/LICENSES").glob("*.txt"))]
