"""Join a completed Hor+ producer trace to the native final source, not to its size."""
import json
import re
import sys

FINAL=re.compile(r"^AIR_NATIVE_HOR_LINEAGE anchor=(\d+) stage=fullscreen vs=6d2dc8a4d84593a1 ps=6d2dc8a47f6d9c23 dest=[^ ]+ input=(\d+)/(\d+)/(\d+)/(\d+)/1 ")
WRITER=re.compile(r"^AIR_NATIVE_HOR_UP anchor=(\d+) writer=(\d+) stage=([\w-]+) vs=(\w+) ps=(\w+) target=(\d+)/(\d+)/(\d+)/(\d+) load=(\d+) phase=([012]) y=(\d+) x197_200_1479_1482=(\d+),(\d+),(\d+),(\d+)$")

def join(lines):
    sources=set()
    pending={}
    for line in lines:
        a=FINAL.match(line)
        if a:
            sources.add(tuple(map(int,a.groups())))
        b=WRITER.match(line)
        if not b:
            continue
        anchor,serial,stage,vs,ps,root,span,epoch,fence,load,phase,y,*px=b.groups()
        key=(int(anchor),int(root),int(span),int(epoch))
        row=(int(phase),int(y))
        batch=pending.setdefault((key,int(serial),int(fence),stage,vs,ps,int(load)),{})
        value=tuple(map(int,px))
        if row in batch and batch[row]!=value:
            batch[row]=None
        else:
            batch[row]=value
    if len(sources)!=1:
        return dict(source=None, reason="source absent or ambiguous", writers=[])
    anchor,root,span,epoch,fence=next(iter(sources))
    if not (root and span):
        return dict(source=None, reason="source tracking not proved", writers=[])
    writers=[]
    for k,batch in sorted(pending.items()):
        key,serial,issued,stage,vs,ps,load=k
        if key!=(anchor,root,span,epoch) or issued>fence:
            continue
        if not all(batch.get((p,y)) is not None for p in (0,1) for y in (360,560)):
            continue
        writers.append(dict(serial=serial,fence=issued,stage=stage,vs=vs,ps=ps,load=load,
            before=[batch[(0,y)] for y in (360,560)],after=[batch[(1,y)] for y in (360,560)],
            input=[batch.get((2,y)) for y in (360,560)]))
    return dict(source=[anchor,root,span,epoch,fence],writers=writers)

if __name__=="__main__":
    with open(sys.argv[1]) as f:
        print(json.dumps(join(f),indent=2))
