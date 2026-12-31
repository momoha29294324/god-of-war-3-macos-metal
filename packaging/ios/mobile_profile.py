#!/usr/bin/env python3
"""Generate a fixed 720p/60 mobile profile without changing the Mac launcher."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys

from aot import SUPPORTED, configure
from community import Commands, generate_profile, seal, valid_cache, validate_dump
from session import plan


def prepare(root, resources=None, *, scan=False):
    work = root / "_ios-arm64-build"
    configure(work)
    game = root / "GOW3/GOW3"
    resources = resources or root / "God of War III.app/Contents/Resources"
    manifest = json.loads((resources / "build-manifest.json").read_text())
    recipe = manifest["preparation_recipe"]
    verified = validate_dump(resources, game)
    # CUSA01623 : version principale ; CUSA01740 : version régionale.
    title = verified["title_id"]
    executable = {SUPPORTED["title_id"]: SUPPORTED["files"]["eboot.bin"], **SUPPORTED["regional_executables"]}.get(title)
    if verified["files"]["eboot.bin"] != executable:
        raise ValueError("The mobile build needs CUSA01623 or CUSA01740")
    base = root / "GOW3-Data/Prepared" / recipe / executable[:16] / "Base"
    selection = plan("720", "native", "60", live=False)
    output = work / "profiles" / recipe / selection["profile"]
    if valid_cache(output, recipe):
        return output
    env = dict(os.environ, BB_JIT="0", GOW3_AOT_INCLUDE_STUBS="1", GOW3_AOT_GUARDED_TABLES="1")
    commands = Commands(env)
    try:
        if not valid_cache(base, recipe):
            if not scan:
                raise ValueError("Prepare the game in the Mac launcher first")
            base.mkdir(parents=True, exist_ok=True)
            with (base / "preparation.log").open("w") as log:
                commands.run([sys.executable, "-B", resources / "Runtime/packaging/macos/native/prepare_game.py",
                              game, "--out", base, "--tools", resources / "Recompiler/bin", "--scan-only"], log=log)
            seal(base, ["boot-linked.bin", "analysis.json", "link.json", "content.bin",
                        "aot/functions.tsv", "aot/offsets.txt"], {"recipe": recipe})
        metadata = generate_profile(resources, game, base, output, selection, commands)
    finally:
        commands.cancel()
    from patches import compile_patches, eboot_image, eboot_segments, game_profile_for, patch_requirements, write_patches
    from link_modules import module
    from native_launch import validate_writes
    original = module(game / "eboot.bin")["elf"]
    xml = resources / "Runtime/patches/God_of_War_III_Remastered.xml"
    version = game_profile_for(game)[2]
    writes = compile_patches(xml, metadata["patches"], version, eboot_segments(original), eboot_image(original))
    write_patches(output, writes)
    validate_writes((output / "boot-linked.bin").read_bytes(), output / "patches.bin")
    dmem, _ = patch_requirements(xml, metadata["patches"], version)
    if dmem != 7104 or metadata["input"] != [1280, 720] or metadata["engine"] != 60:
        raise ValueError("Unexpected 720p guest memory or timing requirements")
    shutil.copyfile(base / "content.bin", output / "content.bin")
    metadata.update(title_id=title, dmem_mb=dmem, preparation_recipe=recipe)
    (output / "profile.json").write_text(json.dumps(metadata, indent=2))
    inputs = ["profile.json", "boot-linked.bin", "content.bin", "patches.bin", "analysis.json",
              "aot/functions.tsv", "aot-patches.json", "native-inputs.json"]
    inputs += [p.relative_to(output).as_posix() for p in sorted((output / "aot").glob("recomp*.c"))]
    seal(output, inputs, {"recipe": recipe})
    return output


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, required=True)
    print(prepare(cli.parse_args().root.resolve()))
