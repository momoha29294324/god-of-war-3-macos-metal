#!/usr/bin/env python3
"""Read one diagnostic Play session; keep actual feedback and targets separate."""
import argparse
import json
import re
from collections import Counter, defaultdict

PREFIX=re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ ")
GAP=re.compile(r"guest-flip-gap scene=(\d+) prev=(\d+) next=(\d+) start_ns=(\d+) end_ns=(\d+)")
PSO=re.compile(r"pso-hitch kind=([a-z-]+) owner=(demand|warm) ok=[01] start_ns=(\d+) end_ns=(\d+) key=(?:none|[a-f0-9]{64})")


def union(spans):
    last=total=0
    for a,b in sorted(spans):
        total+=max(0,b-max(a,last))
        last=max(last,b)
    return total


def analyze(lines):
    cap=None
    launched=False
    pending=[]
    actual=defaultdict(list)
    targets=[]
    spans=[]
    gaps=[]
    limits=[]
    pipeline={}
    for raw in lines:
        line=PREFIX.sub("",raw.strip())
        if not line:
            continue

        code,*tokens=line.split()
        if code=="launch":
            if launched or cap is not None or pending or spans or gaps or actual or targets or limits or pipeline:
                raise ValueError("expected one process session")
            launched=True
        # A background transition prints cumulative counters. Keep the latest
        # snapshot of each kind, even when the slow-event trace is exhausted.
        if code in ("pso-archive-plan","pso-archive-prep","pso-archive-index",
                    "pso-archive-session","pso-compile-session","shader-live-session"):
            if tokens and all(re.fullmatch(r"\w+=\d+",t) for t in tokens):
                pipeline[code]={k:int(v) for k,v in (t.split("=") for t in tokens)}
        if code=="preplay-graphics":
            v=dict(t.split("=",1) for t in tokens)
            m=int(v["presentation-cap"])
            if cap is not None and cap!=m:
                raise ValueError("mixed presentation configurations")
            cap=m
        if code in ("present-pacing","present-actual-intervals","present-driver-targets"):
            v=dict(t.split("=",1) for t in tokens)
            if code=="present-pacing" and "new_source" in v:
                pending.append((cap,v))
            elif code=="present-actual-intervals":
                actual[(v["scene"],v["picture"])].append(v)
            elif code=="present-driver-targets":
                targets.append(v)
        if m:=PSO.fullmatch(line):
            a,b=map(int,m.groups()[2:])
            if 0<a<b:
                spans.append((a,b,m[2],m[1]))
        if m:=GAP.fullmatch(line):
            scene,prev,nxt,a,b=map(int,m.groups())
            if prev<nxt and 0<a<b:
                gaps.append((scene,prev,nxt,a,b))
        if code in ("guest-flip-gap-limit","pso-hitch-limit"):
            limits.append(line)
    windows=[]
    counts=defaultdict(Counter)
    keys=Counter((v["scene"],v["picture"]) for _,v in pending)
    for cap,v in pending:
        scene=v["scene"]
        sec=float(v["window_ms"])/1000
        confirmed,callbacks,new,repeat,unknown,copies=map(lambda k:int(v[k]),
           ("presented","callbacks","new_source","repeat_source","unknown_source","new_copied_sources"))
        label="insufficient or mixed evidence"
        supply=copies/sec if sec>0 else None
        output=new/sec if sec>0 else None
        if confirmed<2 or float(v["rate"])<0:
            label="insufficient positive presentation feedback"
        elif sec>=2 and confirmed*10>=callbacks*9 and confirmed<=callbacks and confirmed==new+repeat+unknown and not unknown:
            if cap==0 and supply<28 and output<28 and int(v["copied"])==int(v["attributed_copies"]):
                label="auto low copy supply"
            elif cap==30 and supply>=30 and output<28 and not repeat:
                label="fixed-30 output shortfall despite copy supply"
        counts[scene][label]+=1
        key=(scene,v["picture"])
        interval=actual.get(key,[])
        windows.append(dict(scene=scene,picture=v["picture"],cap=cap,callback_feedback=callbacks,positive=confirmed,
          confirmed_rate=float(v["rate"]),copy_supply_per_s=supply,new_source_per_s=output,classification=label,
          actual_intervals=interval[0] if keys[key]==1 and len(interval)==1 else None))
    overlap=[]
    for scene,prev,nxt,a,b in sorted(gaps,key=lambda g:g[3]):
        clipped=[(max(a,c),min(b,d),lane,kind) for c,d,lane,kind in spans if c<b and a<d]
        covered=lambda own:union((c,d) for c,d,lane,_ in clipped if own is None or own==lane)
        demand=defaultdict(list)
        for c,d,lane,kind in clipped:
            if lane=="demand":
                demand[kind].append((c,d))
        overlap.append(dict(scene=scene,prev=prev,next=nxt,span_ns=b-a,any_union_ns=covered(None),
                            demand_union_ns=covered("demand"),warm_union_ns=covered("warm"),
                            demand_by_stage_ns={k:union(v) for k,v in demand.items()}))
    return dict(windows=windows,classification_counts_by_scene=counts,driver_targets=targets,
                guest_flip_overlap=overlap,trace_limits=limits,pipeline_snapshots=pipeline)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("log")
    with open(p.parse_args().log,encoding="utf-8") as f:
        print(json.dumps(analyze(row for row in f if row.strip()),indent=2))
