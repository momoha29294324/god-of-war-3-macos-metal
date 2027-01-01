# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact release manifest for the single CUSA01740 Play image."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import subprocess

NAMES=("boot-linked.bin","patches.bin","content.bin")
COMMON="60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d"
ROWS={
    "play":{"directory":"Game","width":1280,"height":720,"pitch":1280,"engine":60,
           "boot-linked.bin":"cfe06e28a5822282b2e4b69d1cffc76fde5232339b08fcfcf5965e313b88bbfa",
           "patches.bin":"ed2ac3d9904f8d8b71ac63d568c0fb1775f77976cc80de773798a9dfd5fd1a16","content.bin":COMMON},
}
MANIFEST={"schema":2,"profiles":ROWS}
# CUSA01623 : meme preparation 1280x720-60, appliquee a l'executable principal.
ROWS_01623={"play":{**ROWS["play"],"boot-linked.bin":"b1ed3b9da32d6df60926820f270792d549efa46da14ae5cc7b684ac982c9e283",
           "patches.bin":"d7e0cc7a06951116aee64f611348bd3d211c45095d6dd5ce9cee8694e9b505c7","content.bin":"60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d"}}
MANIFEST_01623={"schema":2,"profiles":ROWS_01623}


@dataclass(frozen=True)
class GameVersion:
    title: str
    app_ver: str
    executable: str
    manifest: dict
    semantics_rva: int

    @property
    def key(self):
        return f"{self.title}@{self.app_ver}"

    def check(self, title, app_ver, executable):
        if (title, app_ver, executable) != (self.title, self.app_ver, self.executable):
            raise ValueError(f"Game inputs do not match {self.key}")


def game_versions():
    # One immutable loader manifest per supported game revision, independent
    # of render size. The archive identifies its revision by the same seal.
    from aot import SUPPORTED
    return (GameVersion("CUSA01740", "01.00", SUPPORTED["regional_executables"]["CUSA01740"],
                        MANIFEST, 0x3cc880),
            # Same data address. The table is the only match of its layout in the
            # executable and the only one the guest code refers to there.
            GameVersion("CUSA01623", "01.00", SUPPORTED["files"]["eboot.bin"], MANIFEST_01623, 0x3cc880))


def version_for_manifest(manifest):
    matches = [v for v in game_versions() if v.manifest == manifest]
    if len(matches) != 1:
        raise ValueError("Missing, ambiguous or invalid internal profile manifest")
    return matches[0]


def version_for_executable(sha):
    matches = [v for v in game_versions() if v.executable == sha]
    if len(matches) != 1:
        raise ValueError("Unknown or ambiguous Play executable")
    return matches[0]


def select_version(report, requested=None):
    version = version_for_executable(report["source_sha256"])
    sfo = report["sfo"]
    version.check(sfo["TITLE_ID"], sfo["APP_VER"], report["source_sha256"])
    if requested is not None and requested != version.key:
        raise ValueError(f"Requested {requested}, profile contains {version.key}")
    return version


def build_version(profile, game, requested):
    from patches import game_sfo
    version = select_version(json.loads((profile/"analysis.json").read_text()), requested)
    sfo = game_sfo(game)
    with (game/"eboot.bin").open("rb") as stream:
        version.check(sfo["TITLE_ID"], sfo["APP_VER"], hashlib.file_digest(stream, "sha256").hexdigest())
    if version_for_manifest(version.manifest) != version:
        raise ValueError("Mismatched loader manifest")
    print(f"Play game version: {version.key}", flush=True)
    return version


def _verify(source,row):
    for name in NAMES:
        with source(name) as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest()!=row[name]:
                raise ValueError("Wrong immutable loader asset: "+row["directory"]+"/"+name)


def verify_profile(directory):
    folder=Path(directory)
    version = select_version(json.loads((folder/"analysis.json").read_text()))
    _verify(lambda n:(folder/n).open("rb"),version.manifest["profiles"]["play"])


def verify_archive(archive,prefix,pins,*,required=False):
    from pso_seed import bundled_archive
    seed=bundled_archive(archive,prefix,pins)
    names=set(archive.namelist())
    if len(names)!=len(archive.namelist()):
        raise ValueError("Duplicate immutable profile member")
    manifest=pins.get("internal_profiles")
    alt={n for n in names if n.startswith(prefix+"Game540/")}
    if alt:
        raise ValueError("Unexpected alternate Play loader assets")
    if manifest is None and not required:
        return False
    version = version_for_manifest(manifest)
    for row in version.manifest["profiles"].values():
        anchor=prefix+row["directory"]+"/"
        wanted={anchor+n for n in NAMES}
        if row["directory"]=="Game":
            wanted.add(anchor+"Pair.plist")
            if seed: wanted.add(anchor+"pso_manifest.tsv")
        if {n for n in names if n.startswith(anchor)}!=wanted:
            raise ValueError("Unexpected or missing immutable profile file")
        _verify(lambda n:archive.open(anchor+n),row)
    return True


def verify_symbols(binary,release):
    names=set(subprocess.check_output(["xcrun","nm","-U","-j",binary],text=True).splitlines())
    verify_symbol_names(names,release)


def verify_symbol_names(names,release):
    if "_bb_recomp_init" not in names or any(n.endswith("_bb_recomp_init") and n!="_bb_recomp_init" for n in names):
        raise ValueError("Expected exactly one Play AOT entrypoint")
    if release and not {"_g3PlayBoundExtent","_gow3Play_width","_gow3Play_height","_gow3Play_aspectPair",
                        "-[G3Screen applySceneRequest:]","-[G3Screen requestViewport:scene:adaptive:]"} <= names:
        raise ValueError("Missing Play bindings")
