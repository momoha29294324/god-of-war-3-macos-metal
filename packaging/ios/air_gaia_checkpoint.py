"""Stage only the known Air laboratory Gaia checkpoint; never boot or edit a save."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil

PINS = {
 "AUTOSAVE/SAVEDATA":"21eb0e18ef4f62c2e2b016240c51265fcfc824082ad4527fc277b119bbe08653",
 "AUTOSAVE.sce_sys/param.bin":"71f5220fad67786e24f500892abb4399fd88ad35dd686d769ce6b1c730fe07fb",
 "AUTOSAVE.sce_sys/icon0.png":"fc28c792a25b722c5a7c987fe22874e2608a8d74bc48c1f06136498537a3eeee",
 "USERDATA/SAVEDATA":"d5280da49647cd7eefde7b61fa778288bc61ab8a58d974b1b1ccbf7f1c7b6f67",
 "USERDATA.sce_sys/param.bin":"8997416ab9e34ef8f5c60d78abd404b7dd929c061978d93679ae266f9fa3ee7b",
 "USERDATA.sce_sys/icon0.png":"adec66e7f5a9cde05bc674a08937cb46191bd1af7f020d7e213b4e0e22a0917f",
}
SOURCE_HOST="70d8450fa50e9ecd3a47a89eb7e807b1a4a04db7d9ecc1dce6500b2cbf2bfdda"
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def game_root():
    root = Path(os.environ["GOW3_GAME_ROOT"])
    if (root.parts[:2] != ("/", "Volumes") or len(root.parts) < 4 or
            not Path(*root.parts[:3]).is_mount() or not root.is_dir() or root.resolve() != root):
        raise ValueError("GOW3_GAME_ROOT must be a canonical directory on a mounted external volume")
    return root

def stage_dirs():
    root = game_root()
    return root / "_wide-air-recovery", root / "_build"

def stage(out):
    source = Path(os.environ["GOW3_AIR_CHECKPOINT"])
    if (source.parts[-4:] != ("User", "savedata", "1", "CUSA01740") or
            source.resolve(strict=True) != source or out.parent.resolve(strict=True) not in stage_dirs() or
            out.resolve() != out or out.exists() or out.is_symlink()):
        raise ValueError("fixed test source and fresh external sandbox only")
    summaries=source.parents[3]
    run=json.loads((summaries/"summary.json").read_text())
    if run.get("binary_sha256")!=SOURCE_HOST or run.get("anchor")!=3110:
        raise ValueError("the original checkpoint-producing host/scene is not authenticated")
    paths={p.relative_to(source).as_posix() for p in source.glob("*/*") if p.is_file()}
    if paths!=set(PINS):raise ValueError("test save member roster changed")
    for key,sha in PINS.items():
        p=source/key
        if p.is_symlink() or p.resolve()!=p or digest(p)!=sha:raise ValueError("test checkpoint bytes changed")
    if b"(Auto Save) Gaia" not in (source/"AUTOSAVE.sce_sys/param.bin").read_bytes():
        raise ValueError("unqualified scene label")
    out.mkdir(mode=0o700)
    user=out/"User/savedata/1/CUSA01740"
    for key,sha in PINS.items():
        dest=user/key
        dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        shutil.copyfile(source/key,dest)
        os.chmod(dest,0o600)
        if digest(dest)!=sha or digest(source/key)!=sha:raise ValueError("test copy differs")
    r=dict(label="(Auto Save) Gaia",source_host=SOURCE_HOST,battle_anchor=3110,
           payload_size=(source/"AUTOSAVE/SAVEDATA").stat().st_size,members=PINS,live_load=False)
    (out/"checkpoint.json").write_text(json.dumps(r,indent=2)+"\n")
    return r

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--out",required=True,type=Path)
    a=p.parse_args();print(json.dumps(stage(a.out)))
