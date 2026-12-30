#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Prepare the pinned, local dependencies used by part.py --play on Apple Silicon."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile

from aot import SDKS, tool

CODELOAD = "https://codeload.github.com/"
SOURCES = {
    # PS4Recomp shader library and its exact SPIRV-Cross gitlink. No other
    # components of ps4-native-mac are built into the player.
    "ps4-native-mac": (CODELOAD + "manjarqo/ps4-native-mac/tar.gz/40062a1a9fb4dfa06d14e2a4447f8800ec963181",
                       "eda664360485496a7b71f8f579b3d54034d7fa9e880fec02a934c685220bebe9"),
    "spirv-cross": (CODELOAD + "KhronosGroup/SPIRV-Cross/tar.gz/aa217aeb6c9f0ace7a0ab233b28807edf45eb165",
                    "b99db6ee6182dbeb102257e755bf6d4978c23dcfd3329033304779279bc27212"),
    "ffmpeg": (CODELOAD + "FFmpeg/FFmpeg/tar.gz/refs/tags/n7.1.2",
               "8cb1bb8cfa9aeae13279b4da42ae8307ae6777456d4270f2e603c95aa08ca8ef"),
}


def unpack(root, name):
    url, expected = SOURCES[name]
    archive = root / (name + ".tar")
    dest = root / name
    with tempfile.TemporaryDirectory(dir=root) as stage:
        src = archive if archive.is_file() else Path(stage) / archive.name
        if src != archive:
            subprocess.run(["curl", "-fsSL", "--retry", "3", url, "-o", src], check=True)
        with src.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"SHA-256 mismatch for {archive.name}")
        if src != archive:
            src.rename(archive)
        if dest.exists():
            stamp = dest / ".gow3-source"
            if not stamp.is_file() or stamp.read_text() != expected:
                raise ValueError(f"Unrecognized dependency directory {dest}. Use a new --deps directory.")
            return
        temp = Path(stage) / name
        temp.mkdir()
        subprocess.run(["tar", "-xf", archive, "-C", temp, "--strip-components", "1"], check=True)
        (temp / ".gow3-source").write_text(expected)
        temp.rename(dest)


def ffmpeg(root, sdk, jobs):
    build = root / ("ff-" + sdk)
    install = build / "dist"
    build.mkdir(exist_ok=True)
    clang = tool(sdk, "-f", "clang")
    sysroot = tool(sdk, "--show-sdk-path")
    target = "-target " + SDKS[sdk]
    cmd = [str(root / "ffmpeg/configure"), "--prefix=" + str(install), "--arch=arm64",
           "--target-os=darwin", "--enable-cross-compile", "--cc=" + clang, "--sysroot=" + sysroot,
           "--extra-cflags=" + target, "--extra-ldflags=" + target,
           "--as=" + clang + " " + target + " -isysroot " + sysroot,
           "--disable-everything", "--disable-autodetect", "--disable-network",
           "--disable-programs", "--disable-doc", "--disable-debug", "--disable-shared",
           "--enable-static", "--disable-avfilter", "--disable-avdevice", "--disable-avformat",
           "--disable-swresample", "--enable-avcodec", "--enable-swscale", "--enable-decoder=h264,png",
           "--enable-encoder=png", "--enable-parser=h264", "--enable-zlib", "--disable-videotoolbox",
           "--disable-audiotoolbox", "--disable-iconv", "--disable-symver"]
    stamp = build / ".gow3-ffmpeg"
    recipe = "\n".join([*cmd, SOURCES["ffmpeg"][1], subprocess.check_output([clang, "--version"], text=True)])
    if not stamp.is_file() or stamp.read_text() != recipe:
        subprocess.run(cmd, cwd=build, check=True)
        stamp.write_text(recipe)
    subprocess.run(["make", "-j", str(jobs), "install"], cwd=build, check=True)


def shader_libraries(root, sdk):
    out = root / ("shaders-" + sdk)
    return [out / "gcn/libgcn_recompiler.a",
            *(out / "cross" / ("libspirv-cross-" + name + ".a") for name in ("msl", "glsl", "core"))]


def live_shaders(root, sdk, jobs):
    for name in ("ps4-native-mac", "spirv-cross"):
        unpack(root, name)
    flags = ["-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release", "-DCMAKE_OSX_ARCHITECTURES=arm64",
             "-DCMAKE_OSX_DEPLOYMENT_TARGET=26.0", "-DCMAKE_OSX_SYSROOT=" + tool(sdk, "--show-sdk-path")]
    if sdk == "iphoneos":
        flags.append("-DCMAKE_SYSTEM_NAME=iOS")
    out = root / ("shaders-" + sdk)
    for name, folder, target, options in (
        ("gcn", "ps4-native-mac/3rdparty/gcn-recompiler", "gcn_recompiler",
         ["-DGCN_BUILD_MSL=OFF", "-DGCN_BUILD_TOOLS=OFF"]),
        ("cross", "spirv-cross", "spirv-cross-msl",
         ["-DSPIRV_CROSS_CLI=OFF", "-DSPIRV_CROSS_ENABLE_TESTS=OFF"]),
    ):
        subprocess.run(["cmake", "-S", root/folder, "-B", out/name, *flags, *options], check=True)
        subprocess.run(["cmake", "--build", out/name, "--target", target, "-j", str(jobs)], check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--deps", type=Path, required=True)
    p.add_argument("--host", action="store_true", help="Also prepare the Mac replay target")
    p.add_argument("--jobs", type=int, default=3)
    args = p.parse_args()
    root = args.deps.resolve()
    if args.jobs < 1 or any(c.isspace() for c in str(root)):
        p.error("Use a positive job count and a dependency path without spaces for FFmpeg")
    root.mkdir(parents=True, exist_ok=True)
    unpack(root, "ffmpeg")
    ffmpeg(root, "iphoneos", args.jobs)
    live_shaders(root, "iphoneos", args.jobs)
    if args.host:
        ffmpeg(root, "macosx", args.jobs)
        live_shaders(root, "macosx", args.jobs)
    print("Prepared", root)


if __name__ == "__main__":
    main()
