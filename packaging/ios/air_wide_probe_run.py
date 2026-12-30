"""Explicit local-only native registration invocation; no renderer or sound."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from air_wide_probe_link import sha

def receipt(status,log,width,pinned,height=720):
    final="air-wide-final draws=0 flips=0 targets=0 result=Air wide registration accepted; no dispatch"
    lines=log.splitlines()
    observations=[(x,m) for x in lines if (m:=re.fullmatch(
        r"air-wide-registration width=(\d+) height=(\d+) pitch=(\d+) slots=3 span=(\d+) render=0",x))]
    accepted=False;pitch=None;span=None
    if len(observations)==1:
        w,h,pitch,span=map(int,observations[0][1].groups())
        known={1440:1536,1560:1664,1680:1792}
        accepted=(w,h)==(width,height) and (
            height==720 and known.get(width)==pitch and span==pitch*768*4 or
            (width,height)==(1280,960) and 1280<=pitch<=1536 and not pitch%8 and span==pitch*960*4)
    return dict(status=status,width=width,height=height,pitch=pitch,span=span,input_unchanged=pinned,
                registered=status==0 and pinned and accepted and lines.count(final)==1,
                observed=observations[0][0] if len(observations)==1 else None,
                terminal=next((x for x in lines if x.startswith("air-wide-final ")),None),
                metal_draw_validated=False,gameplay_validated=False)

def main():
    a=argparse.ArgumentParser(description=__doc__)
    for k in ('link','profile','rom','out'):a.add_argument('--'+k,type=Path,required=True)
    a.add_argument('--authorize-registration-only',action='store_true')
    v=a.parse_args()
    if not v.authorize_registration_only:raise SystemExit("explicit isolated invocation opt-in required")
    v.link,v.profile,v.rom,v.out=[p.resolve() for p in (v.link,v.profile,v.rom,v.out)]
    seal=json.loads((v.link/"link.json").read_text())
    exe=v.link/"registration"
    if seal["renderer_linked"] or sha(exe)!=seal["binary_sha256"]:
        raise ValueError("not the exact isolated link")
    files=[v.profile/n for n in ("boot-linked.bin","patches.bin","content.bin")]
    if [sha(p) for p in files]!=[seal["boot"],seal["patch"],"60fafb7ce3c56e0d209ad77657f42ace2c2159e06521ae23aa35cfff2de4fb3d"]:
        raise ValueError("incorrect sealed source inputs")
    with v.rom.open("rb") as f:
        import struct
        m,offset,size,count=struct.unpack("<8sQQQ",f.read(32))
        if m!=b"DMROMFS1" or count*24>size or size>8<<20 or offset+size!=v.rom.stat().st_size:
            raise ValueError("unqualified source container")
        f.seek(offset)
        if hashlib.sha256(f.read(size)).hexdigest()!="8a9e15953d2f3bc1c0514aed12afa1712efb4ba548f8fd4e4e5b8588bc89cd23":
            raise ValueError("unqualified Air full local image index")
    watched=[*files,exe,v.rom]
    def ids():
        return [(x.st_dev,x.st_ino,x.st_size,x.st_ctime_ns,x.st_mtime_ns) for p in watched if (x:=p.stat())]
    before=ids()
    if shutil.disk_usage('/').free<4*2**30:raise ValueError("internal headroom below 4 GiB")
    v.out.mkdir(mode=0o700)
    for n in ('home','tmp','user'):(v.out/n).mkdir(mode=0o700)
    env={'PATH':'/usr/bin:/bin','HOME':str(v.out/'home'),'CFFIXED_USER_HOME':str(v.out/'home'),
         'TMPDIR':str(v.out/'tmp'),'BB_JIT':'0','G3_AIR_WIDE_REGISTRATION':'exclusive-registration-only'}
    start=time.monotonic();path=v.out/'run.log'
    with path.open('w') as f:
        try: status=subprocess.run([exe,v.profile,v.rom,v.out/'user'],env=env,cwd=v.out,
               stdin=subprocess.DEVNULL,stdout=f,stderr=subprocess.STDOUT,timeout=15).returncode
        except subprocess.TimeoutExpired: status="timeout"
    out=receipt(status,path.read_text(errors='replace'),seal["profile"],before==ids(),seal.get("height",720))
    out.update(elapsed_seconds=round(time.monotonic()-start,3),link_sha256=seal['binary_sha256'])
    (v.out/'receipt.json').write_text(json.dumps(out,indent=2)+'\n')
    print(json.dumps(out))
    raise SystemExit(0 if out["registered"] else 5)
if __name__=='__main__':main()
