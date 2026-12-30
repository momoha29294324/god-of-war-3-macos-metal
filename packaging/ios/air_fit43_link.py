"""Offline incremental 4:3 host; no normal Play changes and never launch it."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess

from air_wide_probe_link import sha
from native import REPO, compiler
from play_deps import shader_libraries

def link(donor, source, deps, graphics, out, checkpoint_reader=False, wide1680_fixture=False,gaia_headless=False):
    if gaia_headless and (not checkpoint_reader or wide1680_fixture):
        raise ValueError("headless Gaia requires exclusive exact reader")
    stock="558866e16e01102c276ecf8040ab55cbf3739f40cb7e6eb441353250c4a5507b"
    if sha(graphics)!=stock: raise ValueError("Unexpected stock graphics image")
    receipt=json.loads((donor/"shader-image.json").read_text())
    if receipt["sha256"]!=stock or sha(donor/"play-test")!=receipt["binary"]:
        raise ValueError("Donor binary or graphics receipt changed")
    out.mkdir(mode=0o700)
    (out/"tmp").mkdir(mode=0o700)
    for sub in ("src","packaging","tests"): (out/sub).mkdir()
    (out/"packaging/ios").mkdir()
    (out/"src/runtime_pad_types.h").symlink_to(source/"src/runtime_pad_types.h")
    env=dict(os.environ,TMPDIR=str(out/"tmp"),CLANG_MODULE_CACHE_PATH=str(out/"tmp/modules"))
    def run(cmd):
        with (out/"commands.txt").open("a") as f:f.write(shlex.join(map(str,cmd))+"\n")
        subprocess.run(cmd,env=env,check=True)
    def replace(sub,name):
        old=(source/sub/name).read_text()
        own=(REPO/sub/name).read_text()
        if name=="Screen.h":
            token="@property(nonatomic, readonly) G3Display display;"
            if old.count(token)!=1:raise ValueError("unknown donor Screen ABI")
            return old.replace(token,token+"\n- (NSData *)airCaptureStockFit43:(id<MTLTexture>)source error:(NSError **)error;" + ("\n- (BOOL)airWide1680AllocationProof;" if wide1680_fixture else ""),1)
        if name=="Screen.m":
            helper="static BOOL encodeVideoOutBlank("+own.split("static BOOL encodeVideoOutBlank(",1)[1].split("- (G3FlipResult)scanout:",1)[0]
            block="#if TARGET_OS_OSX && G3_AIR_CAPTURE_FIT43"+own.split("#if TARGET_OS_OSX && G3_AIR_CAPTURE_FIT43",1)[1].split("- (void)mtkView:",1)[0]
            token="- (void)mtkView:(MTKView *)view drawableSizeWillChange:"
            old=old.replace(token,helper+block+token,1)
            if wide1680_fixture:
                start="#if TARGET_OS_OSX && G3_AIR_WIDE_1680_ADAPTER"
                end="- (G3Display)display {"
                if old.count(end)!=1 or own.count(start)!=1:raise ValueError("unknown stock allocation ABI")
                old=old.replace(end,start+own.split(start,1)[1].split(end,1)[0]+end,1)
            return old
        if name=="ios_play.m":
            start="#if G3_AIR_CAPTURE_FIT43\n#if G3_AIR_GAIA_HEADLESS"
            block=start+own.split(start,1)[1].split("void g3_host_frame(",1)[0]
            token="void g3_host_frame("
            old=old.replace(token,'#include "AirFit43Pixels.h"\n'+block+token,1)
            suffix=old.index(token)
            observer="\n    airGaiaObserveFrame(image,rendered);" if gaia_headless else ""
            old=old[:suffix]+old[suffix:].replace("    ++frames;","    ++frames;"+observer+"\n    if (airCaptureFit43(image,rendered)) return;",1)
            start='#if G3_AIR_CAPTURE_FIT43\n        const char *preflight='
            stop='        NSLog(@"Mac Metal 4 ready'
            proof=start+own.split(start,1)[1].split('        airGaiaTiming("screen_ready");',1)[0]
            if old.count(stop)!=1:raise ValueError("donor does not expose expected startup boundary")
            old=old.replace(stop,proof+stop,1)
            if wide1680_fixture:
                # Require exactly the standalone no-guest fixture option.
                # Unknown or omitted options must never fall into normal Play.
                gate='        if (argc!=6) return 2;'
                if old.count(gate)!=1:raise ValueError("unknown fixture main boundary")
                old=old.replace(gate,gate+"""
        const char *allocation=getenv("G3_AIR_1680_FIXED_TARGET_FIXTURE");
        if (!allocation || strcmp(allocation,"exclusive-resource-allocation-no-guest") ||
            getenv("G3_MAC_WINDOW") || getenv("G3_AIR_GAIA_VISIBLE") ||
            getenv("G3_AIR_CAPTURE_FIT43") || getenv("G3_AIR_CAPTURE_FIT43_PREFLIGHT")) return 2;""",1)
                old=old.replace(stop,"""        const BOOL allocated=[screen airWide1680AllocationProof];
        fflush(NULL);
        return allocated ? 0 : 6;
"""+stop,1)
            if gaia_headless:
                gate='        if (argc!=6) return 2;'
                if old.count(gate)!=1:raise ValueError("unknown headless Gaia main")
                old=old.replace(gate,gate+"""
        const char *gaiaHeadless=getenv("G3_AIR_GAIA_HEADLESS");
        if (!gaiaHeadless || strcmp(gaiaHeadless,"exact-isolated-autosave-dialog-once") ||
            getenv("G3_MAC_WINDOW") || getenv("G3_AIR_GAIA_VISIBLE") || !getenv("G3_BENCH_NO_AUTO_CAPTURE") ||
            getenv("G3_AIR_CAPTURE_FIT43") || getenv("G3_AIR_CAPTURE_FIT43_PREFLIGHT") ||
            !getenv("G3_AIR_CHECKPOINT_EXPECTED")) return 2;""",1)
            if checkpoint_reader:
                timing_begin="static void airGaiaTiming("
                main_begin="int main("
                helper=timing_begin+own.split(timing_begin,1)[1].split(main_begin,1)[0]
                if old.count(main_begin)!=1:raise ValueError("unknown isolated main")
                old=old.replace(main_begin,helper+main_begin,1)
                for token,stage,after in (
                    ("        setvbuf(stdout,NULL,_IOLBF,0);","main_entry",True),
                    ("        NSDictionary *assets=G3ReadVolumesWithBundle","mount_begin",False),
                    ("        G3Screen *screen=[G3Screen new];","mount_verified",False),
                    ("        if (![screen prepare:assets error:&error])","screen_prepare_begin",False),
                    ('        NSLog(@"Mac Metal 4 ready',"screen_ready",False),
                    ("            int result=runWindow(screen,pins,argv);","window_dispatch",False)):
                    if old.count(token)!=1:raise ValueError("unknown isolated timing boundary: "+stage)
                    stamp=token[:len(token)-len(token.lstrip())]+f'airGaiaTiming("{stage}");'
                    old=old.replace(token,token+"\n"+stamp if after else stamp+"\n"+token,1)
                for first,last in (
                    ("static BOOL interactive;","static _Atomic bool windowClosed;"),
                    ("    if ([self.fpsHUD consumeKeyDown:event]) return;","    if ((event.modifierFlags"),
                    ('    host.window.title=@"God of War III — Metal 4";',"    host.window.delegate="),
                    ("        screen.orderedPresentationSink=interactive;","        // Replay caches")):
                    fragment=first+own.split(first,1)[1].split(last,1)[0]
                    if old.count(first)!=1:raise ValueError("unknown isolated menu host")
                    end=old.index(last,old.index(first))
                    old=old[:old.index(first)]+fragment+old[end:]
            return old
        if name=="Controller.m":
            start=old.index("static GCExtendedGamepad *currentPad(void)")
            end=old.index("\n}",start)+2
            return (old[:start]+"static GCExtendedGamepad *currentPad(void) { return nil; }"+old[end:]).replace("    (void)GCController.controllers;","    /* Private offscreen host never enumerates physical controllers. */")
        raise ValueError(name)
    (out/"packaging/ios/AirFit43Pixels.h").symlink_to(REPO/"packaging/ios/AirFit43Pixels.h")
    header=out/"packaging/ios/Screen.h"
    header.write_text(replace(Path("packaging/ios"),"Screen.h"))
    altered={}
    cohort=[("renderer","packaging/ios","Screen.m"),("renderer","tests","ios_play.m"),
                          ("renderer","packaging/ios","Controller.m"),("runtime","src","runtime_audio.c"),
                          ("runtime","tests","air_wide_no_device.c")]
    if checkpoint_reader:cohort.append(("runtime","src","runtime_file.c"))
    if gaia_headless:cohort.append(("runtime","src","runtime_services.c"))
    for kind,sub,name in cohort:
        dest=out/sub/name
        meta_name="Audio.c" if name=="air_wide_no_device.c" else name
        meta=json.loads((donor/f"play-{kind}"/(meta_name+".inputs.json")).read_text())
        flags=meta["inputs"]["flags"]
        obj=donor/f"play-{kind}"/(meta_name+".o")
        if not obj.is_file(): raise FileNotFoundError(obj)
        if name in ("runtime_audio.c","air_wide_no_device.c"):
            dest.write_text((REPO/sub/name).read_text())
            extra=["-DG3_AIR_WIDE_FIRST_RECT=1","-I"+str(REPO/"packaging/ios")]
        elif name in ("runtime_file.c","runtime_services.c"):
            dest.write_text((REPO/sub/name).read_text())
            extra=["-DG3_AIR_CHECKPOINT_READ=1","-I"+str(REPO)]
            if gaia_headless:extra.append("-DG3_AIR_GAIA_HEADLESS=1")
        else:
            dest.write_text(replace(Path(sub),name))
            extra=["-DG3_AIR_CAPTURE_FIT43=1","-I"+str(header.parent)]
            if wide1680_fixture:extra.append("-DG3_AIR_WIDE_1680_ADAPTER=1")
        if name=="ios_play.m": extra+=["-include",str(header)] + (["-DG3_AIR_CHECKPOINT_READ=1"] if checkpoint_reader else [])
        if name=="ios_play.m" and gaia_headless:extra.append("-DG3_AIR_GAIA_HEADLESS=1")
        obj=out/(meta_name+".o")
        run([flags[0],*extra,*flags[1:],"-c",dest,"-o",obj])
        altered[meta_name+".o"]=obj
    objects=[]
    checks={}
    for dirname in ("play-renderer","play-runtime","aot-O3"):
        entries=sorted((donor/dirname).glob("*.o"))
        if dirname=="aot-O3" and len(entries)!=37:raise ValueError("unexpected AOT cohort")
        for p in entries:
            if p.name in altered:p=altered[p.name]
            else:
                side=p.with_suffix(".inputs.json")
                if side.is_file() and json.loads(side.read_text())["object"]!=sha(p):
                    raise ValueError(f"donor object mismatch: {p.name}")
            checks[p.name]=sha(p)
            objects.append(p)
    libs=shader_libraries(deps,"macosx")
    ff=deps/"ff-macosx/dist/lib"
    frameworks=["Foundation","Metal","MetalKit","MetalFX","GameController","CoreHaptics","QuartzCore",
                "CoreGraphics","IOSurface","CoreVideo","CoreFoundation","CoreMedia","AppKit","IOKit","AudioToolbox"]
    binary=out/"capture43"
    run([*compiler("macosx"),"-fobjc-arc","-fblocks",*objects,*libs,*(ff/f"lib{n}.a" for n in ("avcodec","swscale","avutil")),
         *(x for n in frameworks for x in ("-framework",n)),"-lc++","-lcompression","-lz",
         "-Wl,-dead_strip,-dead_strip_dylibs","-Xlinker","-map","-Xlinker",out/"capture43.map","-o",binary])
    symbols=subprocess.check_output(["xcrun","nm","-u",binary],env=env,text=True)
    if any(x in symbols for x in ("_AudioQueue","_AudioDevice","_AudioUnit","_AudioOutput","_AVAudioEngine")):
        raise ValueError("unapproved audio device dependency")
    (out/"link.json").write_text(json.dumps(dict(host=sha(binary),graphics=stock,objects=checks,no_audio_device=True,decoder_only_audio_converter="_AudioConverter" in symbols,engine_scene_opt_in=True,checkpoint_reader=checkpoint_reader,game_run=False,wide1680_fixture=wide1680_fixture,gaia_headless=gaia_headless),indent=2)+"\n")

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for k in ("donor","source","deps","graphics","out"):parser.add_argument("--"+k,type=Path,required=True)
    parser.add_argument("--checkpoint-reader",action="store_true")
    parser.add_argument("--wide1680-fixture",action="store_true")
    parser.add_argument("--gaia-headless",action="store_true")
    a=parser.parse_args()
    link(a.donor,a.source,a.deps,a.graphics,a.out,a.checkpoint_reader,a.wide1680_fixture,a.gaia_headless)
