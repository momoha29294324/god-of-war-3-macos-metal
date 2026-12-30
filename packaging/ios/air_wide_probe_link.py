"""Link an isolated Air VideoOut registration probe, without booting it."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

from native import REPO, atrac_root, compiler, renderer_objects, renderer_sources
from play_deps import shader_libraries

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        while b:=f.read(1<<20):h.update(b)
    return h.hexdigest()

def link(profile,runtime,toolchain,touchnx,donor_source,out,graphics=None,virtual_pad=False,next_boundary=False,blank_proof=False):
    profile=profile.resolve(); runtime=runtime.resolve();out=out.resolve()
    receipt=json.loads((profile/"receipt.json").read_text())
    width,height=receipt["width"],receipt["height"]
    if (width,height) not in ((1440,720),(1560,720),(1680,720),(1280,960)) or receipt["game_run"]:
        raise ValueError("unexpected resolution cohort")
    boot,patch=[sha(profile/n) for n in ("boot-linked.bin","patches.bin")]
    if (boot,patch)!=(receipt["boot_sha256"],receipt["patch_sha256"]):
        raise ValueError("boot input pin mismatch")
    if width==1560 and boot!="2bcf375dc6f81f3a1ce23a28968dff936512705ae0d7f6c1bbda5d9c86fc8e5a":
        raise ValueError("1560 boot hash is not the authenticated recovery profile")
    if (width,height)==(1280,960) and (boot,patch)!=(
        "830d916a6f2e8efddf30f6f71638e95b7de2b8296592b433433eb5274231d93e",
        "0bb27a678f4ce29e1f5989e43fc38cba36f4ffe9bd5df15687095e475cbd4b56"):
        raise ValueError("1280x960 Vert+ exact source differs")
    cohort=json.loads((profile/"objects.json").read_text())
    compiled=cohort["object_pins"]
    directory=cohort.get("directory","obj")
    if directory not in ("obj","obj-exact") or len(compiled)!=37 or cohort.get("game_run"):
        raise ValueError("not the full pinned native cohort")
    if any(Path(name).name!=name or not name.startswith("recomp") or not name.endswith(".o") for name in compiled):
        raise ValueError("unsafe native object name")
    aot=[profile/directory/n for n in sorted(compiled)]
    if any(sha(p)!=compiled[p.name] for p in aot):
        raise ValueError("mismatched private AOT objects")
    if graphics and width!=1560:raise ValueError("offscreen renderer only supports the exact 1560 cohort")
    if virtual_pad and not graphics:raise ValueError("virtual pad limited to the offscreen rectangle link")
    if next_boundary and not virtual_pad:raise ValueError("boundary probe requires the sealed no-device host")
    if blank_proof and (not graphics or next_boundary):raise ValueError("blank output proof requires distinct offscreen host")
    out.mkdir(mode=0o700)
    cc=compiler("macosx")
    header=REPO/"packaging/ios";cpu=toolchain/"Source/src/cpu"; z=toolchain/"ZydisSource"
    includes=[REPO,REPO/'src',header,cpu,cpu.parent,atrac_root().parents[1],z/'include',
              z/'dependencies/zycore/include',touchnx/'core/resources']
    defs=['-DGOW3_ARM64=1','-DGOW3_IOS=1','-DGOW3_AOT_ONLY=1','-DGOW3_IOS_PLAY=1',
            '-DG3_NATIVE_NX_TIMING=1','-DG3_AIR_WIDE_REGISTRATION=1',f'-DG3_AIR_WIDE_WIDTH={width}',f'-DG3_AIR_WIDE_HEIGHT={height}',
            f'-DG3_AIR_WIDE_BOOT_PIN="{boot}"',f'-DG3_AIR_WIDE_PATCH_PIN="{patch}"']
    if graphics:defs.append("-DG3_AIR_WIDE_FIRST_RECT=1")
    if virtual_pad:defs.append("-DG3_AIR_WIDE_VIRTUAL_PAD=1")
    if next_boundary:defs.append("-DG3_AIR_WIDE_NEXT_BOUNDARY=1")
    def command(args):
        with (out/"commands.txt").open('a') as log:log.write(shlex.join(map(str,args))+'\n')
        subprocess.run(args,check=True)
    comp=[]
    sources=[header/'Bootstrap.c',header/'Submit.c',header/'RenderDiagnostic.c',REPO/'src/runtime_memory.c',REPO/'src/runtime_file.c',REPO/'src/runtime_audio.c',REPO/'tests/air_wide_boot.c']
    if (width,height)==(1280,960):sources.append(REPO/'src/runtime_services.c')
    if graphics:sources += [REPO/'tests/air_wide_no_device.c']
    if virtual_pad:sources.append(REPO/"tests/air_wide_virtual_pad.c")
    for file in sources:
        obj=out/(file.name+'.o')
        command([*cc,'-std=gnu11','-O2',*defs,*('-I'+str(p) for p in includes),'-c',file,'-o',obj])
        comp.append(obj)
    skip={'Audio.c.o','runtime_audio.c.o','runtime_ajm.c.o','runtime_mp3.c.o','runtime_videodec.c.o',
          'Mp3.c.o','Bootstrap.c.o','Submit.c.o','RenderDiagnostic.c.o','runtime_memory.c.o','runtime_file.c.o'}
    if (width,height)==(1280,960):skip.add("runtime_services.c.o")
    # AudioOut itself is needed for the failure receipt; the provider in
    # the standalone entry terminates instead of opening a sound device.
    paths=[p for p in sorted(runtime.glob("*.o")) if p.name not in skip and not p.name.startswith("atrac-")]
    if len(paths)<40:raise ValueError("missing real runtime producer cohort")
    audited={}
    for obj in paths:
        meta=json.loads(obj.with_suffix('.inputs.json').read_text())
        stamp=sha(obj)
        if stamp!=meta["object"]:raise ValueError(f"unsealed donor object {obj.name}")
        for name in meta["dependencies"]:
            dep=Path(name)
            if sha(dep)!=meta["inputs"]["files"][name]:
                raise ValueError(f"changed donor dependency {dep.name}")
            if dep.is_relative_to(donor_source):
                ours=REPO/dep.relative_to(donor_source)
                if not ours.is_file() or sha(ours)!=sha(dep):
                    raise ValueError(f"donor ABI/source mismatch {dep.name}")
        audited[obj.name]=stamp
    libraries=[]
    frameworks=['Foundation','QuartzCore','CoreFoundation']
    if graphics:
        renderer_flags=['-O2','-DGOW3_IOS_PLAY=1','-DG3_NATIVE_NX_TIMING=1',
                        '-DG3_AIR_WIDE_FIRST_RECT=1','-DG3_AIR_WIDE_WIDTH=1560',
                        '-fobjc-arc','-fblocks','-I'+str(header),'-I'+str(touchnx/'core/resources')]
        if blank_proof:renderer_flags.append("-DG3_AIR_WIDE_BLANK_PROOF=1")
        if next_boundary:renderer_flags.append("-DG3_AIR_WIDE_NEXT_BOUNDARY=1")
        sources=[p for p in renderer_sources() if p.name!='Controller.m']+[REPO/'tests/air_wide_offscreen.m']
        comp+=renderer_objects('macosx',out/'renderer',renderer_flags,sources)
        live=['-std=c++23','-O2','-DGOW3_IOS_PLAY=1',
              '-I'+str(graphics/'ps4-native-mac/3rdparty/gcn-recompiler/include'),
              '-I'+str(graphics/'spirv-cross')]
        comp+=renderer_objects('macosx',out/'renderer',live,[header/'LiveShader.cpp',header/'ComputeShader.cpp'])
        libraries=shader_libraries(graphics,'macosx')
        frameworks+=['Metal','MetalKit','MetalFX','CoreGraphics','IOSurface','CoreVideo','CoreMedia']
    exe=out/('offscreen' if graphics else 'registration')
    command([*cc,*comp,*paths,*aot,*libraries,*(v for name in frameworks for v in ('-framework',name)),
              '-lc++','-lcompression','-lz','-Wl,-dead_strip,-dead_strip_dylibs',
              '-Xlinker','-map','-Xlinker',out/'registration.map','-o',exe])
    symbols=subprocess.check_output(['xcrun','nm','-u',exe],text=True)
    frameworks=subprocess.check_output(['otool','-L',exe],text=True)
    denied=('AudioToolbox','AudioConverter','AudioQueue','AVFoundation','AudioUnit','CoreAudio.framework','avcodec','AudioDevice','AVPlayer','GameController','NSApplication')
    if not graphics:denied+=('MTLCreateSystemDefaultDevice','Metal.framework')
    elif 'MTLCreateSystemDefaultDevice' not in symbols:raise ValueError('Metal device provider not linked')
    if any(name in symbols+frameworks for name in denied):raise ValueError("unapproved device or renderer dependency")
    if any(sha(p)!=audited[p.name] for p in paths):raise ValueError("donor changed during link")
    result={"profile":width,"height":height,"binary_sha256":sha(exe),"boot":boot,"patch":patch,
            "runtime_inputs":audited,"aot":compiled,
            "game_run":False,"renderer_linked":bool(graphics),"virtual_pad":virtual_pad,"next_boundary":next_boundary,"blank_proof":blank_proof}
    (out/'link.json').write_text(json.dumps(result,indent=2)+'\n')

if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    for k in ('profile','runtime','toolchain','touchnx','donor-source','out'):
        a.add_argument('--'+k,required=True,type=Path)
    a.add_argument("--graphics",type=Path)
    a.add_argument("--virtual-pad",action="store_true")
    a.add_argument("--next-boundary",action="store_true")
    a.add_argument("--blank-proof",action="store_true")
    v=a.parse_args()
    link(v.profile,v.runtime,v.toolchain,v.touchnx,v.donor_source.resolve(),v.out,v.graphics,v.virtual_pad,v.next_boundary,v.blank_proof)
