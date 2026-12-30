"""Conservative audit of manually reviewed static world correspondences, not image synthesis."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct

FIT_BASELINE="11a0d8f2ba30669bff0389a2876347d38e91ad39cfe475cbba7c1a8263dee874"
MODES={"horplus":(1680,720,(200,0,1480,720),0),
       "vertplus":(1280,960,(0,120,1280,840),1)}

def png_extent(path):
    with path.open("rb") as f:b=f.read(24)
    if len(b)!=24 or b[:8]!=b"\x89PNG\r\n\x1a\n" or b[12:16]!=b"IHDR":
        raise ValueError("not PNG")
    return struct.unpack(">II",b[16:24])

def point(value,w,h):
    if not (isinstance(value,list) and len(value)==2 and
            all(type(x) in (int,float) and math.isfinite(x) for x in value) and
            0<=value[0]<w and 0<=value[1]<h):
        raise ValueError("outside exact pixel canvas")
    return tuple(value)

def compare(mode,shared,extra_world):
    w,h,(left,top,right,bottom),axis=MODES[mode]
    # Existing official fit has a 1024x576 active image centered within 1024x768.
    # Recover 720p coordinates only for comparison (do not alter either image).
    boxes=set()
    errors=[]
    names=set()
    for landmark in shared:
        label=landmark["name"]
        if not label or label in names:raise ValueError("duplicates aren't corroboration")
        names.add(label)
        x,y=point(landmark["reference"],1024,768)
        u,v=point(landmark["candidate"],w,h)
        if not 96<=y<672 or not (left<=u<right and top<=v<bottom):
            raise ValueError("landmark must be in both active overlap regions")
        # Use pixel centers, not normalized aspect-fill coordinates.
        ox=(x+.5)*1.25-.5
        oy=(y-96+.5)*1.25-.5
        boxes.add((ox>=640,oy>=360))
        errors.append(math.hypot(u-left-ox,v-top-oy))
    bands=set()
    for item in extra_world:
        label=item["name"]
        if not label or label in names:raise ValueError("duplicate extension feature")
        names.add(label)
        p=point(item["candidate"],w,h)
        p0=(left,top)[axis]
        p1=(right,bottom)[axis]
        if p[axis]<p0-6: bands.add("low")
        elif p[axis]>=p1+6: bands.add("high")
        else:raise ValueError("extension feature is within or near the common frustum")
    sufficient=len(errors)>=6 and len(boxes)==4
    rms=math.sqrt(sum(e*e for e in errors)/len(errors)) if errors else None
    peak=max(errors,default=None)
    core=bool(sufficient and rms is not None and rms<=6 and peak<=10)
    return dict(near_exact_camera=core,compared_landmarks=len(errors),quadrants=len(boxes),
                rms_pixels=rms,peak_pixels=peak,extension_bands=sorted(bands),
                geometry_candidate=core and len(bands)==2,manual_visual_review_required=True)

def main(a):
    w,h,_,_=MODES[a.mode]
    if png_extent(a.baseline)!=(1024,768) or png_extent(a.candidate)!=(w,h):
        raise ValueError("incorrect active reference or candidate canvas")
    with a.baseline.open("rb") as f:known=hashlib.file_digest(f,"sha256").hexdigest()
    if known!=FIT_BASELINE:raise ValueError("reference identity mismatch")
    pairs=json.loads(a.landmarks.read_text())
    print(json.dumps(compare(a.mode,pairs["static_same_world"],pairs["new_world"]),indent=2))

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mode",choices=MODES,required=True)
    for n in ("baseline","candidate","landmarks"):p.add_argument("--"+n,type=Path,required=True)
    main(p.parse_args())
