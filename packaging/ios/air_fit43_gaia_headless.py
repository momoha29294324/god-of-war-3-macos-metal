"""Run one privately isolated Gaia headless QA session with real frame observations."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import time

from air_fit43_run import GRAPHICS,PAIR,ROM_INDEX
from air_gaia_checkpoint import stage, stage_dirs, game_root
from air_wide_probe_link import sha

IDENTIFIER="org.gow3pc.air.gaia-headless-test"
UNSIGNED="3ad265cf3dcadcbb63ffcfb82791a0f80de15b7638b787c03bf782a3c7492c9a"
SIGNED="11bd051b36b0b58b3016ac0523401f42354e26813e3f1dc15b5f6104e53e31f4"

def run(a):
    if not a.authorize or a.out.parent.resolve()!=stage_dirs()[0] or not a.out.name.startswith("capture43-gaia-headless-"):
        raise ValueError("explicit isolated headless authorization required")
    seal=json.loads((a.link/"link.json").read_text())
    if (not seal.get("gaia_headless") or not seal["checkpoint_reader"] or not seal["no_audio_device"] or
        seal["game_run"] or seal["host"]!=UNSIGNED or sha(a.link/"capture43")!=UNSIGNED or sha(a.executable)!=SIGNED):
        raise ValueError("unqualified signed headless host")
    subprocess.run(["/usr/bin/codesign","--verify","--strict",a.executable],check=True)
    signature=subprocess.check_output(["/usr/bin/codesign","-d","--verbose=2",a.executable],stderr=subprocess.STDOUT,text=True)
    if f"Identifier={IDENTIFIER}\n" not in signature:raise ValueError("not the private headless identity")
    pair=a.bundle/"Pair.plist"
    if sha(a.graphics)!=GRAPHICS or sha(pair)!=PAIR or shutil.disk_usage("/").free<20*2**30:
        raise ValueError("unqualified original assets or insufficient system disk headroom")
    with a.rom.open("rb") as f:
        magic,off,count,n=struct.unpack("<8sQQQ",f.read(32))
        if magic!=b"DMROMFS1" or count>8<<20 or n!=3928 or off+count!=a.rom.stat().st_size:
            raise ValueError("unqualified ROM index")
        f.seek(off)
        if hashlib.sha256(f.read(count)).hexdigest()!=ROM_INDEX:raise ValueError("ROM index mismatch")
    stage(a.out)
    home=a.out/"home";tmp=a.out/"tmp";user=a.out/"User"
    home.mkdir(mode=0o700);tmp.mkdir(mode=0o700)
    saved=user/"savedata/1/CUSA01740/AUTOSAVE/SAVEDATA"
    env=dict(PATH="/usr/bin:/bin",HOME=str(home),CFFIXED_USER_HOME=str(home),TMPDIR=str(tmp),
        GOW3_GPU_USER_DIR=str(user),G3_AIR_GAIA_HEADLESS="exact-isolated-autosave-dialog-once",
        G3_BENCH_NO_AUTO_CAPTURE="1",GOW3_GAME_ROOT=str(game_root()),G3_AIR_CHECKPOINT_EXPECTED=str(saved),G3_HOST_FRAMES="13500",
        G3_PSO_ARCHIVE="0",G3_PSO_MANIFEST="0",DM_NVN_PROF="0")
    (a.out/"headless-control-ready.json").write_text(json.dumps(dict(binary=SIGNED,cap_seconds=240))+"\n")
    started=time.monotonic()
    with (a.out/"play.log").open("w") as log:
        try:code=subprocess.run([a.executable,a.rom,a.graphics,pair,a.bundle,user],env=env,cwd=a.out,
                 stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=240).returncode
        except subprocess.TimeoutExpired:code="timeout"
    text=(a.out/"play.log").read_text(errors="replace")
    png=a.out/"gow3-first-battle-fit-4x3.png"
    fit=(png.is_file() and (a.out/".gaia-action-3.json").is_file() and
         "AIR_GAIA_HEADLESS_DIALOG stock_list=1 selected=1 payload_read=0" in text and
         "AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1" in text and
         bool(re.search(r"^AIR_FIT43_PNG source_frame=\d+ gaia_load_anchor=\d+ exact_fit=1$",text,re.M)))
    if fit:
        p=png.read_bytes()
        fit=len(p)>24 and p[:8]==b"\x89PNG\r\n\x1a\n" and struct.unpack(">II",p[16:24])==(1024,768)
    (a.out/"receipt.json").write_text(json.dumps(dict(status=code,exact_fit_png=png.name if fit else None,
        visual_review_required=bool(fit),elapsed_seconds=round(time.monotonic()-started,3),visible_window=False))+"\n")
    return 0 if fit else 5

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--authorize-headless-gaia",dest="authorize",action="store_true")
    for n in ("link","executable","bundle","rom","graphics","out"):p.add_argument("--"+n,type=Path,required=True)
    raise SystemExit(run(p.parse_args()))
