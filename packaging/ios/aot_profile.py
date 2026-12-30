# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional Clang IR profiles for private ARM64 Play translations."""
import hashlib
import json
import subprocess


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def identity(sources, headers, compiler):
    # Mac and phone use different SDK paths. Bind to the final guest C, the
    # shared recompiler headers and the toolchain across those two builds.
    return {"format": 1, "compiler": compiler, "headers": headers,
            "units": {p.name: sha(p) for p in sources}}


def finish_training(directory, inputs):
    raw = directory / "guest.profraw"
    profile = directory / "guest.profdata"
    receipt = profile.with_suffix(".profdata.json")
    if not raw.is_file() or not raw.stat().st_size:
        raise ValueError("Missing guest CPU counters from the training run")
    if profile.exists() or receipt.exists():
        raise ValueError("Expected a new guest CPU profile")
    subprocess.run(["xcrun", "llvm-profdata", "merge", raw, "-o", profile], check=True)
    receipt.write_text(json.dumps({"inputs": inputs, "sha256": sha(profile)}, indent=2) + "\n")
    print("Guest AOT profile", profile)


def verify(profile, inputs):
    if not profile.is_absolute() or profile.suffix != ".profdata" or not profile.is_file():
        raise ValueError("G3_AOT_PROFILE requires an absolute path to guest.profdata")
    receipt = profile.with_suffix(".profdata.json")
    if not receipt.is_file():
        raise ValueError(f"Missing profile receipt {receipt}")
    value = sha(profile)
    if not profile.stat().st_size or json.loads(receipt.read_text()) != {"inputs": inputs, "sha256": value}:
        raise ValueError("Guest CPU profile or build inputs changed. Train again with --train-aot")
    return value


def counter_flags(source):
    # Apple Clang 21 repeatedly traverses nested loop exits during IR counter
    # promotion in these two units. Keep every counter, only forgo promotion.
    if source.stem in ("recomp_00004", "recomp_00012"):
        return ["-mllvm", "-do-counter-promotion=false"]
    return []
