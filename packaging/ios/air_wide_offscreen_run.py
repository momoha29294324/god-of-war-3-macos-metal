"""One opt-in private Air 1560 Metal acceptance. Never launch normal Play."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import time

from air_wide_probe_link import sha
from shader_image import resources

GUEST="b190249a2654be30028920a1bd86ef45f2574fd26a571bf5448d4fad3f140fa2"
DISPLAY="f6841c430b9977684c1307bcb5e8e7911347d1bfbb645df322f6031aa97cab87"
ROM_INDEX="8a9e15953d2f3bc1c0514aed12afa1712efb4ba548f8fd4e4e5b8588bc89cd23"
CONTENT="60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d"

def main():
    a=argparse.ArgumentParser(description=__doc__)
    for field in ('link','profile','rom','graphics','pair','touchnx','out'):
        a.add_argument('--'+field,type=Path,required=True)
    a.add_argument('--authorize-one-real-offscreen-rectangle',action='store_true')
    a.add_argument("--authorize-next-metadata-boundary",action="store_true")
    v=a.parse_args()
    if not v.authorize_one_real_offscreen_rectangle:raise ValueError("explicit lab authorization required")
    for k,p in vars(v).items():
        if isinstance(p,Path):setattr(v,k,p.resolve())
    exe=v.link/'offscreen'
    seal=json.loads((v.link/'link.json').read_text())
    if seal['profile']!=1560 or not seal['renderer_linked'] or sha(exe)!=seal['binary_sha256']:
        raise ValueError("not the sealed 1560 host")
    if seal.get('blank_proof'):raise ValueError('standalone clear host requires separate authorization path')
    boundary=bool(seal.get('next_boundary'))
    if boundary!=v.authorize_next_metadata_boundary:
        raise ValueError("bounded next metadata authorization and host variant must match")
    files=[v.profile/n for n in ("boot-linked.bin","patches.bin","content.bin")]
    if [sha(p) for p in files]!=[seal['boot'],seal['patch'],CONTENT]:
        raise ValueError("profile pin mismatch")
    obj=v.profile/'obj'
    if len(seal['aot'])!=37 or any(Path(n).name!=n or sha(obj/n)!=h for n,h in seal['aot'].items()):
        raise ValueError("AOT seal differs from linked cohort")
    gfx=resources(v.touchnx).dm_entries(v.graphics)
    for n,h in (('guest',GUEST),('display',DISPLAY)):
        d=hashlib.sha256()
        for chunk in gfx[f'graphics/{n}.metallib'].chunks():d.update(chunk)
        if d.hexdigest()!=h:raise ValueError(f"stock {n} library identity mismatch")
    gfxsha=sha(v.graphics)
    pins=plistlib.loads(v.pair.read_bytes())
    if pins['shader_image_sha256'].hex()!=gfxsha or pins['library'].hex()!=GUEST or pins['display'].hex()!=DISPLAY:
        raise ValueError("stock library not authenticated by production pairing")
    with v.rom.open('rb') as f:
        m,offset,size,count=struct.unpack('<8sQQQ',f.read(32))
        if m!=b'DMROMFS1' or count!=3928 or count*24>size or size>8<<20 or offset+size!=v.rom.stat().st_size:
            raise ValueError('incorrect Air local image')
        f.seek(offset)
        if hashlib.sha256(f.read(size)).hexdigest()!=ROM_INDEX:raise ValueError("ROM index mismatch")
    tracked=[*files,exe,v.rom,v.graphics,v.pair,*[obj/n for n in seal['aot']]]
    def ids():
        return [(x.st_dev,x.st_ino,x.st_size,x.st_ctime_ns,x.st_mtime_ns) for p in tracked if (x:=p.stat())]
    before=ids()
    if shutil.disk_usage('/').free<4*2**30:raise ValueError("internal free space below 4 GiB")
    v.out.mkdir(mode=0o700)
    for n in ('home','tmp','user'):(v.out/n).mkdir(mode=0o700)
    env={'PATH':'/usr/bin:/bin','HOME':str(v.out/'home'),'CFFIXED_USER_HOME':str(v.out/'home'),
         'TMPDIR':str(v.out/'tmp'),'BB_JIT':'0','G3_AIR_WIDE_REGISTRATION':'exclusive-registration-only',
         'G3_AIR_WIDE_FIRST_RECT':'1','G3_PSO_ARCHIVE':'0','G3_PSO_MANIFEST':'0',
         'G3_COMMON_COLOR_LOAD':'1'}
    start=time.monotonic()
    p=v.out/'run.log'
    with p.open('w') as f:
        try:status=subprocess.run([exe,v.rom,v.graphics,v.pair,v.profile,v.out/'user'],env=env,cwd=v.out,
             stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,timeout=80).returncode
        except subprocess.TimeoutExpired:status='timeout'
    lines=p.read_text(errors='replace').splitlines()
    expected="AIR_WIDE_SENTINEL before=1123200 after_zero=1123200 unchanged=0 other=0 queued=1 drained=1 load=1 store=1"
    end=next((s for s in lines if s.startswith("air-wide-final ")),None)
    unsupported=next((s for s in lines if s.startswith("STOP: first unsupported PS4 import: ")),None)
    api=next((s for s in lines if s.startswith("API: ")),None)
    observed=next((s for s in lines if re.fullmatch(r'AIR_WIDE_SENTINEL [a-z0-9_= ]+',s)),None)
    unchanged=before==ids()
    sync=[s for s in lines if re.fullmatch(r"AIR_WIDE_SYNC [a-z0-9_ =-]+ ack=0",s)]
    later=[s for s in lines if re.fullmatch(r"AIR_WIDE_LATER [a-z0-9_ =-]+ executed=0",s)]
    typed=[s for s in lines if s.startswith("AIR_WIDE_NEXT ") and s.endswith(" admitted=0")]
    stop_events=[s for s in lines if s.startswith(("GNM worker stopped: ","iOS guest worker stopped: "))]
    stock_first=unchanged and lines.count(expected)==1 and bool(end and
        end.startswith("air-wide-final draws=1 flips=0 targets=3 "))
    tail="Air wide next typed boundary captured; no second dispatch" if boundary else "Air wide one rectangle complete"
    ok=status==0 and unchanged and lines.count(expected)==1 and end==(
        "air-wide-final draws=1 flips=0 targets=3 result="+tail) and len(typed)==int(boundary)
    result=dict(status=status,seconds=round(time.monotonic()-start,3),input_unchanged=unchanged,
                width=1560,height=720,pitch=1664,draw_readback_accepted=stock_first,
                requested_boundary_accepted=ok,stop_events=stop_events,gameplay_validated=False,
                executable=seal['binary_sha256'],graphics=gfxsha,stock_guest_library=GUEST,
                sentinel=observed,terminal=end,unsupported=unsupported,api=api,
                virtual_pad=bool(seal.get("virtual_pad")),metadata_boundary=typed,sync_boundary=sync,later_dcb=later)
    (v.out/'receipt.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))
    raise SystemExit(0 if ok else 5)

if __name__=='__main__':main()
