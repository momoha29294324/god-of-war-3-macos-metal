"""One short offscreen 1680 allocation+first PM4 metadata acceptance only."""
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
from air_gaia_checkpoint import stage, stage_dirs
from air_wide_probe_link import sha

HOST="d4dee2bef5a257f73635eaa48be03d48475fdaa2963c1800478682d8db7485c0"
FIRST_RECT_HOST="96140bc7fccba27957392810a59c75e9b49e3a581e7edcca1545509e1a7b5710"
AFTER_RECT_HOST="a238eeef46385511b8eb16ba694657da083c613b5d27b2d372a5ed4fca56f36c"
NATIVE43_HOST="4d9e17e9be6f638d2661316d4c660ad4f8049bc1c0fb51495d70471b346eadcf"
NATIVE43_RECT_EVENT_HOST="ff23d83d14bc07eb5538c807b90f6c78b910cbf17a6b299183a10044e7ce535d"
REGISTERED_FLIP_HOST="7cbb9a9a4ef921feb4d4d67be3712fa4004619315c816cc9f28ea485363975a6"
NATIVE43_SIGNAL_HOST=""
STOCK_SIGNAL_HOST="0738d4c23c029c72574bc053ea4770b89814cd93da6fa1fe4cf579b22cc3b8a0"
BOOT43="830d916a6f2e8efddf30f6f71638e95b7de2b8296592b433433eb5274231d93e"
PATCH43="0bb27a678f4ce29e1f5989e43fc38cba36f4ffe9bd5df15687095e475cbd4b56"
BOOT="162965332c28f16030641cc10382b96329b9fcf803f56e2d05d67f6cb7764ef1"
PATCH="8d2fd5358e9fbcec1b899f3277f1227eef20e8f3d1514619ded27fd55ca32045"
CONTENT="60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d"
TARGETS="iOS VideoOut: 3 render targets 1680x720, pitch 1792, format 0x80000000, tiling 0"

def classify(text):
    reports=re.findall(r"^AIR_1680_METADATA_DONE status=(-?\d+) draw=(\d+) flip=(\d+) targets=(\d+) terminal=(.*)$",text,re.M)
    actual=re.findall(r"^air-1680 (draw|dispatch|eop) .+$",text,re.M)
    target_ok=text.splitlines().count(TARGETS)==1
    if len(reports)!=1:return False,actual,"missing or ambiguous terminal",target_ok
    _,draw,flip,targets,terminal=reports[0]
    if not terminal:
        worker=re.findall(r"^GNM worker stopped: (Air 1680 [^\n]+)$",text,re.M)
        if len(worker)==1:terminal=worker[0]
    success=(draw==flip=="0" and targets=="3" and target_ok and len(actual)==1 and
             re.search(r"first stock (draw|dispatch); no dispatch|EOP boundary; no write or ack",terminal) is not None)
    return success,actual,terminal,target_ok

def classify_rect(text):
    lines=text.splitlines()
    reports=re.findall(r"^AIR_1680_METADATA_DONE status=(-?\d+) draw=(\d+) flip=(\d+) targets=(\d+) terminal=(.*)$",text,re.M)
    if len(reports)!=1:return False,"missing or ambiguous terminal"
    _,draw,flip,targets,terminal=reports[0]
    worker=re.findall(r"^GNM worker stopped: (Air 1680 [^\n]+)$",text,re.M)
    if not terminal and len(worker)==1:terminal=worker[0]
    sentinel=("AIR_1680_SENTINEL before=1209600 after_zero=1209600 unchanged=0 other=0 "
              "queued=1 drained=1 load=1 store=1")
    success=(terminal=="Air 1680 exact first stock rectangle drained; no EOP or flip" and
        draw=="1" and flip=="0" and targets=="3" and lines.count(TARGETS)==1 and lines.count(sentinel)==1 and
        len(re.findall(r"^air-1680 stock-fragment bytes=16 verified_slot=0 generation=[1-9][0-9]*$",text,re.M))==1 and
        len(re.findall(r"^air-1680 draw ",text,re.M))==1 and
        not re.search(r"^air-1680 (eop|dispatch) ",text,re.M))
    return success,terminal

def classify_native43(text):
    reports=re.findall(r"^AIR_NATIVE43_METADATA_DONE status=(-?\d+) draw=(\d+) flip=(\d+) targets=(\d+) terminal=(.*)$",text,re.M)
    kind=re.findall(r"^air-native43 (draw|dispatch|eop) .+$",text,re.M)
    target_ok=text.splitlines().count("iOS VideoOut: 3 render targets 1280x960, pitch 1280, format 0x80000000, tiling 0")==1
    if len(reports)!=1:return False,kind,"missing or ambiguous terminal",target_ok
    _,draw,flip,targets,terminal=reports[0]
    if not terminal:
        worker=re.findall(r"^GNM worker stopped: (Air native4:3 [^\n]+)$",text,re.M)
        if len(worker)==1:terminal=worker[0]
    return draw==flip=="0" and targets=="3" and target_ok and len(kind)==1 and (
        "no dispatch" in terminal or "no write or ack" in terminal),kind,terminal,target_ok

def classify_after(text,native43=False,stock_signal=False):
    lines=text.splitlines()
    tag="AIR_NATIVE43" if native43 else "AIR_1680"
    targets_line=("iOS VideoOut: 3 render targets 1280x960, pitch 1280, format 0x80000000, tiling 0" if native43 else TARGETS)
    pixels=1228800 if native43 else 1209600
    sync=re.findall(rf"^{tag}_SYNC kind=(eop|flip) generation=([1-9][0-9]*) ([^\n]+) ack=0$",text,re.M)
    reports=re.findall(rf"^{tag}_METADATA_DONE status=(-?\d+) draw=(\d+) flip=(\d+) targets=(\d+) terminal=(.*)$",text,re.M)
    if len(reports)!=1:return False,sync,"missing or ambiguous terminal"
    _,draw,flip,targets,terminal=reports[0]
    if not terminal:
        worker=re.findall(r"^(?:GNM|iOS guest) worker stopped: ((?:Air 1680|Air native4:3|air-1680|air-native43) [^\n]+)$",text,re.M)
        if worker:terminal=worker[0]
    sentinel=(f"{tag}_SENTINEL before={pixels} after_zero={pixels} unchanged=0 other=0 "
              "queued=1 drained=1 load=1 store=1")
    common=draw=="1" and flip=="0" and targets=="3" and lines.count(targets_line)==1 and lines.count(sentinel)==1
    if stock_signal:
        writes=re.findall(r"^AIR_1680_STOCK_SIGNAL generation=([1-9][0-9]*) bytes=4 actual_write=1$",text,re.M)
        ok=(common and len(writes)==1 and any(kind=="eop" and gen==writes[0] for kind,gen,_ in sync))
    else:
        ok=(common and bool(sync) and ("no write or ack" in terminal or "no ACK or queue" in terminal))
    return ok,sync,terminal

def classify_stock_progress(text, native43=False):
    """Individual milestones do not mean the whole test exited successfully."""
    tag="AIR_NATIVE43" if native43 else "AIR_1680"
    count=1228800 if native43 else 1209600
    lines=text.splitlines()
    sentinel=(f"{tag}_SENTINEL before={count} after_zero={count} unchanged=0 other=0 "
              "queued=1 drained=1 load=1 store=1")
    eop=re.findall(rf"^{tag}_SYNC kind=eop generation=([1-9][0-9]*) words=6 valid=1 event=4 index=5 source=1 interrupt=2 .* ack=0$",text,re.M)
    exact=re.findall(r"^AIR_1680_STOCK_SIGNAL generation=([1-9][0-9]*) bytes=4 actual_write=1$",text,re.M)
    publication=len(eop)==len(exact)==1 and exact==eop and lines.count(sentinel)==1
    cpu=publication and lines.count("AIR_1680_STOCK_CPU graphics_event_0x40_returned=1 synthetic=0")==1
    copies=re.findall(r"^AIR_NATIVE_REGISTERED_FLIP generation=([1-9][0-9]*) slot=0 stock_completed=1$",text,re.M)
    return dict(actual_write=publication,actual_cpu=cpu,actual_stock_flip=cpu and copies==exact)

def run(a):
    first_rect=a.authorize_first_rect
    registered_flip=a.authorize_registered_flip
    signal43=a.authorize_native43_signal
    stock_signal=a.authorize_stock_signal or registered_flip or signal43
    rect43=a.authorize_native43_rect_event
    after=a.authorize_after_rect or rect43 or stock_signal
    native43=a.authorize_native43 or rect43 or signal43
    if sum((a.authorize,first_rect,a.authorize_after_rect,a.authorize_native43,rect43,a.authorize_stock_signal,registered_flip,signal43))!=1 or a.out.parent.resolve()!=stage_dirs()[0] or not (
        a.out.name.startswith("native1280x960-stock-pm4-") if native43 else a.out.name.startswith("wide1680-stock-pm4-")):
        raise ValueError("explicit short 1680 metadata authorization required")
    seal=json.loads((a.link/"link.json").read_text())
    binary=a.link/"metadata1680"
    host=(REGISTERED_FLIP_HOST if registered_flip else NATIVE43_SIGNAL_HOST if signal43 else STOCK_SIGNAL_HOST if stock_signal else NATIVE43_RECT_EVENT_HOST if rect43 else NATIVE43_HOST if native43 else
          AFTER_RECT_HOST if after else FIRST_RECT_HOST if first_rect else HOST)
    if (seal["host"]!=host or sha(binary)!=host or seal["profile"]!=(1280 if native43 else 1680) or
        seal.get("height",720)!=(960 if native43 else 720) or len(seal["aot"])!=37 or
        bool(seal.get("typed_dual"))==native43 or bool(seal.get("first_stock_rect"))!=(first_rect or after) or
        bool(seal.get("after_rect"))!=after or bool(seal.get("registered_flip"))!=registered_flip or bool(seal.get("stock_signal"))!=stock_signal or seal["game_run"] or seal["actual_draw"] or seal["actual_flip"] or seal["actual_ack"] or
        sha(a.native/"boot-linked.bin")!=(BOOT43 if native43 else BOOT) or
        sha(a.native/"patches.bin")!=(PATCH43 if native43 else PATCH) or
        sha(a.native/"content.bin")!=CONTENT):
        raise ValueError("unqualified 1680 source")
    subprocess.run(["/usr/bin/codesign","--verify","--strict",binary],check=True)
    pair=a.bundle/"Pair.plist"
    if sha(a.graphics)!=GRAPHICS or sha(pair)!=PAIR or shutil.disk_usage("/").free<20*2**30:
        raise ValueError("unqualified original assets or insufficient Air root disk headroom")
    with a.rom.open("rb") as f:
        magic,off,count,n=struct.unpack("<8sQQQ",f.read(32))
        if magic!=b"DMROMFS1" or count>8<<20 or n!=3928 or off+count!=a.rom.stat().st_size:
            raise ValueError("unqualified ROM index")
        f.seek(off)
        if hashlib.sha256(f.read(count)).hexdigest()!=ROM_INDEX:raise ValueError("ROM index mismatch")
    # Identical clean local save staging as Gaia session. This observer
    # deliberately never attempts menu, input or claims loading the save.
    stage(a.out)
    home=a.out/"home";tmp=a.out/"tmp";user=a.out/"User"
    home.mkdir(mode=0o700);tmp.mkdir(mode=0o700)
    env=dict(PATH="/usr/bin:/bin",HOME=str(home),CFFIXED_USER_HOME=str(home),TMPDIR=str(tmp),
        GOW3_GPU_USER_DIR=str(user),G3_BENCH_NO_AUTO_CAPTURE="1",G3_PSO_ARCHIVE="0",G3_PSO_MANIFEST="0",DM_NVN_PROF="0")
    env["G3_AIR_NATIVE_43_METADATA" if native43 else "G3_AIR_WIDE_1680_METADATA"]=(
        "exclusive-first-proven-stock-eop-signal" if stock_signal else
        "exclusive-first-original-rect-readonly-after" if after else
        "exclusive-first-original-rect-no-ack" if first_rect else "read-only-first-stock-packet")
    start=time.monotonic()
    with (a.out/"play.log").open("w") as log:
        try:status=subprocess.run([binary,a.rom,a.graphics,pair,a.native,user],env=env,cwd=a.out,
                 stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,timeout=30).returncode
        except subprocess.TimeoutExpired:status="timeout"
    text=(a.out/"play.log").read_text(errors="replace")
    actual,textual,terminal,targets=classify(text)
    if first_rect:actual,terminal=classify_rect(text)
    sync=[]
    if native43:actual,textual,terminal,targets=classify_native43(text)
    if after:actual,sync,terminal=classify_after(text,native43,stock_signal)
    progress=classify_stock_progress(text,native43) if stock_signal else {}
    if registered_flip or signal43:
        # Keep milestones for censored runs; only a full terminal plus exact
        # counters can qualify the complete bounded trial.
        tag="AIR_NATIVE43" if signal43 else "AIR_1680"
        count=0 if signal43 else 1
        reports=re.findall(rf"^{tag}_METADATA_DONE status=(-?\d+) draw=1 flip={count} targets=3 terminal=(.*)$",text,re.M)
        actual=(status!="timeout" and targets and len(reports)==1 and progress["actual_cpu"] and
                progress["actual_stock_flip"]==registered_flip)
    if any(a.out.glob("*.png")):raise ValueError("unexpected image in isolated first-packet mode")
    receipt=dict(host=host,elapsed=round(time.monotonic()-start,3),exit=status,
        qualified=actual,packet_types=textual,terminal=terminal,targets=targets,
        verified_first_stock_rect=(first_rect or after) and actual,sync_boundary=sync,native43=native43,
        no_draw_authorized=not (first_rect or after),no_flip_authorized=not registered_flip,no_ack_authorized=not stock_signal,
        genuine_signal_applied=progress.get("actual_write",False),
        genuine_stock_flip=progress.get("actual_stock_flip",False),
        genuine_cpu_delivery=stock_signal and "AIR_1680_STOCK_CPU graphics_event_0x40_returned=1 synthetic=0" in text,
        loaded_scene=False)
    (a.out/"receipt.json").write_text(json.dumps(receipt,indent=2)+"\n")
    return 0 if actual else 5

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--authorize-first-pm4",dest="authorize",action="store_true")
    p.add_argument("--authorize-first-rect",action="store_true")
    p.add_argument("--authorize-after-rect",action="store_true")
    p.add_argument("--authorize-native43",action="store_true")
    p.add_argument("--authorize-native43-rect-event",action="store_true")
    p.add_argument("--authorize-stock-signal",action="store_true")
    p.add_argument("--authorize-registered-flip",action="store_true")
    p.add_argument("--authorize-native43-signal",action="store_true")
    for n in ("link","native","bundle","rom","graphics","out"):p.add_argument("--"+n,type=Path,required=True)
    raise SystemExit(run(p.parse_args()))
