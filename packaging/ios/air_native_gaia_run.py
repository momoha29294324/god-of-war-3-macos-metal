"""Bounded fully stock native Gaia diagnostic. Will not run an unpinned host."""
import argparse
import hashlib
import json
import os
import stat
from pathlib import Path
import re
import shutil
import struct
import subprocess
import time

from air_fit43_run import GRAPHICS,PAIR,ROM_INDEX
from air_gaia_checkpoint import stage, stage_dirs, game_root
from air_gaia_headless_controls import CHECKPOINT
from air_wide_probe_link import sha
from air_horplus_lineage import join as join_hor_lineage

# Pin only after independent offline link and normal strict verification.
HOSTS={(1680,720):"63336d42b84d75b4609f0ed2dfd4edd9802471cbbb9980a8585e2a367ede6cf9",
       (1280,960):"fe6ac53f489f7d392162f45e49e47c9a06c5cf1ab7d9f38db2adf80ea246dc5b"}
DUAL_AUDIT_HOST="b99196950083be712ae141845ed80788553627aa514adbd4ad87b35e9e8c737d"
DUAL_PADDED_HOST="d6487b7d30287476349151607330820526648c615611b69f5258731c79e62be4"
MENU_TRACE_HOSTS={(1680,720):"c85dca8547b3cdbcbcd0a98f1c3c66277f3b470b5a8984bd05d0831204a2c675",
                  (1280,720):"b3012168523bafaf60e2a0417c910db40d2d4398f240dc200dca7ddab79eb53c"}
GLYPH_ROI_HOSTS={(1280, 720): 'bd63e5f624627ab2a7ed37249e7a4afb6c1f5549a5c02fd0dcc65291c8aedcb2', (1680, 720): 'd521d6d9b7f405c183a2d904c0dc19cf183b23891724477a51cee743f7c462f3'}  # Exact signed witnesses only.
HOR_UPSTREAM_HOST="b26f28a9ae47edc0401c51b021213d07c9256a3a06dcefafbb61bbe5be2c6a17"
HOR_SPOT_HOST="86dc1adb1756137d8fb529f94e0fd9e1cc5f642ddcf25a75836ac9a16c7e2d13"
VERTPLUS_COMPOSITE_HOST="1ea90fe61880e200dc6db12e0db7222b9cbbf78cf7ecb0d01367e7ef9d8304e3"
WORLD_TRACE_HOSTS={(1280,960):"1bdcd5a0a470e488eefe6581f034857dfb0c1abde2a57966f9127468d8c69dab"}
MENU_BASELINE=("cfe06e28a5822282b2e4b69d1cffc76fde5232339b08fcfcf5965e313b88bbfa",
               "ed2ac3d9904f8d8b71ac63d568c0fb1775f77976cc80de773798a9dfd5fd1a16")
CONTENT="60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d"

def title_aux_routes(log):
    scene=hex(1680 | (720 << 16))
    pattern=rf"^AIR_NATIVE_TITLE_PS_AUX route=([123]) scene={scene} logical={scene} verified=1$"
    return {int(route) for route in re.findall(pattern,log,re.M)}

def deadline_status(now,start,ready,split):
    if not split:return "timeout" if now-start>=240 else None
    if ready is None:return "pre_ready_timeout" if now-start>=210 else None
    if now-start>=450 or now-ready>=240:return "post_ready_timeout"
    return None

def bounded_host(argv,env,out,split,menu_trace=False):
    path=out/"play.log"
    start=time.monotonic()
    ready=None
    code=None
    last_menu_draw=None
    with path.open("w") as log:
        with subprocess.Popen(argv,env=env,cwd=out,stdin=subprocess.DEVNULL,
                              stdout=log,stderr=subprocess.STDOUT) as proc:
            with path.open("rb") as trace:
                tail=b""
                while True:
                    now=time.monotonic()
                    old_tail=tail
                    delta=trace.read() if ready is None or menu_trace else b""
                    fresh=old_tail+delta
                    tail=fresh[-128:]
                    if ready is None:
                        if b"Mac Metal 4 ready on " in fresh and (not split or now-start<210):
                            ready=now
                    code=proc.poll()
                    if code is not None:break
                    if menu_trace and (out/"gaia-ui-trace-armed.json").is_file():
                        if delta and b"AIR_NATIVE_UI_DRAW anchor=" in fresh:
                            last_menu_draw=now
                        if last_menu_draw is not None and now-last_menu_draw>=1.0:
                            code="menu_trace_complete"
                            proc.terminate()
                            break
                    code=deadline_status(now,start,ready,split)
                    if code:break
                    time.sleep(.15)
            if isinstance(code,str):
                if code=="menu_trace_complete":
                    try:proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:proc.kill()
                else:proc.kill()
                proc.wait()
    return code,round(time.monotonic()-start,3),None if ready is None else round(ready-start,3)

def run(a):
    lab,build=stage_dirs()
    out=a.out
    if out.resolve()!=out or out.parent not in (lab,build) or not out.name.startswith("capture43-gaia-headless-native-"):
        raise ValueError("outside dedicated isolated headless sandbox")
    seal=json.loads((a.link/"link.json").read_text())
    w,h,row=(1680,720,6912) if a.aspect=="horplus" else (1280,720,5120) if a.aspect=="stock16" else (1280,960,5120)
    if sum((a.audit_dual,a.padded_dual,a.trace_menu,a.trace_world,a.vertplus_composite))>1 or (a.aspect=="stock16" and not a.trace_menu):
        raise ValueError("select only one sealed host")
    pin=VERTPLUS_COMPOSITE_HOST if a.vertplus_composite and (w,h)==(1280,960) else WORLD_TRACE_HOSTS.get((w,h)) if a.trace_world else MENU_TRACE_HOSTS.get((w,h)) if a.trace_menu else DUAL_PADDED_HOST if a.padded_dual else DUAL_AUDIT_HOST if a.audit_dual else HOSTS.get((w,h))
    if (a.audit_dual or a.padded_dual) and (w,h)!=(1680,720):
        raise ValueError("separately sealed dual audit only exists for 1680")
    if a.glyph_roi:
        if not a.trace_menu or a.hor_spots or (w,h) not in {(1280,720),(1680,720)}:
            raise ValueError("glyph ROI requires its own exact stock/Hor+ title host")
        pin=GLYPH_ROI_HOSTS.get((w,h))
    if a.glyph_ps_abi!=bool(seal.get("glyph_ps_abi")) or (a.glyph_ps_abi and ((w,h)!=(1680,720) or not a.glyph_roi)):
        raise ValueError("select only the exact sealed Hor+ glyph ABI candidate")
    if a.glyph_roi!=bool(seal.get("glyph_roi")):
        raise ValueError("selected witness does not match glyph ROI seal")
    if a.hor_spots:
        if not a.trace_menu or (w,h)!=(1680,720):raise ValueError("select Hor+ trace menu for paired spot probe")
        pin=HOR_UPSTREAM_HOST if a.hor_upstream else HOR_SPOT_HOST
    if a.hor_upstream!=bool(seal.get("upstream_spots")) or (a.hor_upstream and not a.hor_spots):
        raise ValueError("select exact upstream probe seal")
    original=a.link/("stock-gaia-ui-trace" if a.aspect=="stock16" else "native-gaia")
    binary=original if a.same_byte_stage is None else a.same_byte_stage
    if not a.authorize or not pin or bool(seal.get("hor_spots"))!=a.hor_spots or bool(seal.get("ui_trace"))!=(a.trace_menu or a.trace_world) or bool(seal.get("native_dual_padded"))!=(a.padded_dual or (a.trace_menu and a.aspect=="horplus")) or bool(seal.get("vertplus_composite"))!=a.vertplus_composite or seal["host"]!=pin or sha(original)!=pin or sha(binary)!=pin or (
        seal["width"],seal["height"])!=(w,h) or seal["game_run"] or not (
        (a.aspect=="stock16" or seal["stock_full_provider"]) and seal["no_audio_device"] and len(seal["aot"])==37):
        raise ValueError("no exact stock native Gaia host authorized")
    if a.same_byte_stage is not None:
        st=binary.lstat()
        project_stage=out.parent==build
        if project_stage and not a.glyph_roi:
            raise ValueError("fresh external scratch is confined to the isolated glyph audit")
        tmp=build if project_stage else Path("/private/var/tmp")
        if (binary!=binary.resolve() or binary.name!="native-gaia" or
            binary.parent.parent!=tmp or not binary.parent.name.startswith("gow3-native-gaia-") or
            not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or
            binary.parent.stat().st_mode&0o077 or st.st_dev!=tmp.stat().st_dev or
            (not project_stage and st.st_dev==original.stat().st_dev)):
            raise ValueError("expected exact task-private executable staging")
    subprocess.run(["/usr/bin/codesign","--verify","--strict",binary],check=True,timeout=90)
    pair=a.bundle/"Pair.plist"
    if sha(a.graphics)!=GRAPHICS or sha(pair)!=PAIR or shutil.disk_usage("/").free<20*2**30:
        raise ValueError("unqualified original assets or insufficient internal headroom")
    boot,patch=MENU_BASELINE if a.aspect=="stock16" else (seal["boot"],seal["patch"])
    if (sha(a.native/"boot-linked.bin"),sha(a.native/"patches.bin"),sha(a.native/"content.bin"))!=(
            boot,patch,CONTENT):
        raise ValueError("native boot/patch/content mismatch")
    with a.rom.open("rb") as f:
        magic,off,count,n=struct.unpack("<8sQQQ",f.read(32))
        if magic!=b"DMROMFS1" or count>8<<20 or n!=3928 or off+count!=a.rom.stat().st_size:
            raise ValueError("unqualified ROM index")
        f.seek(off)
        if hashlib.sha256(f.read(count)).hexdigest()!=ROM_INDEX:raise ValueError("ROM index mismatch")
    stage(out)
    home=out/"home";tmp=out/"tmp";user=out/"User"
    home.mkdir(mode=0o700);tmp.mkdir(mode=0o700)
    saved=user/"savedata/1/CUSA01740/AUTOSAVE/SAVEDATA"
    env=dict(PATH="/usr/bin:/bin",HOME=str(home),CFFIXED_USER_HOME=str(home),TMPDIR=str(tmp),
             GOW3_GPU_USER_DIR=str(user),G3_AIR_GAIA_HEADLESS="exact-isolated-autosave-dialog-once",
             G3_BENCH_NO_AUTO_CAPTURE="1",GOW3_GAME_ROOT=str(game_root()),G3_AIR_CHECKPOINT_EXPECTED=str(saved),G3_HOST_FRAMES="13500",
             G3_PSO_ARCHIVE="0",G3_PSO_MANIFEST="0",DM_NVN_PROF="0")
    split=a.split_ready_budget
    (out/"headless-control-ready.json").write_text(json.dumps(dict(binary=pin,cap_seconds=450 if split else 240,
        ready_timeout=210 if split else None,game_timeout=240,canvas=[w,h],menu_trace=a.trace_menu,world_trace=a.trace_world,vertplus_composite=a.vertplus_composite,glyph_roi=a.glyph_roi,glyph_ps_abi=a.glyph_ps_abi))+"\n")
    code,elapsed,ready=bounded_host([binary,a.rom,a.graphics,pair,a.native,user],env,out,split,a.trace_menu or a.trace_world)
    log=(out/"play.log").read_text(errors="replace")
    png=out/"gow3-gaia-native.png"
    emitted=re.findall(rf"^AIR_NATIVE_GAIA_PNG frame=(\d+) anchor=(\d+) w={w} h={h} readback_row={row} stock_scanout=1 visual_review_required=1$",log,re.M)
    loaded=CHECKPOINT in log and "AIR_GAIA_HEADLESS_DIALOG stock_list=1 selected=1 payload_read=0" in log
    composite_done=bool(re.search(r"^AIR_NATIVE_VERTPLUS_COMPOSITE .* stock_draw_queued=1$",log,re.M))
    candidate=(not a.vertplus_composite or composite_done) and loaded and (out/".gaia-action-3.json").is_file() and png.is_file() and len(emitted)==1
    if candidate:
        with png.open("rb") as f: head=f.read(24)
        candidate=len(head)==24 and head[:8]==b"\x89PNG\r\n\x1a\n" and struct.unpack(">II",head[16:24])==(w,h)
    draws=re.findall(r"^AIR_NATIVE_UI_DRAW anchor=(\d+) kind=(\w+)",log,re.M)
    section={anchor for anchor,_ in draws}
    kinds={kind for _,kind in draws}
    trace_ok=((a.trace_menu or a.trace_world) and code=="menu_trace_complete" and len(section)==1 and
             "stock_draw_requested" in kinds and bool(kinds & {"geometry_encoded","fullscreen_encoded"}))
    world_colors=sum("kind=geometry_encoded " in line and " dst=0x0 " not in line
                     for line in log.splitlines() if line.startswith("AIR_NATIVE_UI_DRAW "))
    world_full=sum("kind=fullscreen_encoded " in line for line in log.splitlines()
                   if line.startswith("AIR_NATIVE_UI_DRAW "))
    world_ordered=log.count("native_equal_extent=1 ring=0 completed=1")
    ordered_hor_spots=len(re.findall(r"^AIR_NATIVE_HOR_STRIP_PIXELS slot=[0-2] phase=[0-2] y=", log,re.M))
    if a.hor_spots:
        trace_ok=trace_ok and ordered_hor_spots==9 and bool(re.search(r"^AIR_NATIVE_WORLD_RECT .+dst=1680x720 src=1680x720",log,re.M))
    upstream=re.findall(r"^AIR_NATIVE_HOR_UP .* target=(\d+/\d+/\d+)/\d+ .* phase=([01]) y=",log,re.M)
    joined=join_hor_lineage(log.splitlines()) if a.hor_upstream else None
    if a.hor_upstream:
        trace_ok=bool(trace_ok and {phase for _,phase in upstream}=={"0","1"} and joined["writers"])
    glyph_matrices=len(re.findall(r"^AIR_NATIVE_GLYPH_MATRIX pair=\d+ occurrence=\d+ alias_slot=3 ",log,re.M))
    glyph_positions=len(re.findall(r"^AIR_NATIVE_GLYPH_CPU_POSITION pair=1 occurrence=\d+ result=1 ",log,re.M))
    glyph_position_trace=bool(a.glyph_roi and trace_ok and glyph_matrices and glyph_positions)
    glyph_vis=re.findall(r"^AIR_NATIVE_GLYPH_VISIBILITY anchor=(\d+) width=(\d+) occurrence=([123]) "
                         r"completed=1 samples=(\d+) color_unverified=1$",log,re.M)
    glyph_visibility_trace=bool(glyph_position_trace and len(glyph_vis)==3 and
        len({a for a,_,_,_ in glyph_vis})==1 and {i for _,_,i,_ in glyph_vis}=={"1","2","3"} and
        all(int(width)==w for _,width,_,_ in glyph_vis))
    glyph_records=len(re.findall(r"^AIR_NATIVE_GLYPH_ROI anchor=\d+ width=\d+ tag=\d+ changed=",log,re.M))
    if a.glyph_roi:
        trace_ok=bool(trace_ok and glyph_records)
    color=re.findall(r"^AIR_NATIVE_GLYPH_COLOR anchor=(\d+) width=(\d+) completed=1 natural_pass=1 "
                     r"red_before=(\d+) red_after=(\d+) rgb_changed=(\d+) alpha_changed=(\d+)$",log,re.M)
    atlas=re.findall(r"^AIR_NATIVE_GLYPH_ATLAS anchor=(\d+) width=(\d+) occurrence=([123]) "
                     r"completed=1 format=R8 region=(\d+,\d+,\d+,\d+) mask_min=(\d+) mask_max=(\d+) "
                     r"nonzero=(\d+) fnv64=([0-9a-f]{16})$",log,re.M)
    color_atlas_trace=bool(glyph_visibility_trace and len(color)==1 and len(atlas)==3 and
        {a[:2] for a in atlas}=={color[0][:2]} and {a[2] for a in atlas}=={"1","2","3"} and
        color[0][:2]==glyph_vis[0][:2])
    title_routes=title_aux_routes(log)
    title_abi_seen=bool(a.glyph_ps_abi and title_routes=={1,2,3})
    if a.glyph_ps_abi:
        trace_ok=trace_ok and title_abi_seen
    world_ok=bool(a.trace_world and loaded and trace_ok and world_colors and world_full and world_ordered)
    (out/"receipt.json").write_text(json.dumps(dict(exit=code,seconds=elapsed,ready_seconds=ready,split_ready_budget=split,
        loaded_exact_gaia=loaded,canvas=[w,h],menu_trace_pass=a.trace_menu and trace_ok,world_trace_pass=world_ok,world_color_draws=world_colors if a.trace_world else None,world_fullscreen_draws=world_full if a.trace_world else None,world_ordered_scanout=world_ordered if a.trace_world else None,trace_records=len(draws),hor_strip_spot_records=ordered_hor_spots if a.hor_spots else None,hor_upstream_records=len(upstream) if a.hor_upstream else None,hor_joined_writers=len(joined["writers"]) if joined else None,glyph_roi_records=glyph_records if a.glyph_roi else None,glyph_matrix_records=glyph_matrices if a.glyph_roi else None,glyph_position_records=glyph_positions if a.glyph_roi else None,glyph_position_trace=glyph_position_trace,glyph_visibility_trace=glyph_visibility_trace,glyph_color_atlas_trace=color_atlas_trace,glyph_title_abi_routes=sorted(title_routes),glyph_title_abi_all_routes=title_abi_seen,glyph_visibility_samples=[int(n) for _,_,_,n in sorted(glyph_vis,key=lambda r:r[2])] if glyph_visibility_trace else None,vertplus_composite_done=composite_done,candidate=png.name if candidate else None,
        screenshot_qualified=False,requires_visual_comparison=bool(candidate),window=False))+"\n")
    if a.trace_menu: return 0 if trace_ok else 5
    if a.trace_world: return 0 if world_ok else 5
    return 0 if candidate else 5

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--authorize-native-gaia",dest="authorize",action="store_true")
    p.add_argument("--aspect",choices=("horplus","vertplus","stock16"),required=True)
    p.add_argument("--same-byte-stage",type=Path)
    p.add_argument("--split-ready-budget",action="store_true")
    p.add_argument("--audit-dual",action="store_true")
    p.add_argument("--padded-dual",action="store_true")
    p.add_argument("--trace-menu",action="store_true")
    p.add_argument("--trace-world",action="store_true")
    p.add_argument("--vertplus-composite",action="store_true")
    p.add_argument("--hor-spots",action="store_true")
    p.add_argument("--hor-upstream",action="store_true")
    p.add_argument("--glyph-roi",action="store_true")
    p.add_argument("--glyph-ps-abi",action="store_true")
    for n in ("link","native","bundle","rom","graphics","out"):p.add_argument("--"+n,type=Path,required=True)
    raise SystemExit(run(p.parse_args()))
