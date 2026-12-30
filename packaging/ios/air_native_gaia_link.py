"""Offline-only link of full-stock Air native Gaia diagnostics."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess

from air_wide_probe_link import sha
from native import REPO

GAIA="3ad265cf3dcadcbb63ffcfb82791a0f80de15b7638b787c03bf782a3c7492c9a"
REGS={(1680,720):"4f58e60497ee1b52e91ad87bbd96d0f6e5ae706d0f5ca53ae2002aabcb72f534",
      (1280,960):"536c06264acb925489049c0f2cf2e5913add0a0cc44769b110b2f42cb87c0b32"}
GRAPHICS="558866e16e01102c276ecf8040ab55cbf3739f40cb7e6eb441353250c4a5507b"

def commands(path):
    return [shlex.split(line) for line in (path/"commands.txt").read_text().splitlines()]

def replace_compile(cmd, source, out, flags):
    cmd=list(cmd)
    if len(cmd)<5 or cmd[-2]!="-o" or cmd[-4]!="-c":
        raise ValueError("Unexpected native compile recipe")
    # Keep donor compiler and SDK flags, but use this checkout's renderer ABI.
    ios=REPO/"packaging/ios"
    args=cmd[1:-4]
    for i,arg in enumerate(args):
        if i and args[i-1]=="-include" and Path(arg).name=="Screen.h":
            args[i]=str(ios/"Screen.h")
    return [cmd[0],*flags,"-I"+str(ios),"-I"+str(REPO),"-I"+str(REPO/"src"),
            *args,"-c",str(source),"-o",str(out)]

def compile_replay_probe(gaia_seal,commands,out,scoped,run,flags):
    donor=next(Path(x) for x in commands[-1] if Path(x).name=="MetalReplay.m.o")
    meta=json.loads(donor.with_name("MetalReplay.m.inputs.json").read_text())
    if sha(donor)!=gaia_seal["objects"][donor.name] or meta["object"]!=gaia_seal["objects"][donor.name]:
        raise ValueError("MetalReplay compile metadata does not describe the sealed provider")
    native_flags=meta["inputs"]["flags"]
    native_flags=["-I"+str(REPO/"packaging/ios") if f.startswith("-I") and f.endswith("/packaging/ios") else f for f in native_flags]
    scoped[donor.name]=out/donor.name
    run([*native_flags,*flags,"-c",str(REPO/"packaging/ios/MetalReplay.m"),"-o",str(scoped[donor.name])])

def build(gaia,native,out,padded=False,ui_trace=False,ui_bindings=False,world_roles=False,vertplus_composite=False,hor_spots=False,glyph_roi=False,glyph_ps_abi=False):
    g=json.loads((gaia/"link.json").read_text())
    n=json.loads((native/"link.json").read_text())
    w,h=n["profile"],n.get("height",720)
    if g["host"]!=GAIA or sha(gaia/"capture43")!=GAIA or g["graphics"]!=GRAPHICS or not (
        g["gaia_headless"] and g["checkpoint_reader"] and g["no_audio_device"] and not g["game_run"]):
        raise ValueError("Unqualified Gaia donor")
    if n["binary_sha256"]!=REGS[(w,h)] or sha(native/"registration")!=REGS[(w,h)] or n["renderer_linked"]:
        raise ValueError("Unqualified native registration donor")
    ng,gg=commands(native),commands(gaia)
    aot={Path(x).name:Path(x) for x in ng[-1] if Path(x).name in n["aot"]}
    if len(aot)!=37 or any(sha(v)!=n["aot"][k] for k,v in aot.items()):
        raise ValueError("Unsealed native AOT cohort")
    output=(out/"native-gaia").resolve()
    out.mkdir(mode=0o700)
    (out/"tmp").mkdir(mode=0o700)
    if padded and (w,h)!=(1680,720):raise ValueError("padded dual proved only for actual Hor+ 1680")
    proof=["-DG3_AIR_NATIVE_DUAL_PADDED_PROOF=1"] if padded else []
    if ui_trace:proof.append("-DG3_AIR_NATIVE_UI_TRACE=1")
    if world_roles:
        if not ui_trace or (w,h)!=(1280,960):raise ValueError("world roles use the loaded Vert+ witness only")
        proof.append("-DG3_AIR_NATIVE_WORLD_ROLES=1")
    if ui_bindings:
        if not ui_trace:raise ValueError("binding capture needs reviewed title frame trace")
        proof.append("-DG3_AIR_NATIVE_UI_BINDINGS=1")
    if vertplus_composite:
        if (w,h)!=(1280,960) or padded:raise ValueError("only exact Vert+ composite has proof")
        proof.append("-DG3_AIR_NATIVE_VERTPLUS_COMPOSITE=1")
    if hor_spots:
        if (w,h)!=(1680,720) or not ui_trace or not ui_bindings:
            raise ValueError("spots need exact Hor+ requested menu geometry and bindings")
        proof.append("-DG3_AIR_NATIVE_HORPLUS_SPOTS=1")
    if glyph_roi:
        if (w,h)!=(1680,720) or not ui_trace or not ui_bindings or hor_spots:
            raise ValueError("glyph proof must be its own native menu trace")
        proof.append("-DG3_AIR_GLYPH_ROI=1")
    if glyph_ps_abi:
        if (w,h)!=(1680,720) or not glyph_roi or not padded:
            raise ValueError("fragment ABI candidate requires exact padded Hor+ glyph host")
        proof.append("-DG3_AIR_GLYPH_PS_ABI=1")
    flow="-DG3_AIR_NATIVE_STOCK_FLOW=1"
    dims=[f"-DG3_AIR_WIDE_WIDTH={w}",f"-DG3_AIR_WIDE_HEIGHT={h}"]
    scoped={}
    env=dict(os.environ,TMPDIR=str(out/"tmp"),CLANG_MODULE_CACHE_PATH=str(out/"tmp"/"clang-modules"))
    def run(argv):
        with (out/"commands.txt").open("a") as f:f.write(shlex.join(argv)+"\n")
        subprocess.run(argv,check=True,env=env,cwd=REPO)
    for name,src,recipe,flags in (
        ("runtime_memory.c.o","src/runtime_memory.c",ng,[flow]),
        ("Submit.c.o","packaging/ios/Submit.c",ng,[flow]),
        ("Bootstrap.c.o","packaging/ios/Bootstrap.c",ng,[flow,"-DG3_AIR_GAIA_HEADLESS=1"]),
        ("Screen.m.o","packaging/ios/Screen.m",gg,[flow,*dims]),
        ("ios_play.m.o","tests/ios_play.m",gg,[flow,*dims]),
    ):
        old=next(c for c in recipe[:-1] if Path(c[-1]).name==name)
        scoped[name]=out/name
        run(replace_compile(old,REPO/src,scoped[name],[*flags,*proof]))
    if hor_spots or glyph_roi:
        compile_replay_probe(g,gg,out,scoped,run,proof)
    cmd=[]
    seen=set()
    for arg in gg[-1]:
        p=Path(arg)
        name=p.name
        if name in scoped:
            arg=str(scoped[name])
        elif name in aot:
            arg=str(aot[name])
            seen.add(name)
        elif name in g["objects"]:
            if sha(p)!=g["objects"][name]:raise ValueError(f"Unsealed stock provider: {name}")
        elif name=="capture43.map":
            arg=str(out/"native-gaia.map")
        elif name=="capture43":
            arg=str(output)
        elif arg.startswith("-Wl,-map,"):
            arg=f"-Wl,-map,{out/'native-gaia.map'}"
        cmd.append(arg)
    if seen!=set(aot):raise ValueError("Stock linker did not consume all 37 exact AOT inputs")
    if any(str(gaia/"capture43.map") in a for a in cmd):raise ValueError("donor map is immutable")
    run(cmd)
    receipt=dict(host=sha(output),gaia=GAIA,graphics=GRAPHICS,native=REGS[(w,h)],width=w,height=h,
                 boot=n["boot"],patch=n["patch"],aot=n["aot"],scoped={k:sha(v) for k,v in scoped.items()},
                 game_run=False,no_audio_device=True,stock_full_provider=True,native_dual_padded=padded,ui_trace=ui_trace,ui_bindings=ui_bindings,world_roles=world_roles,vertplus_composite=vertplus_composite,hor_spots=hor_spots,glyph_roi=glyph_roi,glyph_ps_abi=glyph_ps_abi)
    (out/"link.json").write_text(json.dumps(receipt,indent=2)+"\n")
    print(receipt["host"])

def build_stock_ui(gaia,out,ui_bindings=False,glyph_roi=False):
    """Same real stock 16:9 Gaia comparison, changing only trace call sites."""
    g=json.loads((gaia/"link.json").read_text())
    if (g["host"]!=GAIA or sha(gaia/"capture43")!=GAIA or g["graphics"]!=GRAPHICS or
        not g["gaia_headless"] or not g["checkpoint_reader"] or not g["no_audio_device"] or g["game_run"]):
        raise ValueError("Unqualified exact stock Gaia donor")
    gg=commands(gaia)
    out.mkdir(mode=0o700)
    (out/"tmp").mkdir(mode=0o700)
    env=dict(os.environ,TMPDIR=str(out/"tmp"),CLANG_MODULE_CACHE_PATH=str(out/"tmp"/"clang-modules"))
    def run(argv):
        with (out/"commands.txt").open("a") as f:f.write(shlex.join(argv)+"\n")
        subprocess.run(argv,check=True,env=env,cwd=REPO)
    scoped={}
    for name,source in (("Screen.m.o","packaging/ios/Screen.m"),("ios_play.m.o","tests/ios_play.m")):
        recipe=next(c for c in gg[:-1] if Path(c[-1]).name==name)
        scoped[name]=out/name
        run(replace_compile(recipe,REPO/source,scoped[name],["-DG3_AIR_NATIVE_UI_TRACE=1",*(["-DG3_AIR_NATIVE_UI_BINDINGS=1"] if ui_bindings else []),
            *(["-DG3_AIR_GLYPH_ROI=1"] if glyph_roi else [])]))
    if glyph_roi:
        compile_replay_probe(g,gg,out,scoped,run,["-DG3_AIR_GLYPH_ROI=1"])
    binary=out/"stock-gaia-ui-trace"
    aot={}
    cmd=[]
    for arg in gg[-1]:
        name=Path(arg).name
        if name in scoped:
            arg=str(scoped[name])
        elif name in g["objects"]:
            digest=sha(Path(arg))
            if digest!=g["objects"][name]:raise ValueError(f"Unsealed stock input: {name}")
            if name.startswith("recomp"):aot[name]=digest
        elif name=="capture43.map":
            arg=str(out/"stock-gaia-ui-trace.map")
        elif name=="capture43":
            arg=str(binary)
        elif arg.startswith("-Wl,-map,"):
            arg=f"-Wl,-map,{out/'stock-gaia-ui-trace.map'}"
        cmd.append(arg)
    if len(aot)!=37 or any(str(gaia/"capture43.map") in arg for arg in cmd):
        raise ValueError("Stock control provenance or path guard")
    run(cmd)
    r=dict(host=sha(binary),gaia=GAIA,graphics=GRAPHICS,width=1280,height=720,aot=aot,
           scoped={k:sha(v) for k,v in scoped.items()},game_run=False,no_audio_device=True,ui_trace=True,ui_bindings=ui_bindings,glyph_roi=glyph_roi)
    (out/"link.json").write_text(json.dumps(r,indent=2)+"\n")
    print(r["host"])

if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__)
    for k in ("gaia","out"):a.add_argument("--"+k,type=Path,required=True)
    a.add_argument("--native",type=Path)
    a.add_argument("--stock-ui-control",action="store_true")
    a.add_argument("--padded-dual",action="store_true")
    a.add_argument("--ui-trace",action="store_true")
    a.add_argument("--ui-bindings",action="store_true")
    a.add_argument("--world-roles",action="store_true")
    a.add_argument("--vertplus-composite",action="store_true")
    a.add_argument("--hor-spots",action="store_true")
    a.add_argument("--glyph-roi",action="store_true")
    a.add_argument("--glyph-ps-abi",action="store_true")

    o=a.parse_args()
    if o.glyph_roi and not o.ui_bindings: raise ValueError("glyph ROI requires authorized UI binding audit")
    if o.stock_ui_control:
        if o.native or o.padded_dual or o.glyph_ps_abi:raise ValueError("stock UI control cannot select a native play profile")
        build_stock_ui(o.gaia.resolve(),o.out.resolve(),o.ui_bindings,o.glyph_roi)
    else:
        if not o.native:raise ValueError("native profile required")
        build(o.gaia.resolve(),o.native.resolve(),o.out.resolve(),o.padded_dual,o.ui_trace,o.ui_bindings,o.world_roles,o.vertplus_composite,o.hor_spots,o.glyph_roi,o.glyph_ps_abi)
