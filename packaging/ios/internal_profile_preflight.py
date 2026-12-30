#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline CUSA01740 540p receipt; optional private local proof profile."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import os
import re
import shutil
import struct
import subprocess
import tempfile
from xml.etree import ElementTree as ET

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / x) for x in
                ("scripts", "packaging/macos/native", "packaging/macos/launcher")]
from aot_patches import apply_file_writes
from build_community import SUPPORTED
from isa_rewrite import read_boot_linked
from link_modules import module
from patches import compile_patches, eboot_image, eboot_segments, game_profile_for, game_title_id, write_patches

BASE = "Resolution Patch - 720p"
TEMPLATE = "Resolution Patch - 4K"
CANDIDATE = "Experimental local Mobile 960x540"
INTRO = "Skip Any Video With X Button"
MAP = {3840: 960, 2160: 540, 1920: 480, 1080: 270}
EXPECTED = {3840: 5, 2160: 7, 1920: 1, 1080: 1}


def derive(xml):
    tree=ET.parse(xml)
    root=tree.getroot()
    base=next(node for node in root.findall("Metadata") if node.get("Name")==BASE)
    src=next(node for node in root.findall("Metadata") if node.get("Name")==TEMPLATE)
    node=ET.fromstring(ET.tostring(src))
    node.set("Name",CANDIDATE)
    node.set("Note","Offline audit, not a supported or distributable profile.")
    arena=[line for line in base.iter("Line") if line.get("Value")=="00000090"]
    if len(arena)!=1:
        raise ValueError("Unknown established mobile arena")
    seen=Counter()
    for line in node.iter("Line"):
        encoded=bytes.fromhex(line.get("Value"))
        value=int.from_bytes(encoded,"little")
        if not line.get("Pattern") or line.get("At") is None or line.get("Target"):
            raise ValueError("Every candidate write must have a file-backed signature")
        if value in MAP:
            seen[value]+=1
            line.set("Value",MAP[value].to_bytes(len(encoded),"little").hex())
        elif value==0xf0000000 and line.get("Pattern")==arena[0].get("Pattern") and line.get("At")==arena[0].get("At"):
            seen["arena"]+=1
            line.set("Value",arena[0].get("Value"))
        else:
            raise ValueError("Unreviewed operand in resolution template")
    if seen!=Counter(EXPECTED | {"arena":1}):
        raise ValueError(f"Unexpected template inventory: {seen}")
    root.append(node)
    return tree


def verify_generated(boot, prepared, recompiler, temp, destination=None):
    # Exactly the existing local ELF envelope and no-JIT compiler policy.
    spans,image=read_boot_linked(boot)
    entry=struct.unpack_from("<Q",boot,16)[0]
    header=struct.pack("<16sHHIQQQIHHHHHH",b"\x7fELF\x02\x01\x01".ljust(16,b"\0"),
                       3,62,1,entry,64,0,0,64,56,len(spans),0,0,0)
    programs=b"".join(struct.pack("<II6Q",1,flags,16384+at,at,0,n,n,16384)
                      for at,n,flags in spans)
    linked=temp/"linked.elf"
    linked.write_bytes((header+programs).ljust(16384,b"\0")+image)
    for name in ("functions.tsv","offsets.txt"):
        shutil.copyfile(prepared/"aot"/name,temp/name)
    with (temp/"generate.log").open("w") as log:
        subprocess.run([str(recompiler.resolve()),str(linked),str(temp/"functions.tsv"),
                        str(temp/"recomp.c"),"@"+str(temp/"offsets.txt")],
                       env=os.environ | {"BB_JIT":"0","GOW3_AOT_INCLUDE_STUBS":"1","GOW3_AOT_GUARDED_TABLES":"1"},
                       stdout=log,stderr=subprocess.STDOUT,check=True)
    emitted=sorted(temp.glob("recomp*.c"))
    expected=sorted((prepared/"aot").glob("recomp*.c"))
    if not emitted or [p.name for p in emitted]!=[p.name for p in expected]:
        raise ValueError("AOT generated translation unit set differs")
    from aot_vector_cache import transform
    changed=[]
    for item,old in zip(emitted,expected):
        text=item.read_text().replace("    unsigned poll_spins = 0;\n","")
        text = re.sub(r' \{ rc_poll_wait\(&poll_spins\); goto (L_[0-9a-f]+); \} else \{ poll_spins = 0; \}', r' goto \1;', text)
        if "poll_spins" in text or "rc_poll_wait(" in text:
            raise ValueError("Unknown optional poll-hook format")
        text,_=transform(text)
        if text!=old.read_text():
            changed.append(item.name)
        if destination:
            (destination/"aot"/item.name).write_text(text)
    if not changed:
        raise ValueError("540p loader did not change any generated AOT unit")
    return {"translation_units":len(emitted),"changed_units":changed,"generated_files_retained":bool(destination)}


def preflight(game, prepared, recompiler=None, destination=None):
    if game_title_id(game)!="CUSA01740":
        raise ValueError("Only the known regional title is supported")
    digests={name:hashlib.sha256((game/name).read_bytes()).hexdigest()
             for name in SUPPORTED["files"]}
    expected=SUPPORTED["files"] | {"eboot.bin":SUPPORTED["regional_executables"]["CUSA01740"]}
    if digests!=expected:
        raise ValueError("Game executable or module does not match the proven source")
    settings=json.loads((prepared/"profile.json").read_text())
    if (settings.get("input"),settings.get("engine"),settings.get("dmem_mb"),settings.get("title_id"))!=([1280,720],60,7104,"CUSA01740"):
        raise ValueError("Expected exact Mobile 720p60 source profile")
    pinned=json.loads((prepared/"native-inputs.json").read_text())
    patch_info=json.loads((prepared/"aot-patches.json").read_text())
    baseline=(prepared/"boot-linked.bin").read_bytes()
    digest=hashlib.sha256(baseline).hexdigest()
    if digest!=pinned["boot_sha256"] or digest!=patch_info["boot_sha256"] or patch_info["names"]!=[INTRO,BASE]:
        raise ValueError("Unsealed 720p checkpoint")
    _, xml, version, _=game_profile_for(game)
    elf=module(game/"eboot.bin")["elf"]
    segments,image=eboot_segments(elf),eboot_image(elf)
    _, linked_image=read_boot_linked(baseline)
    offset=len(baseline)-len(linked_image)
    revert=bytearray(baseline)
    writes=compile_patches(xml,[INTRO,BASE],version,segments,image)
    for at,data in writes:
        if baseline[offset+at:offset+at+len(data)]!=data:
            raise ValueError("720p checkpoint does not match its declared patch")
        revert[offset+at:offset+at+len(data)]=image[at:at+len(data)]
    _, replayed=apply_file_writes(elf,bytes(revert),writes,read_boot_linked)
    if replayed!=baseline:
        raise ValueError("Could not regenerate byte-identical 720p checkpoint")
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"checked.xml"
        derive(xml).write(path)
        candidate_writes=compile_patches(path,[INTRO,CANDIDATE],version,segments,image)
        candidate_elf,candidate_boot=apply_file_writes(elf,bytes(revert),candidate_writes,read_boot_linked)
        if destination:
            if not recompiler:
                raise ValueError("A sealed local output requires AOT regeneration")
            destination.mkdir(mode=0o700)
            (destination/"aot").mkdir(mode=0o700)
        aot=verify_generated(candidate_boot,prepared,recompiler,Path(tmp),destination) if recompiler else None
    if destination:
        for name in ("analysis.json","link.json","content.bin"):
            shutil.copyfile(prepared/name,destination/name)
        (destination/"boot-linked.bin").write_bytes(candidate_boot)
        write_patches(destination,candidate_writes)
        from native_launch import validate_writes
        validate_writes(candidate_boot,destination/"patches.bin")
        write=lambda name,value:(destination/name).write_text(json.dumps(value,indent=2)+"\n")
        write("profile.json",settings | {"profile":"960x540-60-local-proof","input":[960,540],"output":[960,540]})
        boot_sha=hashlib.sha256(candidate_boot).hexdigest()
        write("aot-patches.json",{"names":[INTRO,CANDIDATE],"boot_sha256":boot_sha,"writes":len(candidate_writes)})
        write("native-inputs.json",{"boot_sha256":boot_sha})
        files={str(p.relative_to(destination)):hashlib.sha256(p.read_bytes()).hexdigest()
               for p in sorted(destination.rglob("*")) if p.is_file()}
        write("complete.json",{"recipe":settings["preparation_recipe"],"files":files})
    return {"title":"CUSA01740","baseline":[1280,720],"candidate":[960,540],"half":[480,270],
            "boot_720_sha256":digest,"boot_540_sha256":hashlib.sha256(candidate_boot).hexdigest(),
            "scanner_elf_540_sha256":hashlib.sha256(candidate_elf).hexdigest(),
            "validated_writes":len(candidate_writes),"engine":60,"dmem_mb":7104,
            "retained_720_arena":True,"aot_generated":bool(aot),"aot":aot,"gpu_tested":False,"phone_tested":False}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game",type=Path)
    parser.add_argument("prepared",type=Path)
    parser.add_argument("--recompiler",type=Path,help="Optional local scratch generation; no files retained")
    parser.add_argument("--local-profile",type=Path,help="Explicit new private folder for immutable proof inputs")
    args=parser.parse_args()
    print(json.dumps(preflight(args.game,args.prepared,args.recompiler,args.local_profile),indent=2))
