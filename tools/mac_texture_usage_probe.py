#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Read bounded native Metal 4 texture diagnostics, not quiet FPS summaries."""
from collections import defaultdict
import argparse
import json
from pathlib import Path
import re

PROC = re.compile(r"^G3 texuse (attach|end|span) F(\d+) e(\d+) (.*)$")
TRIGGER = re.compile(r"^G3 texuse trigger next-jobs=(\d+)\.\.(\d+)$")
GPU = re.compile(r"\[gpuprof\] F(\d+)\s+(\d+)\s+([\d.]+) us render")
NUMERIC = {"m", "s", "z", "pf", "use", "n", "load", "store", "resolve", "first", "count",
           "bytes", "limited", "images_unread", "segment", "reason", "draws", "dropped", "depth_explicit_discard"}

def decode(text):
    p = {}
    for item in text.split():
        name, value = item.split("=",1)
        p[name] = int(value) if name in NUMERIC else value
    return p

def parse(lines):
    origin = []
    out = defaultdict(lambda: {"attachments":[], "spans":[]})
    for line in lines:
        if m := TRIGGER.match(line):
            origin.append(tuple(map(int,m.groups())))
        elif m := PROC.match(line):
            kind, f,e,record=m.groups()
            row=out[int(f),int(e)]
            if kind=="attach":
                role,fields=record.split(" ",1)
                row["attachments"].append(dict(role=role,**decode(fields)))
            elif kind=="span":
                row["spans"].append(decode(record))
            else:
                row["end"]=decode(record)
        elif m := GPU.search(line):
            out[int(m[1]),int(m[2])]["gpu_us"]=float(m[3])
    if len(origin)!=1:
        raise ValueError(f"expected one bounded target-PSO trigger; got {origin}")
    first,last=origin[0]
    rows={(f-first,e):row for (f,e),row in out.items() if first<=f<=last and row["attachments"]}
    return origin[0], rows

def comparable_attachment(row):
    # Discard intentionally different usage and cross-process IDs. Keep
    # all role/layout/action data plus resource/view sharing topology.
    ids={}
    result=[]
    for p in row["attachments"]:
        r=dict(p)
        del r["use"]
        for k in ("root","view"):
            ids.setdefault(r[k],len(ids))
            r[k]=ids[r[k]]
        result.append(r)
    return result

def coverage(row):
    end = row.get("end") or {}
    total = end.get("draws")
    if type(total) is not int or total < 0:
        return False
    cursor = 0
    for span in row["spans"]:
        if (type(span.get("first")) is not int or span["first"] != cursor or
                type(span.get("count")) is not int or span["count"] <= 0):
            return False
        cursor += span["count"]
    return cursor == total


def rejection(a,b):
    why=[]
    if a.get("gpu_us",0)<=0 or b.get("gpu_us",0)<=0: why.append("missing unambiguous native GPU stamp")
    if comparable_attachment(a)!=comparable_attachment(b): why.append("attachment roles/layout/action/sharing differ")
    x,y=a.get("end"),b.get("end")
    if not x or not y or x["dropped"] or y["dropped"]: why.append("incomplete spans")
    elif x!=y: why.append("draws, cut or segment differ")
    s,t=a["spans"],b["spans"]
    if not coverage(a) or not coverage(b): why.append("incomplete/noncontiguous draw coverage")
    if not s or not t: why.append("no ordered adjacent PSO groups")
    if s!=t: why.append("ordered PSO/input summaries differ")
    if any(z["limited"] for z in (*s,*t)): why.append("bounded byte summary")
    if any(z["images_unread"] for z in (*s,*t)): why.append("real bound texture contents were not compared")
    return why

def compare(a,b):
    ta, xs=a
    tb, ys=b
    rows=[]
    for f,e in sorted(xs.keys() & ys.keys()):
        x,y=xs[f,e],ys[f,e]
        d=rejection(x,y)
        rows.append({"relative_job":f,"encoder":e,"exact_match":not d,"reject":d,
                     "gpu_us":[x.get("gpu_us"),y.get("gpu_us")],
                     "a":x,"b":y})
    return {"a_window":ta,"b_window":tb,"a_passes":len(xs),"b_passes":len(ys),"paired":rows,
            "exact_pairs":sum(x["exact_match"] for x in rows),
            "note":"GPU interval is the whole encoder, not the cost of one shader; raw texture data was not copied"}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("off",type=Path)
    ap.add_argument("on",type=Path)
    args=ap.parse_args()
    with args.off.open(errors="replace") as f: a=parse(f)
    with args.on.open(errors="replace") as f: b=parse(f)
    print(json.dumps(compare(a,b),indent=2))

if __name__=="__main__":
    main()
