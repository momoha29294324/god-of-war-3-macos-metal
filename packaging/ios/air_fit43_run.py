"""One separately authorized, private stock 16:9-in-4:3 screenshot."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct
import sys

from air_wide_probe_link import sha

PAIR="7ac505034772a8ca48a704fa5a6527d0b68aaf8f19254e220ca95f6248dae53e"
GRAPHICS="558866e16e01102c276ecf8040ab55cbf3739f40cb7e6eb441353250c4a5507b"
ROM_INDEX="8a9e15953d2f3bc1c0514aed12afa1712efb4ba548f8fd4e4e5b8588bc89cd23"

class EngineGate:
    """Observe actual sustained native geometry intervals after intro input.
    This does not itself certify scene composition; inspect the one PNG.
    """
    def __init__(self):
        self.draws=None
        self.depth_peak=0
        self.last=0
        self.streak=0
    def feed(self,line,stage):
        g=re.fullmatch(r"Metal 4 geometry ([0-9.]+) draws, ([0-9.]+) folded clears, .*",line.rstrip())
        if g:
            self.draws=float(g[1])
            self.depth_peak=float(g[2])
            return None
        f=re.match(r"Host frame (\d+): rendered ",line)
        if not f:return None
        n=int(f[1])
        good=stage>=4 and n>=1500 and self.draws is not None and self.draws>=100 and self.depth_peak>0
        self.streak=(self.streak+1 if n==self.last+60 else 1) if good else 0
        self.last=n
        self.draws=None
        return n if self.streak==3 else None

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("link","rom","graphics","bundle","controller","out"):
        p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--authorize-one-fit43",action="store_true")
    p.add_argument("--verified-engine-scene",action="store_true")
    a=p.parse_args()
    if not a.authorize_one_fit43:raise ValueError("explicit exclusive offscreen authorization required")
    for k,v in vars(a).items():
        if isinstance(v,Path):setattr(a,k,v.resolve())
    pair=a.bundle/"Pair.plist"
    seal=json.loads((a.link/"link.json").read_text())
    binary=a.link/"capture43"
    if a.verified_engine_scene and not seal.get("engine_scene_opt_in"):raise ValueError("engine scene variant not sealed")
    if sha(binary)!=seal["host"] or not seal["no_audio_device"] or seal["game_run"] or sha(pair)!=PAIR or sha(a.graphics)!=GRAPHICS:
        raise ValueError("unqualified capture host or stock assets")
    with a.rom.open("rb") as f:
        m,offset,size,count=struct.unpack("<8sQQQ",f.read(32))
        if m!=b"DMROMFS1" or count!=3928 or count*24>size or offset+size!=a.rom.stat().st_size:
            raise ValueError("unqualified ROM index")
        f.seek(offset)
        if hashlib.sha256(f.read(size)).hexdigest()!=ROM_INDEX:raise ValueError("ROM index mismatch")
    if a.out.exists() or shutil.disk_usage("/").free<4*2**30:raise ValueError("fresh external output and disk headroom required")
    sys.path.insert(0,str(a.controller))
    import mac_battle
    if a.verified_engine_scene:
        class EngineController(mac_battle.Controller):
            def __init__(self,*args,**kwargs):
                super().__init__(*args,**kwargs)
                self.fit_gate=EngineGate()
                self.fit_wrote=False
            def feed(self,line):
                super().feed(line)
                if self.fit_wrote or self.error:return
                frame=self.fit_gate.feed(line,self.stage)
                if frame is not None:
                    p=self.directory/"g3-air-engine-scene-anchor.tmp"
                    p.write_text(f"{frame}\n",encoding="ascii")
                    p.replace(self.directory/"g3-air-engine-scene-anchor.txt")
                    self.fit_wrote=True
        mac_battle.Controller=EngineController
    stock=mac_battle.benchmark_environment
    mac_battle.benchmark_environment=lambda user,directory: stock(user,directory)|dict(
        HOME=str(user),CFFIXED_USER_HOME=str(user),TMPDIR=str(directory),G3_PSO_ARCHIVE="0",
        G3_PSO_MANIFEST="0",G3_AIR_CAPTURE_FIT43="one-verified-engine-scene-fit" if a.verified_engine_scene else "one-confirmed-first-battle-fit")
    watched=[binary,pair,a.graphics,a.rom,*[a.bundle/n for n in ("boot-linked.bin","content.bin","patches.bin")]]
    def ids():
        return [(x.st_dev,x.st_ino,x.st_size,x.st_mtime_ns,x.st_ctime_ns) for p in watched if (x:=p.stat())]
    before=ids()
    code=mac_battle.main(["run","--binary",str(binary),"--rom",str(a.rom),"--pair",str(pair),
        "--bundle",str(a.bundle),"--shaders",str(a.graphics),"--run-dir",str(a.out),
        "--credits-movie","--shadow-relative-census","--timeout","260","--note",
        "One private 4:3 PNG from stock Metal 4 16:9 first-battle aspect-fit, no audio device or physical window."])
    log=(a.out/"play.log").read_text(errors="replace")
    files=list(a.out.glob("*.png"))
    ok=False
    if len(files)==1 and files[0].name=="gow3-first-battle-fit-4x3.png" and before==ids():
        data=files[0].read_bytes()
        anchor=re.findall(rf"^AIR_FIT43_PNG source_frame=(\d+) {'engine' if a.verified_engine_scene else 'battle'}_anchor=(\d+) exact_fit=1$",log,re.M)
        fit=re.findall(r"^AIR_FIT43 source=1280x720 output=1024x768 content=1024x576 bars=96\+96 visible=(\d+) gpu=1$",log,re.M)
        ok=data[:8]==b"\x89PNG\r\n\x1a\n" and struct.unpack(">II",data[16:24])==(1024,768) and len(anchor)==len(fit)==1
    (a.out/"capture43-receipt.json").write_text(json.dumps(dict(ok=ok,controller_status=code,
         inputs_unchanged=before==ids(),png=files[0].name if ok else None,asset_hash=GRAPHICS,physical_display=False))+"\n")
    return 0 if ok else 5

if __name__=="__main__":raise SystemExit(main())
