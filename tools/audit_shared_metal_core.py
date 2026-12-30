#!/usr/bin/env python3
"""Audit two linked Metal 4 Play builds without launching a game.

Capture after linking, compare both receipts from the same source checkout.
Local artifacts are read but never copied; the JSON contains only product and
source identities. Runtime calls, correctness and speed require separate tests.
"""
import argparse
import ast
from collections import Counter
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
IOS = Path("packaging/ios")
sys.path.insert(0, str(ROOT / IOS))
from metal_guard import check_graphics

TARGETS = {"macosx": ("arm64-apple-macos26.0", "MACOS", "play-test"),
           "iphoneos": ("arm64-apple-ios26.0", "IOS", "play-linked")}
COMMON = ("Screen.m", "MetalReplay.m", "Timeline.m", "MetalPipelines.m", "MetalArchive.m",
          "Submit.c", "runtime_memory.c", "LiveShader.cpp", "ComputeShader.cpp")
INCLUDES = {"LiveShader.cpp": ("LiveShader.h", "PrebakeIndex.h"),
            "ComputeShader.cpp": ("ComputeShader.h", "LiveShader.h", "PrebakeIndex.h"),
            "MetalReplay.m": ("LiveShader.h",),
            "Screen.m": ("Geometry.inc", "Compute.inc", "ComputeShader.h", "ComputeBinding.h", "BindingPlan.h", "Material.inc", "LiveLibrary.h", "LiveShader.h",
                        "DrawState.h", "TextureOwnership.inc", "TextureUsage.h", "TextureUpgrade.h")}
REPLAY = ("-[G3MetalReplay submit:reason:error:]", "-[G3MetalReplay enableRecording]",
          "-[G3MetalReplay visibilityBufferFrom:]", "-[G3MetalReplay waitPredicate:needsSeal:error:]",
          "-[G3MetalReplay zeroVertexRange:]", "-[G3MetalReplay cacheSampled:key:address:bytes:generation:]",
          "-[G3MetalReplay storedTextureTarget:owner:]", "-[G3MetalReplay consumePostedWrites]",
          "-[G3Timeline early:]", "-[G3Timeline feedback:error:]")
BACKEND = ("-[G3Screen liveStage:vertex:draw:token:liveSlot:error:]", "_g3LiveResolve",
           "-[G3Screen embeddedCompute:error:]", "_g3ComputeResolve", "_g3ComputePrebake",
           "_gow3_ios_checked_pair",
           "_gcn_compile", "_gcn_shader_is_compatible", "_g3LivePrebake", "_gcn_shader_deserialize",
           "-[G3Screen drawGuest:slot:error:]", "-[G3MetalPipelines pipelineForKey:descriptor:error:]",
           "-[G3MetalPipelines computeForKey:descriptor:error:]",
           "_runtime_memory_dma", "_runtime_memory_metal_snapshot", "_runtime_memory_metal_matches", "_runtime_memory_metal_stage",
           "_runtime_memory_write_backing_runs", "_runtime_memory_write_backing_tracked")
# Inline descriptor routines need not survive optimization as symbols.
PREPROCESS = {"LiveShader.cpp": ("g3LiveResolve(", "gcn_shader_is_compatible(", "resolveResources("),
              "ComputeShader.cpp": ("g3ComputeResolve(", "gcn_shader_is_compatible(", "gcn_shader_deserialize("),
              "Screen.m": ("g3BindingStagePlan(", "g3CompileLayout(", "g3LoadLayout("),
              "MetalReplay.m": ("enableRecording", "beginShared")}
SOURCE_POLICY = ROOT / "tools/shared_metal_source_exceptions.json"
MACRO = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif)\b\s*(.+)")
PLATFORM = re.compile(r"\b(?:TARGET_OS_\w+|__APPLE__|__MACH__|__ENVIRONMENT_\w+|__arm64__|__aarch64__)\b")
HEX = re.compile(r"[0-9a-f]{64}")


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


def inventory(root, tracked):
    result = Counter()
    for name in tracked:
        path = Path(name)
        if not (path.is_relative_to(IOS) or name.startswith("src/runtime")):
            continue
        if path.suffix not in (".m", ".mm", ".h", ".inc", ".c", ".cpp", ".py"):
            continue
        source = (root / path).read_text()
        if path.suffix == ".py":
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, (ast.If, ast.IfExp)):
                    expr = ast.unparse(node.test)
                    if re.search(r"""\b(?:sdk|device|sys\.platform|platform\.system)\b|['"](?:iphoneos|macosx)['"]""", expr):
                        result[(name, "python: " + expr)] += 1
        else:
            for line in re.sub(r"\\\n", " ", source).splitlines():
                m = MACRO.match(line)
                if m and PLATFORM.search(m[2]):
                    result[(name, "#" + m[1] + " " + " ".join(m[2].split()))] += 1
    return result


def conditional_context(root, tracked):
    out = {}
    for name in sorted(tracked):
        path = Path(name)
        if not (path.is_relative_to(IOS) or name.startswith("src/runtime")):
            continue
        if path.suffix not in (".m", ".mm", ".h", ".inc", ".c", ".cpp"):
            continue
        directives = sorted(Counter(re.findall(r"^\s*#\s*((?:if|ifdef|ifndef|elif|else|endif)\b[^\n]*)",
            re.sub(r"\\\n"," ", (root / path).read_text()), re.MULTILINE)).items())
        if directives:
            out[name] = directives
    return out


def check_source(root, tracked, rules):
    actual = inventory(root, tracked)
    approved = {}
    for row in rules:
        key = (row["file"], row["condition"])
        if key in approved or type(row["max"]) is not int or row["max"] < 1 or not row.get("reason"):
            raise ValueError(f"Malformed source exception: {key}")
        approved[key] = row
    missing = {str(k):count for k,count in actual.items() if count > approved.get(k, {}).get("max", 0)}
    if missing:
        raise ValueError(f"Unreviewed platform branches: {missing}")
    return [dict(approved[k], count=count) for k,count in sorted(actual.items())]


def verify_g3v1(metadata, required=()):
    layouts, fetches = metadata["layouts"], metadata.get("fetches", {})
    expected = {name for name,layout in layouts.items()
                if len(layout) >= 16 and layout[:4] == b"G3L2" and layout[15]}
    if set(required) - expected or set(fetches) != expected:
        raise ValueError("Missing/orphan G3V1 layout key: "
                         f"{sorted((expected | set(required)) - set(fetches))}; "
                         f"orphan={sorted(set(fetches) - expected)}; "
                         f"required-no-layout={sorted(set(required)-expected)}")
    if not expected:
        raise ValueError("No nonzero vertex layouts; G3V1 audit would be vacuous")
    result = {}
    for name in sorted(expected):
        table, layout = fetches[name], layouts[name]
        count = layout[15]
        if (not 1 <= count <= 12 or len(layout) != 16 + 4*layout[13] + 10*count or
                len(table) != 5+9*count or table[:5] != b"G3V1"+bytes([count])):
            raise ValueError(f"Invalid G3V1 format: {name}")
        for i in range(count):
            offset = 5 + i*9
            if (table[offset+4] > 2 or table[offset+4] != layout[-count+i] or
                    any(x > 7 for x in table[offset+5:offset+9])):
                raise ValueError(f"Invalid G3V1 specialization: {name}")
        result[name] = hashlib.sha256(layout + table).hexdigest()
    return result


def require_symbols(symbols, additional=()):
    missing = sorted(set(REPLAY + BACKEND + tuple(additional)) - set(symbols))
    if missing:
        raise ValueError(f"Missing linked common implementation: {missing}")


def run(*args):
    return subprocess.check_output(args, text=True)


def audit_object(root, sdk, obj, tracked, *, preprocess=False):
    data = json.loads(obj.with_suffix(".inputs.json").read_text())
    args = data["inputs"]["flags"]
    leaf = obj.name.removesuffix(".o")
    source = root / ("src" if leaf == "runtime_memory.c" else IOS) / leaf
    if (sha(obj) != data["object"] or str(source) not in data["dependencies"] or args.count("-target") != 1 or
            args[args.index("-target")+1] != TARGETS[sdk][0] or "-DGOW3_IOS_PLAY=1" not in args):
        raise ValueError(f"Object identity/source/target mismatch: {obj.name}")
    files = data["inputs"]["files"]
    for p,expected in files.items():
        if sha(p) != expected:
            raise ValueError(f"Stale compiler input for {obj.name}: {Path(p).name}")
    for include in INCLUDES.get(source.name, ()):
        if str(root / IOS / include) not in data["dependencies"]:
            raise ValueError(f"Missing compiler dependency: {source.name}: {include}")
    owned = {}
    for p in data["dependencies"]:
        if p not in files:
            raise ValueError(f"Unhashed compiler dependency for {obj.name}")
        if Path(p).is_relative_to(root):
            rel = str(Path(p).relative_to(root))
            if rel in tracked:
                owned[rel] = files[p]
    evidence = dict(object=data["object"], owned=owned, target=TARGETS[sdk][0],
                    compiler=data["inputs"]["compiler"])
    if preprocess and source.name in PREPROCESS:
        pp = run(*args, "-E", "-P", source)
        # Require declaration/body markers, not bare string mentions.
        for word in PREPROCESS[source.name]:
            if not re.search(r"\b" + re.escape(word) + (r"\b" if word.isidentifier() else ""), pp):
                raise ValueError(f"Missing preprocessed implementation marker: {source.name}: {word}")
        evidence["preprocessed_sha256"] = hashlib.sha256(pp.encode()).hexdigest()
    return evidence


def audit_aot(sdk, work, map_objects):
    guests = [Path(p).resolve() for p in map_objects
              if re.fullmatch(r"recomp(?:[_0-9].*)?\.o", Path(p).name) and
              Path(p).is_absolute() and Path(p).parent.name.startswith("aot")]
    parents = {g.parent for g in guests}
    if len(guests) < 2 or len(parents) != 1 or not next(iter(parents)).is_relative_to(work / sdk):
        raise ValueError("Missing or mixed AOT products in link map")
    policy = json.loads((next(iter(parents)) / "aot-policy.json").read_text())
    flags = policy["compiler_flags"]
    level = policy["level"]
    if (policy["sdk"] != sdk or policy["target"] != TARGETS[sdk][0] or level not in ("1","2","3") or
            flags.count("-target") != 1 or flags[flags.index("-target")+1] != TARGETS[sdk][0] or
            {f for f in flags if f.startswith("-O")} != {"-O"+level} or
            not {"-ffp-contract=off","-fno-strict-aliasing"}.issubset(flags) or
            {"-ffast-math","-fstrict-aliasing"}.intersection(flags) or
            "recomp.o" not in {g.name for g in guests}):
        raise ValueError("Linked AOT flags breach target/strict policy")
    return {"level":level,"selection":policy["selection"],"compiler":policy["compiler_version"],
            "guest_objects":len(guests),"strict_math_and_aliasing":True}


def read_link_objects(path):
    # ld's symbol rows can contain arbitrary bytes even when the object
    # table is UTF-8. Split the format on bytes before decoding the table.
    table, separator, _ = path.read_bytes().partition(b"# Sections:")
    if not separator:
        raise ValueError("Linked object table has no section boundary")
    return re.findall(r"^\[\s*\d+\]\s+(.+?)\s*$", table.decode(), re.MULTILINE)


def capture(root, work, sdk, required=(), extra_symbols=()):
    root, work = root.resolve(), work.resolve()
    tracked = set(git(root, "ls-files").splitlines())
    if git(root, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Audit requires the tracked checkout used by the build to be clean")
    target, platform, name = TARGETS[sdk]
    binary = work / sdk / name
    link_map = binary.with_suffix(".map")
    hdr = run("xcrun", "lipo", "-archs", binary).strip()
    if hdr != "arm64" or not re.search(r"\bplatform\s+" + platform + r"\b",
                                     run("xcrun", "vtool", "-show-build", binary)):
        raise ValueError(f"Binary target mismatch: {name}")
    check_graphics(binary, link_map)
    syms = {line.split(maxsplit=2)[-1] for line in run("xcrun", "nm", "-U", binary).splitlines() if line.strip()}
    require_symbols(syms, extra_symbols)
    map_objects = read_link_objects(link_map)
    objects = {}
    for n in COMMON:
        actual = [Path(p).resolve() for p in map_objects
                  if Path(p).name == n + ".o" and Path(p).is_absolute()]
        if len(actual) != 1 or not actual[0].is_relative_to(work / sdk):
            raise ValueError(f"Common object absent, ambiguous or foreign in link map: {n}")
        objects[n] = audit_object(root, sdk, actual[0], tracked, preprocess=True)
    # Both linked targets must load the external image. Re-open the
    # delivered DMROMFS1, never the compiler's staging copy.
    from shader_package import reject_embedded
    from shader_image import image_pins, read_native
    reject_embedded(binary)
    receipt = json.loads((work / sdk / "shader-image.json").read_text())
    image, tn = Path(receipt["image"]), Path(receipt["touchnx"])
    pins = image_pins(tn, image)
    if (receipt["binary"] != sha(binary) or receipt["sha256"] != pins["shader_image_sha256"].hex()
            or receipt["shader_id"] != pins["shader_id"]
            or receipt["seed_fingerprint"] != pins["seed_fingerprint"]):
        raise ValueError("Linked player or external shader image differs from build receipt")
    package = plistlib.loads(read_native(tn, image, pins))
    policy = json.loads((root / SOURCE_POLICY.relative_to(ROOT)).read_text())
    return dict(schema=1,sdk=sdk,target=target,commit=git(root,"rev-parse","HEAD"),
                binary=sha(binary),linkmap=sha(link_map),metal=pins["native"].hex(),
                image=receipt["sha256"],shader_id=pins["shader_id"],seed_fingerprint=pins["seed_fingerprint"],
                defined=sorted(set(REPLAY + BACKEND + tuple(extra_symbols)) & syms),
                objects=objects, aot=audit_aot(sdk, work, map_objects),
                fetches=verify_g3v1(package, required),
                portability=check_source(root, tracked, policy),
                conditional_context=conditional_context(root, tracked),
                runtime="not validated")


def compare(a,b,required=()):
    if {a["sdk"],b["sdk"]} != set(TARGETS) or a["commit"] != b["commit"]:
        raise ValueError("Expected two SDK products from one source commit")
    for m in (a,b):
        if m["schema"] != 1 or m["target"] != TARGETS[m["sdk"]][0]:
            raise ValueError("Invalid product manifest")
        if not all(HEX.fullmatch(m.get(k, "")) for k in ("binary", "linkmap", "metal", "image",
                                                         "shader_id", "seed_fingerprint")):
            raise ValueError("Invalid product artifact identity")
        require_symbols(m["defined"])
        if (m["aot"]["level"] not in ("1","2","3") or m["aot"]["guest_objects"] < 2 or
                m["aot"]["strict_math_and_aliasing"] is not True):
            raise ValueError("Missing linked strict AOT input evidence")
        if set(m["objects"]) != set(COMMON) or not m["fetches"] or set(required)-m["fetches"].keys():
            raise ValueError("Product manifest lacks required core object or G3V1 evidence")
        for n in PREPROCESS:
            if not HEX.fullmatch(m["objects"][n].get("preprocessed_sha256", "")):
                raise ValueError(f"Missing preprocessing evidence: {n}")
    for n in COMMON:
        x,y = a["objects"][n]["owned"],b["objects"][n]["owned"]
        if not x or x != y:
            raise ValueError(f"First-party core compiler inputs differ: {n}")
    if any(a[k] != b[k] for k in ("metal", "image", "shader_id", "seed_fingerprint")):
        raise ValueError("External shader images differ across SDKs")
    if a["fetches"] != b["fetches"]:
        raise ValueError("Exact G3V1 metadata differs across paired assets")
    if (a["portability"] != b["portability"] or
            a.get("conditional_context") != b.get("conditional_context")):
        raise ValueError("Portability exception evidence differs")
    return {"commit":a["commit"],"targets":sorted(TARGETS),"core_objects":list(COMMON),
            "seed_fingerprint":a["seed_fingerprint"],"g3v1_count":len(a["fetches"]),"aot_levels":{m["sdk"]:m["aot"]["level"] for m in (a,b)},
            "scope":"matched linked/compile/artifact evidence; runtime not validated"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="mode", required=True)
    cap = cmds.add_parser("capture")
    cap.add_argument("sdk", choices=TARGETS)
    cap.add_argument("work", type=Path)
    cap.add_argument("--root", type=Path, default=ROOT)
    cap.add_argument("--symbol", action="append", default=[])
    pair = cmds.add_parser("compare")
    pair.add_argument("mac", type=Path)
    pair.add_argument("phone", type=Path)
    for p in (cap,pair):
        p.add_argument("--required-fetch", action="append", default=[])
    a = parser.parse_args()
    result = (capture(a.root,a.work,a.sdk,a.required_fetch,a.symbol) if a.mode == "capture"
              else compare(json.loads(a.mac.read_text()),json.loads(a.phone.read_text()),a.required_fetch))
    print(json.dumps(result,sort_keys=True,indent=2))


if __name__ == "__main__":
    try:
        main()
    except (KeyError,OSError,TypeError,ValueError,subprocess.CalledProcessError) as exc:
        sys.exit(f"Metal core audit failed: {exc}")
