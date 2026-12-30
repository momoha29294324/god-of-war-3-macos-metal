"""Opt-in real title Play focus witness. Never infers focus from elapsed time."""
import hashlib
from pathlib import Path
import subprocess

from air_gaia_checkpoint import stage_dirs
REFERENCE = {
    "new-game": ("gaia-observe-02.png", "fe4b66589a1128c1af4ec58a135a01faea9dee80c571966d26543f0cb2b4d05c"),
    "load": ("gaia-observe-03.png", "ad14643c011f81e508feca52640318a696e7e499c1e0195d30147733aa269440"),
}
# Every state matches four actual labels, including two unchanged guards.
BOX = ((143,219,303,243), (143,248,225,274), (142,279,248,301), (142,310,285,332))
FFMPEG = "/opt/homebrew/bin/ffmpeg"

def rgb(path, width):
    if width not in (1280,1680) or path.is_symlink() or not path.is_file():
        raise ValueError("expected a real isolated title preview")
    with path.open("rb") as f:
        h=f.read(24)
    if len(h)!=24 or h[:8]!=b"\x89PNG\r\n\x1a\n" or h[12:16]!=b"IHDR" or (
        int.from_bytes(h[16:20],"big"),int.from_bytes(h[20:24],"big"))!=(width,720):
        raise ValueError("wrong native capture dimensions")
    decoded=subprocess.run([FFMPEG,"-v","error","-noautorotate","-i",str(path),
                           "-map","0:v:0","-an","-frames:v","1","-pix_fmt","rgb24","-f","rawvideo","-"],
                           check=True,capture_output=True,timeout=5).stdout
    if len(decoded)!=width*720*3:
        raise ValueError("incomplete actual capture")
    return decoded

def mask(data,width,box,kind):
    x0,y0,x1,y1=box
    dx=(width-1280)//2
    out=set()
    for y in range(y0,y1):
        for x in range(x0,x1):
            p=3*(y*width+x+dx)
            r,g,b=data[p:p+3]
            yes=(r>=112 and g>=62 and b>=27 and r>g+16 and g>b+12 and r<2*g) if kind=="gold" else (
                r>=100 and g<=36 and b<=36 and r>=2*g and r>=2*b)
            if yes: out.add((x,y))
    return out

def verify(path,width):
    base=stage_dirs()[0]/"capture43-gaia-headless-v2-first"
    live=rgb(path,width)
    admissible=[]
    details={}
    for state,(name,pin) in REFERENCE.items():
        ref=base/name
        if ref.is_symlink() or hashlib.sha256(ref.read_bytes()).hexdigest()!=pin:
            raise ValueError("stock focus reference changed")
        ref_pixels=rgb(ref,1280)
        kinds=("gold","red","red","red") if state=="new-game" else ("red","gold","red","red")
        scores=[]
        for box,kind in zip(BOX,kinds):
            a=mask(ref_pixels,1280,box,kind)
            b=mask(live,width,box,kind)
            scores.append(len(a & b)/len(a | b) if a and b else 0.0)
        details[state]=[round(s,4) for s in scores]
        if min(scores)>=.72:
            admissible.append(state)
    return dict(focus=admissible[0] if len(admissible)==1 else None,
                condition="four_visible_stock_title_labels", scores=details)
