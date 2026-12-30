"""Scoped in-engine QA controls; the operator must actually inspect each preview."""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile

from air_gaia_checkpoint import stage_dirs

PREVIEW=re.compile(r"^AIR_GAIA_PREVIEW id=(\d+) frame=(\d+) diagnostic_only=1$",re.M)
CHECKPOINT="AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1"
ORDER=("skip-credits","highlight-load","select-load","capture-scene")
PAD={"skip-credits":"2000 3","highlight-load":"40 3","select-load":"2000 3"}

def atomic_new(path,data):
    fd,temp=tempfile.mkstemp(prefix=".qa-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="ascii") as f:f.write(data)
        os.link(temp,path)
    finally:
        os.unlink(temp)

def issue(out,action,preview=None):
    if out.resolve()!=out or out.parent not in stage_dirs() or not out.name.startswith("capture43-gaia-headless-"):
        raise ValueError("outside dedicated headless sandbox")
    if (out/"receipt.json").exists() or not (out/"headless-control-ready.json").is_file():
        raise ValueError("not an admitted live QA directory")
    log=(out/"play.log").read_text(errors="replace")
    marks=list(PREVIEW.finditer(log))
    if action=="preview":
        if len(marks)>=8:raise ValueError("preview budget exhausted")
        atomic_new(out/"gaia-menu-picture.request","")
        return
    if action=="unmask-world":
        ready=json.loads((out/"headless-control-ready.json").read_text())
        if not ready.get("vertplus_composite") or CHECKPOINT not in log or not marks or (
            int(marks[-1][1])!=preview or not (out/f"gaia-observe-{preview:02}.png").is_file()
            or not (out/".gaia-action-2.json").is_file()):
            raise ValueError("exact witnessed world required before enabling the single final-pass correction")
        atomic_new(out/"gaia-vertplus-before.json",json.dumps(dict(preview=preview))+"\n")
        atomic_new(out/"gaia-vertplus-world.request","")
        return
    if action in ("trace-menu","trace-natural-menu","trace-world"):
        ready=json.loads((out/"headless-control-ready.json").read_text())
        world=action=="trace-world"
        natural=action=="trace-natural-menu"
        if natural and not ready.get("glyph_roi"):
            raise ValueError("natural menu observation only admitted in isolated glyph audit")
        gate=ready.get("world_trace") if world else ready.get("menu_trace")
        if not gate or not marks or int(marks[-1][1])!=preview or not (
            out/f"gaia-observe-{preview:02}.png").is_file() or not (out/".gaia-action-0.json").is_file():
            raise ValueError("arm only from an actually inspected stock menu/world frame")
        if world and (CHECKPOINT not in log or not (out/".gaia-action-2.json").is_file()):
            raise ValueError("exact Gaia payload must already be read")
        atomic_new(out/"gaia-ui-trace-armed.json",json.dumps(dict(preview=preview,world=world,natural_title=natural))+"\n")
        atomic_new(out/"gaia-ui-trace.request","")
        return
    if action in ("focus-preview","highlight-load-gated","select-load-gated"):
        if not marks or int(marks[-1][1])!=preview:
            raise ValueError("focus requires actual newest nav frame")
        ready=json.loads((out/"headless-control-ready.json").read_text())
        width,height=ready.get("canvas",(0,0))
        if height!=720 or width not in (1280,1680):
            raise ValueError("focus only for stock/Hor+ sealed canvases")
        from air_gaia_focus import verify
        focus=verify(out/f"gaia-observe-{preview:02}.png",width)
        print(json.dumps(focus))
        if action=="focus-preview": return
        expected="new-game" if action=="highlight-load-gated" else "load"
        if focus["focus"]!=expected:
            raise ValueError("did not verify the stock initial/selected LOAD focus; no input sent")
        action="highlight-load" if expected=="new-game" else "select-load"
    if action not in ORDER or not marks or int(marks[-1][1])!=preview:
        raise ValueError("inspect and bind to the newest actual frame")
    if not (out/f"gaia-observe-{preview:02}.png").is_file():
        raise ValueError("observation image missing")
    index=ORDER.index(action)
    required=[out/f".gaia-action-{i}.json" for i in range(index+1)]
    if index and not required[index-1].is_file():raise ValueError("stock input phase order")
    if index and preview<=json.loads(required[index-1].read_text())["preview"]:
        raise ValueError("a new visual observation is required")
    if action=="capture-scene":
        ready=json.loads((out/"headless-control-ready.json").read_text())
        if ready.get("vertplus_composite"):
            before=json.loads((out/"gaia-vertplus-before.json").read_text())["preview"]
            if preview<=before or not re.search(r"^AIR_NATIVE_VERTPLUS_COMPOSITE .* stock_draw_queued=1$",log,re.M):
                raise ValueError("fresh reviewed post-correction preview with actual draw required")
        if CHECKPOINT not in log:raise ValueError("exact stock payload has not been read")
        target=out/"gaia-fit43-after-scene.request"
    else:
        if "Runtime: SaveDataDialog list: chose AUTOSAVE" in log:raise ValueError("already loaded")
        target=out/"pad.txt"
    # Each command is a conscious operator assertion about a current rendered
    # QA frame, never an automatic guess from time or title shader IDs.
    atomic_new(required[index],json.dumps(dict(action=action,preview=preview))+"\n")
    atomic_new(target,PAD[action]+"\n" if action in PAD else "")

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("out",type=Path)
    p.add_argument("action",choices=("preview","trace-menu","trace-natural-menu","trace-world","unmask-world","focus-preview","highlight-load-gated","select-load-gated",*ORDER))
    p.add_argument("--visually-verified-preview",type=int)
    a=p.parse_args()
    issue(a.out,a.action,a.visually_verified_preview)
