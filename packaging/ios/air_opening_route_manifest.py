"""Offline manifest only: add original whole members corroborated by a qualified route."""
import json
import re
from pathlib import PurePosixPath

AMBIENT="EXEC/SOUNDS/STREAMS_PS4/POS-HORSEAMBIENCEEMITTERLOOPLCRLF-ANGLE.XVAG"
HORSE="EXEC/WAD/PS4_LE/R_POSHORSE00.WAD"
PATH=r"(?:EXEC|ENGLISH)/[A-Za-z0-9_./-]+"
FOUND=re.compile(r"DIAG ROMFS lookup /("+PATH+r"): found")
READ=re.compile(r"DIAG ROMFS read ([A-Za-z0-9_.-]+|"+PATH+r") offset=(\d+) result=(\d+) logical=(\d+)")

def strict(path):
    return re.fullmatch(PATH,path) and all(i not in ("",".","..") for i in path.split("/"))

def derive(trace,full,existing,receipt):
    """receipt is an independently already qualified route, not an input script."""
    if (receipt.get("seen_dodge_tutorial") is not True or receipt.get("stock_source_verified") is not True
        or not isinstance(receipt.get("sea_horse_anchor_line"),int)):
        raise ValueError("missing qualified genuine scene")
    if "DIAG ROMFS route trace overflow" in trace.splitlines():
        raise ValueError("route trace truncated; no packing allowed")
    opened={}
    stable={}
    for t,line in enumerate(trace.splitlines(),1):
        if (m:=FOUND.fullmatch(line)) and strict(m[1]):
            p=m[1];opened.setdefault(PurePosixPath(p).name,set()).add(p)
        if (m:=READ.fullmatch(line)):
            token,offset,actual,total=m[1],*map(int,m.groups()[1:])
            if total<=0 or actual<=0 or offset+actual>total:continue
            matches=opened.get(PurePosixPath(token).name,())
            if '/' in token:matches=set(matches)&{token}
            if len(matches)!=1:continue
            p=next(iter(matches))
            if full.get(p)!=total:continue
            stable.setdefault(p,[]).append(t)
    at=receipt["sea_horse_anchor_line"]
    if at<1 or HORSE not in stable or max(stable.get(AMBIENT,[0]))<at:
        raise ValueError("required horse and later exact ambience reads not proved")
    added={k:{"original_size":full[k],"observed_positive_reads":len(stable[k])}
           for k in sorted(set(stable)-set(existing))}
    if len(added)>300:raise ValueError("unbounded scene manifest: narrow validated observation")
    return added

if __name__=="__main__":
    import argparse
    from pathlib import Path
    a=argparse.ArgumentParser(description=__doc__)
    for key in ('trace','sizes','existing','receipt'):a.add_argument('--'+key,type=Path,required=True)
    v=a.parse_args()
    print(json.dumps(derive(v.trace.read_text(),json.loads(v.sizes.read_text()),
          v.existing.read_text().splitlines(),json.loads(v.receipt.read_text())),indent=2))
