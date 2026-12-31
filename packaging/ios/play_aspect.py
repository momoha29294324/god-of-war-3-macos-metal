# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline Play AOT projection bindings shared by the Mac host and iOS."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

from isa_rewrite import read_boot_linked

CAMERA={0x1cbeef:1,0x1cbc59:0,0x1cc979:0,0x1cc0df:0}
# The two branches of the same projection function share a lens snapshot.
# Only replace the four scalar camera loads. The original display struct
# remains the source of the registered surfaces and their pitch.
RATIO_LOADS={0x1cbc68:0,0x1cbf05:0,0x1cc144:0,0x1cc981:12}
CAMERA_FUNCTIONS=(0x1cbc30,0x1cbde0,0x1cc340)
LITERAL=0x1f0b47

# CUSA01623 holds the same code 16 bytes further on. Data addresses are identical.
CODE_SHIFTS={
    "cfe06e28a5822282b2e4b69d1cffc76fde5232339b08fcfcf5965e313b88bbfa":0,
    "b1ed3b9da32d6df60926820f270792d549efa46da14ae5cc7b684ac982c9e283":0x10,
}

def sha(data):
    return hashlib.sha256(data).hexdigest()


def code_shift(boot):
    value=CODE_SHIFTS.get(sha(boot))
    if value is None:raise ValueError("Unknown Play executable")
    return value


def instruction_operands(image,shift=0):
    entries={}
    for line in Path(__file__).with_name("PlayAspect.def").read_text().splitlines():
        if line.startswith("//"):continue
        match=re.fullmatch(r"G3_ASPECT\((0x[0-9a-f]+|0), (0x[0-9a-f]+), ([248]), (\w+)\)",line)
        if not match:raise ValueError("Malformed Play aspect binding")
        pc,offset,size=(int(item,0) for item in match.groups()[:3])
        if not pc:continue
        pc,offset=pc+shift,offset+shift
        if pc in entries or not pc<offset<pc+15 or offset+size>len(image):
            raise ValueError(f"Invalid Play operand at {pc:#x}")
        value=int.from_bytes(image[offset:offset+size],"little")
        entries[pc]=(match[4],size,f"{value:#x}ull")
    if len(entries)!=11:raise ValueError("Incomplete Play display bindings")
    return entries


def emit(boot,base,recompiler,out,focal_scale,*,adaptive=False):
    build=out/'aot'
    build.mkdir()
    spans,image=read_boot_linked(boot)
    entry=struct.unpack_from("<Q",boot,16)[0]
    header=struct.pack("<16sHHIQQQIHHHHHH",b"\x7fELF\x02\x01\x01".ljust(16,b"\0"),
                       3,62,1,entry,64,0,0,64,56,len(spans),0,0,0)
    programs=b"".join(struct.pack("<II6Q",1,flags,16384+at,at,0,n,n,16384) for at,n,flags in spans)
    linked=build/'linked.elf';linked.write_bytes((header+programs).ljust(16384,b"\0")+image)
    for name in ('functions.tsv','offsets.txt'):shutil.copyfile(base/'aot'/name,build/name)
    env=os.environ|{'BB_JIT':'0','BB_RECOMP_TRACE':'1','GOW3_AOT_INCLUDE_STUBS':'1','GOW3_AOT_GUARDED_TABLES':'1'}
    with (out/'aot.log').open('w') as log:
        subprocess.run([str(recompiler),str(linked),str(build/'functions.tsv'),str(build/'recomp.c'),
                        '@'+str(build/'offsets.txt')],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    shift=code_shift(boot)
    camera={pc+shift:i for pc,i in CAMERA.items()}
    ratio_loads={pc+shift:i for pc,i in RATIO_LOADS.items()}
    operands=instruction_operands(image,shift) if adaptive else {}
    sites=set()
    def adjust(m):
        at=int(m[1],16);line=m[2]
        if at not in camera and at not in operands and not (adaptive and at in ratio_loads):return line
        if at in sites:raise ValueError(f"duplicate guest operation at {at:#x}")
        sites.add(at)
        if at in ratio_loads:
            load=f"rc_vld((0x0ull + r[{ratio_loads[at]}]), 4)"
            if line.count(load)!=1:raise ValueError(f"unexpected camera aspect load at {at:#x}")
            return line.replace(load,"((BbVec){.f={playRatio}})")
        if at in operands:
            field,size,literal=operands[at]
            if line.count(literal)!=1 or "rc->step" in line or "rc->bail" in line:
                raise ValueError(f"unexpected display instruction at {at:#x}")
            # Keep the sealed code bytes intact for the runtime function hashes.
            return line.replace(literal,f"((uint64_t)(uint{8*size}_t)gow3Play_{field})")
        i=camera[at]
        if f'rc_vset(&c->v[{i}]' not in line or 'rc->step' in line or 'rc->bail' in line:
            raise ValueError(f"wrong traced camera operation at {at:#x}")
        if focal_scale is None:return line
        return line+f' c->v[{i}].f[0] *= {focal_scale}; /* Hor+ */'
    from aot_vector_cache import transform
    pins={}
    for path in sorted(build.glob('recomp*.c')):
        raw=path.read_text()
        x=re.sub(r'rc->trace\(0x([0-9a-f]+), r, c\); ([^\n]*)',adjust,raw)
        x=x.replace('    unsigned poll_spins = 0;\n','')
        x=re.sub(r' \{ rc_poll_wait\(&poll_spins\); goto (L_[0-9a-f]+); \} else \{ poll_spins = 0; \}',r' goto \1;',x)
        if 'rc->trace(' in x or 'poll_spins' in x:raise ValueError("unknown trace normalization")
        if adaptive and "gow3Play_" in x:
            x="extern unsigned long long gow3Play_width, gow3Play_height, gow3Play_aspectPair;\n"+x
        if adaptive and "playRatio" in x:
            for pc in (pc+shift for pc in CAMERA_FUNCTIONS):
                start=f"void f_{pc:x}(BbCpu *c) {{\n"
                if x.count(start)!=1:raise ValueError(f"missing camera function at {pc:#x}")
                x=x.replace(start,start+f"    float {focal_scale};\n    const float playRatio=g3CameraProjection(&{focal_scale});\n")
            x="extern float g3CameraProjection(float *);\n"+x
        x,_=transform(x);path.write_text(x);pins[path.name]=sha(x.encode())
    expected=set(camera)|set(operands)|(set(ratio_loads) if adaptive else set())
    if len(pins)!=37 or sites!=expected:raise ValueError(f"incomplete codegen: {len(pins)} files, {list(map(hex,sites))}")
    return pins
