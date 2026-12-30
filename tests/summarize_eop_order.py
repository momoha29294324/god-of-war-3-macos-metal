"""Read an already saved real-guest Mini observation. Never infer iPhone FPS."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re

PROBE = re.compile(r"^VideoOut guest-eop job=(\d+) accepted=(\d+) slot=(-?\d+) writerSlot=(\d+) "
                   r"storage=(\d+) write=(\d+) directMatch=([01])(?: retired=(\d+) open=(\d+))?$")
# Guest scanout and both profile markers are on the single serial VideoOut thread.
# Do not count approximate frame starts inferred from GNM flip submissions.
MARKER = re.compile(r"^Metal 4 scanout at (\d+):")

def summarize(run):
    summary=json.loads((run/"summary.json").read_text())
    if not summary["run_ok"] or not summary["measurement_complete"] or not summary["raw_720"]["complete"]:
        raise ValueError("Incomplete gameplay evidence")
    frames=summary["raw_720"]["frames"]
    lo,hi=frames[0]-59,frames[-1]
    probes=[]
    snapshots=[]
    draws={}
    phases={}
    aligned=set()
    for line in (run/"play.log").read_text(errors="replace").splitlines():
        if m:=PROBE.fullmatch(line):
            probes.append([int(x) if x is not None else None for x in m.groups()])
        if m:=re.fullmatch(r"G3 EOP snapshot job=\d+ key=\d+ slot=-?\d+ used=([01]) ok=([01])",line):
            if len(probes)!=len(snapshots)+1: raise ValueError("Snapshot outcomes are not serial")
            snapshots.append(tuple(map(int,m.groups())))
        if m:=re.fullmatch(r"G3 EOP draw-submit job=(\d+) slot=\d+ deferred=([01])",line):
            job,used=map(int,m.groups()); draws.setdefault(job,[]).append(used)
        if m:=re.fullmatch(r"G3 EOP draw-order job=(\d+) slot=\d+ linear=(-?\d+) words=\d+",line):
            job,op=map(int,m.groups()); phases.setdefault(job,[]).append(op)
        if m:=MARKER.match(line):
            n=int(m.group(1))
            if n!=len(probes): raise ValueError("Kernel scanout count does not align with probe lines")
            aligned.add(n)
    if not set(frames)<=aligned: raise ValueError("Missing serial scanout anchors")
    if len(probes)<hi: raise ValueError("Not enough observed scanouts")
    def quantify(rows):
        counts=Counter()
        for job,prefix,s,ws,g,v,ok,retired,active in rows:
            counts["total"]+=1
            if not job: counts["no_unique_eop"]+=1
            if not ok: continue
            assert job and job<=prefix and s==ws and g and v
            counts["direct_match"]+=1
            counts["equal_job_prefix" if job==prefix else "later_admitted"]+=1
            if retired is None: continue
            if retired>=prefix: counts["request_prefix_retired"]+=1
            if active: counts["worker_active"]+=1
            if retired>=prefix and not active: counts["retired_idle_snapshot"]+=1
            if retired==job==prefix and not active: counts["same_job_retired_idle_snapshot"]+=1
        return counts
    rows=probes[lo-1:hi]
    stats=dict(anchor=summary["anchor"],window=[lo,hi],all=quantify(probes),battle=quantify(rows),device="Mini")
    if snapshots:
        if len(snapshots)<hi or len(probes)-len(snapshots) not in (0,1):
            raise ValueError("Missing measured snapshot outcome")
        stats["tail_without_copy_outcome"]=len(probes)-len(snapshots)
        stats["battle_snapshot_reads"]=sum(used and ok for used,ok in snapshots[lo-1:hi])
        stats["all_snapshot_reads"]=sum(used and ok for used,ok in snapshots)
        stats["all_fallback_reads"]=sum(not used and ok for used,ok in snapshots)
        stats["failed_copies"]=sum(not ok for _,ok in snapshots)
    jobs={row[0] for row in rows if row[0]}
    if draws:
        stats["all_registered_nonindexed_draws"]=sum(map(len,draws.values()))
        stats["all_delegated_waits"]=sum(sum(a) for a in draws.values())
        stats["battle_matched_jobs"]=len(jobs)
        stats["battle_registered_nonindexed_draws"]=sum(len(draws.get(j,())) for j in jobs)
        stats["battle_delegated_waits"]=sum(sum(draws.get(j,())) for j in jobs)
    if phases:
        stats["battle_draw_lookahead"]=dict(Counter(op for j in jobs for op in phases.get(j,())))
    return stats
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    print(json.dumps(summarize(parser.parse_args().run),indent=2))
