#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the real Play Metal 4 renderer objects, without launching the game."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


def check(work, ffplay, root):
    product = work / "macosx"
    # Link the exact product objects; the harness replaces only its app shell.
    link_map = (product / "play-test.map").read_bytes()
    objects_section = link_map.split(b"# Object files:\n", 1)[1].split(b"# Sections:", 1)[0]
    lines = objects_section.decode()
    objects = [m.group(1) for line in lines.splitlines()
               if (m := re.fullmatch(r"\[\s*\d+] (/.+\.o)", line))]
    entry = str(product / "play-renderer/ios_play.m.o")
    if objects.count(entry) != 1 or str(product / "play-renderer/Screen.m.o") not in objects:
        raise ValueError("Expected the actual linked Play app and renderer")
    objects.remove(entry)
    if not all(Path(v).is_relative_to(product) and Path(v).is_file() for v in objects):
        raise ValueError("Missing or foreign build object")
    frameworks = ("Foundation Metal MetalKit MetalFX GameController CoreHaptics AudioToolbox "
                  "QuartzCore CoreGraphics IOSurface CoreVideo CoreFoundation CoreMedia AppKit IOKit").split()
    with tempfile.TemporaryDirectory(prefix="g3-native-job-epoch-") as directory:
        binary = Path(directory) / "job-epoch"
        subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-macos26.0",
                        "-Wall", "-Wextra", "-Werror", "-fobjc-arc", "-fblocks", "-DGOW3_IOS_PLAY=1",
                        "-I", root / "packaging/ios", root / "tests/ios_job_epoch.m",
                        *objects, *(ffplay / "lib" / f"lib{name}.a" for name in ("avcodec", "swscale", "avutil")),
                        *(arg for name in frameworks for arg in ("-framework", name)),
                        "-lc++", "-lcompression", "-lz", "-Wl,-dead_strip", "-o", binary],
                       check=True, timeout=90)
        subprocess.run([binary], check=True, timeout=45)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("ffplay", type=Path)
    args = parser.parse_args()
    check(args.work.resolve(), args.ffplay.resolve(), Path(__file__).resolve().parents[1])
