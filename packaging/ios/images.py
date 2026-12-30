#!/usr/bin/env python3
"""Build local iOS data volumes with TouchNX's DMROMFS1 writer."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "packaging/macos/launcher"))
sys.path.insert(0, str(ROOT / "scripts"))
from community import validate_dump
from build_community import SUPPORTED


def game_files(game):
    """app0 is the romfs/ volume. Never package the system licence files."""
    for folder in ("EXEC", "ENGLISH", "JAPANESE", "sce_sys"):
        if (game / folder).is_symlink():
            raise ValueError(f"Refusing symlink {game / folder}")
        if folder == "sce_sys":
            continue
        for path in sorted((game / folder).rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Refusing symlink {path}")
            if path.is_file() and not any(p.startswith(".") for p in path.relative_to(game).parts):
                yield "romfs/" + path.relative_to(game).as_posix(), path
    for name in ("param.sfo", "icon0.png", "pic0.png", "pic1.png"):
        path = game / "sce_sys" / name
        if path.is_symlink():
            raise ValueError(f"Refusing symlink {path}")
        if not path.is_file():
            raise ValueError(f"Missing metadata or artwork {path}")
        yield "romfs/sce_sys/" + name, path


def pack_image(touchnx, output, work, files):
    if not (touchnx / "tools/resource_files.py").is_file():
        raise ValueError("Expected a TouchNX checkout containing tools/resource_files.py")
    sys.path.insert(0, str(touchnx.resolve()))
    from tools import dmromfs, resource_files
    entries = {}
    for name, path in files:
        if name in entries or not resource_files.safe(name) or path.is_symlink():
            raise ValueError("Unsafe or duplicate image path: " + name)
        entries[name] = resource_files.Span(path)
    size = sum(span.size for span in entries.values())
    print(f"{output.name}: {len(entries)} files, {size:,} payload bytes", flush=True)
    # Keep the source paths and the packer's reuse stamp out of the release folder.
    work.mkdir(parents=True, exist_ok=True)
    stamp = work / (output.name + ".inputs.json")
    if output.is_file() and stamp.is_file():
        old = json.loads(stamp.read_text())
        if old.get("image") == dmromfs.file_identity(output) and old.get("inputs") == {
                name: span.identity() for name, span in entries.items()}:
            print("Reused", output, flush=True)
            return
    staged = work / output.name
    if staged.resolve() == output.resolve():
        raise ValueError("Choose separate release and working directories")
    resource_files.pack(staged, entries)
    inventory = resource_files.dm_entries(staged)
    if ({k: v.size for k, v in inventory.items()} != {k: v.size for k, v in entries.items()}):
        raise ValueError("Image inventory differs from source")
    output.parent.mkdir(parents=True, exist_ok=True)
    staged.replace(output)
    metadata = json.loads(stamp.read_text())
    metadata["image"] = dmromfs.file_identity(output)
    stamp.write_text(json.dumps(metadata))
    print(f"Verified {output} ({output.stat().st_size:,} bytes)", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("game", "resources", "touchnx", "out", "work"):
        p.add_argument("--" + arg, type=Path, required=True)
    a = p.parse_args()
    verified = validate_dump(a.resources, a.game)
    if (verified["title_id"] != "CUSA01740" or
            verified["files"]["eboot.bin"] != SUPPORTED["regional_executables"]["CUSA01740"]):
        p.error("This iOS build requires the verified CUSA01740 profile")
    pack_image(a.touchnx, a.out / "romfs.img", a.work, game_files(a.game))


if __name__ == "__main__":
    main()
