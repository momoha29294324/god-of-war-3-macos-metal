#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""build.py [shaders] [link]: both by default. 'link' alone is enough after a code change."""
import json, plistlib, shutil, sys
import config

cache = config.need("GOW3_SHADER_CACHE", "User/cache/CUSA01623, written by the 0.4.22 release while you play")
config.setup()
import aot, build, graphics, play, shader_image, shaders, supplement

work, out, tn = config.WORK, config.OUT, config.TOUCHNX
steps = sys.argv[1:] or ["shaders", "link"]
aot.configure(work)
game = (config.BUILD / "GOW3/GOW3").resolve()
resources = work / "toolchain"
recipe = json.loads((resources / "build-manifest.json").read_text())["preparation_recipe"]
profile = work / "profiles" / recipe / "1280x720-60"
base, image = work / "base/shaders.img", out / "shaders.img"
if "shaders" in steps:
    shaders.compile_library(cache, work, 8, "iphoneos")
    known = {p["sha256"]: p["function"] for p in json.loads((work / "shaders/guest.json").read_text())["programs"]}
    native = supplement.compile_extra(work, "iphoneos", 8, str(cache), known)
    graphics.pack_image(tn, base, work / "images", graphics.checked_files(game, cache, work))
    shader_image.pack(tn, base, native, image)
if "link" in steps:
    binary = play.link("macosx", resources, profile, work, tn, 6, config.BUILD / "deps", image)
    pins, seed = build.bundled_play_pins(tn, profile, image, None, binding_cache=cache, source_dir=out)
    data = out / "Game"
    data.mkdir(exist_ok=True)
    for name in build.GAME_DATA:
        shutil.copyfile(profile / name, data / name)
    (data / "pso_manifest.tsv").write_bytes(seed)
    (data / "Pair.plist").write_bytes(plistlib.dumps(pins, fmt=plistlib.FMT_BINARY))
    shutil.copy2(binary, out / "play-test")
    print("built:", out / "play-test")
