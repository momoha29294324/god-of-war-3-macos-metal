#!/usr/bin/env python3
"""Pair the iPhone Metal library with the verified WAD and pipeline indices."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from images import ROOT, pack_image
sys.path.insert(0, str(ROOT / "packaging/macos/native"))
import shader_catalog


def checked_files(game, cache, work):
    out = work / "shaders"
    manifest = json.loads((out / "guest.json").read_text())
    if (manifest["target"] not in ("iphoneos", "macosx") or manifest["title"] not in ("CUSA01740", "CUSA01623")
            or manifest.get("minimum_os") != "26.0" or manifest.get("metal") != "4.0"
            or manifest["deferred"] or not manifest["programs"]
            or hashlib.sha256((out / "display.metallib").read_bytes()).hexdigest() != manifest["display_sha256"]
            or hashlib.sha256((out / "guest.metallib").read_bytes()).hexdigest() != manifest["sha256"]):
        raise ValueError("Wrong target or corrupt Metal library")
    for name in ("guest.metallib", "guest.json", "display.metallib"):
        yield "graphics/" + name, out / name
    index = cache / "AssetIndex"
    if not (index / "catalog.json").is_file():
        raise ValueError("Prepare the WAD index in the Mac launcher first")
    report = shader_catalog.build(game, index)
    if not report["programs"]:
        raise ValueError("Empty WAD shader index")
    for name in ("catalog.json", "programs.tsv"):
        yield "graphics/AssetIndex/" + name, index / name
    catalog = ROOT / "packaging/macos/launcher/ShaderCatalog"
    source = json.loads((catalog / "manifest.json").read_text())
    programs = {}
    for line in (index / "programs.tsv").read_text().splitlines():
        key, _, _, _, sha, _ = line.split("\t")
        programs[key] = sha
    fingerprints = (catalog / "binary-fingerprints.tsv").read_text().splitlines()
    for line in fingerprints:
        recipe, _, sha = line.split("\t")
        if programs.get(recipe.split("_")[0]) != sha:
            raise ValueError("Recipe does not match these game assets: " + recipe)
    if len(fingerprints) != source["shader_recipes"]:
        raise ValueError("Incomplete shader descriptions")
    for name, expected in source["files"].items():
        path = catalog / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("Corrupt pipeline description: " + name)
        yield "graphics/ShaderCatalog/" + name, path
    yield "graphics/ShaderCatalog/manifest.json", catalog / "manifest.json"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("game", "cache", "work", "out", "touchnx"):
        parser.add_argument("--" + arg, type=Path, required=True)
    args = parser.parse_args()
    pack_image(args.touchnx, args.out / "shaders.img", args.work / "images",
               checked_files(args.game, args.cache, args.work))
