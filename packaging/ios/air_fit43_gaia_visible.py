"""Explicit one-off private window; user navigates stock Load Game."""
import argparse
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import threading
import time

from air_fit43_run import GRAPHICS, PAIR, ROM_INDEX
from air_wide_probe_link import sha
from air_gaia_checkpoint import stage, game_root

HOST_TIMING=re.compile(rb"^AIR_GAIA_TIMING stage=(main_entry|mount_begin|mount_verified|screen_prepare_begin|screen_ready|window_dispatch) ns=([0-9]+)$")
MILESTONES={
    "load_selected":re.compile(rb"^Runtime: SaveDataDialog list: chose AUTOSAVE$"),
    "checkpoint_read":re.compile(rb"^AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1$"),
    "pos050_size_observed":re.compile(rb"^WAD_STATS: WAD Pos050\s+fSize\s+341946576 bytes\s+326[.]1 mb$"),
    "first_verified_fit_png":re.compile(rb"^AIR_FIT43_PNG source_frame=[0-9]+ gaia_load_anchor=[0-9]+ exact_fit=1$"),
}

def observe_line(line, host, observed, now):
    line=line.rstrip(b"\r\n")
    mark=HOST_TIMING.fullmatch(line)
    if mark:
        host.setdefault(mark[1].decode("ascii"),int(mark[2]))
    for stage,pattern in MILESTONES.items():
        if stage not in observed and pattern.fullmatch(line):
            observed[stage]=now

def observe_log(path, ended, host, observed):
    # Observe a regular-file transcript; no pipe, guest backpressure or
    # on-screen activity. Observations are not exact guest event timestamps.
    dropping=False
    with path.open("rb") as f:
        while True:
            pos=f.tell()
            line=f.readline(4097)
            if line.endswith(b"\n"):
                if not dropping and len(line)<=4096:
                    observe_line(line,host,observed,time.monotonic_ns())
                dropping=False
                continue
            if len(line)==4097:
                # Discard oversized lines across asynchronous file writes.
                dropping=True
                continue
            f.seek(pos)
            if ended.is_set():
                return
            ended.wait(0.1)


def main():
    timing={"preflight_start":time.monotonic_ns()}
    p=argparse.ArgumentParser(description=__doc__)
    for n in ("link","bundle","rom","graphics","out"):p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--signed-app",type=Path)
    p.add_argument("--authorize-isolated-visible-gaia",action="store_true")
    a=p.parse_args()
    if not a.authorize_isolated_visible_gaia:raise ValueError("explicit visible confirmation required")
    binary=a.link/"capture43"
    seal=json.loads((a.link/"link.json").read_text())
    if not seal.get("checkpoint_reader") or not seal["no_audio_device"] or seal["game_run"] or sha(binary)!=seal["host"]:
        raise ValueError("unqualified isolated window")
    if a.signed_app:
        from air_gaia_app import SEALED_HOSTS,ID,verify
        app=a.signed_app.resolve()
        signed=json.loads((app.parent/"gaia-app-signing-receipt.json").read_text())
        if signed["bundle_id"]!=ID or seal["host"] not in SEALED_HOSTS or signed["source_sha256"]!=seal["host"] or signed["game_run"]:
            raise ValueError("invalid standard signing receipt")
        binary=verify(app,signed["exe_sha256"])
        if str(binary)!=signed["exe"] or sha(app/"Contents/Info.plist")!=signed["plist_sha256"]:
            raise ValueError("signed app path or bundle metadata changed")
        subprocess.run(["/usr/bin/codesign","--verify","--strict",app],check=True)
    timing["host_verified"]=time.monotonic_ns()
    pair=a.bundle/"Pair.plist"
    if sha(a.graphics)!=GRAPHICS or sha(pair)!=PAIR or shutil.disk_usage("/").free<20*2**30:
        raise ValueError("unqualified original assets or insufficient system disk headroom")
    import hashlib
    with a.rom.open("rb") as f:
        magic,off,count,n=struct.unpack("<8sQQQ",f.read(32))
        if magic!=b"DMROMFS1" or count>8<<20 or n!=3928 or off+count!=a.rom.stat().st_size:
            raise ValueError("unqualified ROM index")
        f.seek(off)
        if hashlib.sha256(f.read(count)).hexdigest()!=ROM_INDEX:raise ValueError("ROM index mismatch")
    timing["assets_verified"]=time.monotonic_ns()
    stage(a.out)
    timing["isolated_copy_staged"]=time.monotonic_ns()
    home=a.out/"home";tmp=a.out/"tmp";user=a.out/"User"
    home.mkdir(mode=0o700);tmp.mkdir(mode=0o700)
    saved=user/"savedata/1/CUSA01740/AUTOSAVE/SAVEDATA"
    env=dict(PATH="/usr/bin:/bin",HOME=str(home),CFFIXED_USER_HOME=str(home),TMPDIR=str(tmp),
        GOW3_GPU_USER_DIR=str(user),G3_AIR_GAIA_VISIBLE="explicit-isolated-owner-menu",
        GOW3_GAME_ROOT=str(game_root()),G3_AIR_CHECKPOINT_EXPECTED=str(saved),G3_MAC_WINDOW="1",G3_HOST_FRAMES="13500",
        G3_PSO_ARCHIVE="0",G3_PSO_MANIFEST="0",DM_NVN_PROF="0")
    log=a.out/"play.log"
    host_timing={}; observed_timing={}; ended=threading.Event()
    with log.open("w") as f:
        worker=threading.Thread(target=observe_log,args=(log,ended,host_timing,observed_timing),daemon=True)
        worker.start()
        timing["child_invoked"]=time.monotonic_ns()
        try: code=subprocess.run([binary,a.rom,a.graphics,pair,a.bundle,user],cwd=a.out,env=env,
                 stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,timeout=240).returncode
        except subprocess.TimeoutExpired:code="timeout"
        finally:
            timing["child_wait_done"]=time.monotonic_ns()
            ended.set()
    worker.join(timeout=2)
    (a.out/"timing.json").write_text(json.dumps(dict(runner_monotonic_ns=timing,
        host_monotonic_raw_ns=host_timing.copy(), observer_monotonic_ns=observed_timing.copy(),
        observer_complete=not worker.is_alive(), child_budget_seconds=240),indent=2)+"\n")
    lines=log.read_text(errors="replace")
    files=list(a.out.glob("*.png"))
    ok=len(files)==1 and "AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1" in lines and bool(
        re.search(r"^AIR_FIT43_PNG source_frame=\d+ gaia_load_anchor=\d+ exact_fit=1$",lines,re.M))
    if ok:
        data=files[0].read_bytes()
        ok=len(data)>24 and data[:8]==b"\x89PNG\r\n\x1a\n" and struct.unpack(">II",data[16:24])==(1024,768)
    (a.out/"receipt.json").write_text(json.dumps(dict(qualified=ok,status=code,png=files[0].name if ok else None,
        visible_isolated_window=True))+"\n")
    return 0 if ok else 5

if __name__=="__main__":raise SystemExit(main())
