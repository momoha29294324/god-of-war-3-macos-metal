# SPDX-License-Identifier: GPL-2.0-or-later
"""Content receipts for the offline shader stages; no compilation or runtime assets here.

A caller supplies the exact compiler flags, applied tools, per-entry inputs and
ordered link closure. No target is inferred from the host.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile


# Include transitive decoders used to validate supplemental provenance, even
# when a particular cache does not need a vertex-fetch or layout check.
GENERATORS = {"base": ("shaders.py",), "supplement": ("shaders.py", "supplement.py", "vertex_fetch.py", "shader_layout.py")}
TRIPLES = {"iphoneos": "air64-apple-ios26.0", "macosx": "air64-apple-macos26.0"}


def file_hash(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def key(value):
    data=json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    return hashlib.sha256(data).hexdigest()


def recipe(source_dir, sdk, stage, flags, tools, sdk_settings, extra_generators=(), *, uses_cross=True):
    if stage not in GENERATORS or sdk not in TRIPLES:
        raise ValueError("unknown shader stage or SDK")
    flags=list(map(str,flags))
    if not flags or TRIPLES[sdk] not in flags:
        raise ValueError("missing actual SDK target triple")
    if "-fno-fast-math" not in flags or "-ffast-math" in flags:
        raise ValueError("expected original strict shader math")
    required = {"metal","metallib","spirv-cross"} if uses_cross else {"metal","metallib"}
    if not required.issubset(tools):
        raise ValueError("missing shader tool identity")
    files = [*GENERATORS[stage], *extra_generators]
    if len(files) != len(set(files)):
        raise ValueError("duplicate generator")
    root=Path(source_dir).resolve()
    for name in files:
        p=(root/name).resolve()
        if not p.is_relative_to(root) or Path(name).is_absolute():
            raise ValueError("expected relative generator within the source root")
    return {"schema":1,"stage":stage,"sdk":sdk,"target":TRIPLES[sdk],
            "flags":flags,"sdk_settings_sha256":file_hash(sdk_settings),
            "generators":{n:file_hash(root/n) for n in files},
            "receipt_implementation_sha256":file_hash(__file__),
            "tools":{n:file_hash(p) for n,p in tools.items()},
            "python":list(sys.version_info[:3])}


def entry_key(recipe_record, name, operands, options):
    """operands are the actual consumed SPIR-V/MSL and sidecar contents. No raw data in receipt."""
    if not name or not operands or not isinstance(options,dict):
        raise ValueError("expected named stage, input bytes and explicit options")
    if any(type(b) is not bytes for b in operands.values()):
        raise ValueError("input must be the actual bytes used")
    return key({"recipe":key(recipe_record),"entry":name,
                "inputs":{n:hashlib.sha256(b).hexdigest() for n,b in operands.items()},
                "options":options})


def linked_key(recipe_record, members, package_metadata):
    """Preserve link order and artifact bytes. A mere list of shader names is not evidence."""
    ordered=[]
    names=set()
    for name,entry,path in members:
        if not name or name in names or len(entry)!=64:
            raise ValueError("duplicate or invalid shader member")
        names.add(name)
        ordered.append((name,entry,file_hash(path)))
    if not ordered:
        raise ValueError("empty shader link closure")
    return key({"recipe":key(recipe_record),"members":ordered,
                "metadata_sha256":hashlib.sha256(package_metadata).hexdigest()})


def publish_receipt(path, identity, artifacts):
    """Commit only after each output is complete; a torn generation never hits."""
    record = {"key":identity,"outputs":{p.name:file_hash(p) for p in artifacts}}
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix="."+path.name, delete=False) as f:
        pending = Path(f.name)
        try:
            f.write((json.dumps(record, sort_keys=True, indent=2)+"\n").encode())
            f.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def receipt_matches(path, identity, artifacts):
    try:
        record = json.loads(path.read_text())
        return record == {"key":identity,"outputs":{p.name:file_hash(p) for p in artifacts}}
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source-dir",type=Path,default=Path(__file__).resolve().parent)
    p.add_argument("--stage",required=True,choices=GENERATORS)
    p.add_argument("--sdk",required=True,choices=TRIPLES)
    p.add_argument("--sdk-settings",type=Path,required=True)
    for tool in ("metal","metallib","spirv-cross"):
        p.add_argument("--"+tool,type=Path,required=True)
    p.add_argument("--extra-generator",action="append",default=[])
    p.add_argument("flags",nargs=argparse.REMAINDER,help="actual flags after --")
    a=p.parse_args()
    flags=a.flags[1:] if a.flags[:1]==["--"] else a.flags
    r=recipe(a.source_dir,a.sdk,a.stage,flags,
             {"metal":a.metal,"metallib":a.metallib,"spirv-cross":a.spirv_cross},
             a.sdk_settings,a.extra_generator)
    print(json.dumps({"key":key(r),"recipe":r},indent=2,sort_keys=True))
