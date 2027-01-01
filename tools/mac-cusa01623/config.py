# SPDX-License-Identifier: GPL-2.0-or-later
"""Paths shared by prepare.py and build.py. Everything comes from the environment."""
import os, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BUILD = Path(os.environ.get("GOW3_BUILD", Path.home() / "GOW3-Build")).expanduser()
TOUCHNX = HERE / "touchnx"
WORK = BUILD / "_ios-arm64-build"
OUT = BUILD / "out"


def need(name, what):
    value = os.environ.get(name)
    path = Path(value).expanduser() if value else None
    if path is None or not path.exists():
        sys.exit(f"Set {name} to {what}" + (f" (not found: {path})" if path else ""))
    return path.resolve()


def setup():
    if " " in str(BUILD):
        sys.exit("GOW3_BUILD must not contain spaces: FFmpeg's build does not accept them")
    sys.path[:0] = [str(TOUCHNX), *(str(REPO / p) for p in (
        "packaging/ios", "packaging/macos/launcher", "packaging/macos/native", "scripts"))]
    os.environ.update(PATH=str(BUILD / "deps/cross-cli") + ":" + os.environ["PATH"],
                      G3_TITLE_ID="CUSA01623", G3_AOT_HALF_PARTICLES="0")
    WORK.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(exist_ok=True)
