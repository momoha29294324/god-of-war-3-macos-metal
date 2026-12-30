# SPDX-License-Identifier: GPL-2.0-or-later
"""Inspect the paired iPhone executable and shader image for coverage."""
import hashlib
import json
from pathlib import Path
import plistlib
import re
import struct
import subprocess
import sys
import tempfile
import zipfile

import aux_layout
import prebake_index
import pso_seed
import resource_bindings

from build import SHADERS, check_target, pin
from metal_exports import inspect_library
from shader_image import read_native

PREFIX = "Payload/GOW3.app/"
NAME = re.compile(r"g3_([0-9a-f]{16})_(0|[1-9][0-9]*)")
STAGES = {"vert": "vertex", "frag": "fragment", "comp": "compute"}
LIMITS = {"library": 256 << 20, "display": 2 << 20, "programs": 64 << 20, "meta": 8 << 20}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reject_loose_shaders(names):
    for name in names:
        normalized = str(name).replace("\\", "/").lower()
        if (normalized.rsplit("/", 1)[-1] in ("native.plist", "prebake.bin") or
                normalized.endswith((".metallib", ".air", ".metal", ".spv", ".g3l", ".g3v", ".recipe", ".img", ".gcns", ".gcn"))):
            raise ValueError("Shader data must be in shaders.img: " + str(name))


def reject_embedded_headers(headers):
    if re.search(r"(?m)^[ \t]*sectname[ \t]+__g3metal[ \t]*$", headers):
        raise ValueError("Embedded __g3metal shader section in executable")


def reject_embedded(binary, names=()):
    """Reject the old embedded supplement and loose shader inputs in an IPA."""
    reject_loose_shaders(names)
    headers = subprocess.check_output(["xcrun", "otool", "-l", binary], text=True)
    reject_embedded_headers(headers)
    return headers


def compute_adapters(binary, headers):
    """Read the actual PM4 adapter table in this thin arm64 Mach-O."""
    entries = {}
    if "__g3csabi" not in headers:
        return entries
    spans = re.findall(r"sectname\s+__g3csabi\s+segname\s+__TEXT\s+addr\s+0x[\da-fA-F]+"
                       r"\s+size\s+(0x[\da-fA-F]+)\s+offset\s+(\d+)", headers)
    if len(spans) != 1:
        raise ValueError("Missing or ambiguous compute adapter section")
    size, offset = int(spans[0][0], 16), int(spans[0][1])
    if size % 16 or not 0 < size <= 16*4096 or offset+size > binary.stat().st_size:
        raise ValueError("Invalid compute adapter section")
    with binary.open("rb") as stream:
        stream.seek(offset)
        for program, mode, version in struct.iter_unpack("<QII", stream.read(size)):
            key = f"{program:016x}"
            if not program or key in entries or mode not in (1, 2, 3, 4) or version != 1:
                raise ValueError("Invalid compute adapter record")
            entries[key] = mode
    return entries


def indexed_first_use_linked(linked):
    # Both audited shipping entry points call g3LiveResolve. The PSO
    # persistence path adds the liveSlot out parameter, not another loader.
    selectors = {"-[G3Screen liveStage:vertex:draw:token:error:]",
                 "-[G3Screen liveStage:vertex:draw:token:liveSlot:error:]"}
    return bool(selectors & linked) and {
        "_g3LiveResolve", "_gcn_compile", "_gcn_shader_is_compatible",
    }.issubset(linked)


def graphics_pins_for_inspection(pins,image):
    mounted=pin(image)
    if mounted==pins["shaders"]:
        return pins
    old=pins.get("legacy_graphics")
    if (not pins.get("bundled_pso") or not isinstance(old,dict) or
        set(old)!={"shaders","shader_image_sha256","seed"} or mounted!=old["shaders"] or
        not isinstance(old["seed"],bytes) or len(old["seed"])!=32 or
        not isinstance(old["shader_image_sha256"],bytes) or len(old["shader_image_sha256"])!=32 or
        pins["graphics_integrity"]["seed"]!=b""):
        raise ValueError("shaders.img index or size does not match Pair.plist")
    return dict(pins,shaders=old["shaders"],shader_image_sha256=old["shader_image_sha256"],
                graphics_integrity=dict(pins["graphics_integrity"],seed=old["seed"]))


def archive(ipa):
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(ipa) as z:
        if len(z.namelist()) != len(set(z.namelist())):
            raise ValueError("Duplicate IPA member")
        info = plistlib.loads(z.read(PREFIX+"Info.plist"))
        pair = z.read(PREFIX+"Game/Pair.plist")
        pins = plistlib.loads(pair)
        seed_receipt=pso_seed.bundled_archive(z,PREFIX,pins)
        if info["CFBundleExecutable"] != "GOW3" or pins.get("play") is not True:
            raise ValueError("Expected an iPhone play IPA")
        binary = Path(tmp)/"GOW3"
        executable = z.read(PREFIX+"GOW3")
        diagnostic = b"G3_IOS_FIRST_BATTLE_DIAGNOSTIC_V1" in executable
        binary.write_bytes(executable)
        del executable
        from paired_profiles import verify_archive, verify_symbols
        if not diagnostic and int(info["CFBundleVersion"]) >= 23 and "graphics_integrity" not in pins:
            raise ValueError("Missing signed runtime member pins")
        paired=verify_archive(z,PREFIX,pins,required=not diagnostic and int(info["CFBundleVersion"])>=22)
        verify_symbols(binary,paired)
        headers = reject_embedded(binary, z.namelist())
        check_target(binary)
        symbols = subprocess.check_output(["xcrun", "nm", "-U", binary], text=True)
        linked = {line.split(maxsplit=2)[-1] for line in symbols.splitlines() if line.strip()}
        return pins, dict(build=info["CFBundleVersion"], bundled_pso=seed_receipt, **link_identity(linked, binary, headers, digest(pair), diagnostic))


def link_identity(linked, binary, headers, pair_hash, diagnostic):
    first_use = indexed_first_use_linked(linked)
    return dict(diagnostic=diagnostic, compute_adapters=compute_adapters(binary, headers),
                compute_direct_linked={"-[G3Screen transfer:error:]", "-[G3Screen ambient:error:]",
                                       "-[G3Screen drawGuest:slot:error:]"}.issubset(linked),
                checked_pairs_linked=first_use and "_gow3_ios_checked_pair" in linked,
                compute_prebake_linked={"_g3ComputeResolve", "_g3ComputePrebake",
                    "-[G3Screen embeddedCompute:error:]",
                    "_gcn_shader_deserialize", "_gcn_shader_is_compatible"}.issubset(linked),
                indexed_first_use_linked=first_use, pair=pair_hash,
                prebake_linked=first_use and {"_g3LivePrebake", "_gcn_shader_deserialize"}.issubset(linked))


def pso_exports(banks, prebake):
    result = [{name: record["stage"] for name, record in banks[bank].items()
               if pso_seed.FUNCTION.fullmatch(name)} for bank in ("guest", "supplement")]
    libraries = {}
    for obj in prebake["objects"] if prebake else ():
        if libraries.setdefault(obj["library"], obj["stage"]) != obj["stage"]:
            raise ValueError("Ambiguous prebake PSO library stage")
    return result + [libraries]


def inspect(ipa, image, touchnx, *, air_cache=None):
    sys.path.insert(0, str(touchnx.resolve()))
    from tools.resource_files import dm_entries
    pins, identity = archive(ipa)
    primary=pins
    pins=graphics_pins_for_inspection(pins,image)
    packed = read_native(touchnx, image, pins)
    extra = plistlib.loads(packed)
    if not isinstance(extra, dict):
        raise ValueError("Invalid native supplement")
    identity["native"] = digest(packed)
    identity["shader_id"] = pins["shader_id"]
    identity["seed_fingerprint"] = pins["seed_fingerprint"]
    graphics = dm_entries(image)
    if primary.get("bundled_pso") and pins is primary and pso_seed.MEMBER in graphics:
        raise ValueError("New external Play graphics must not contain a PSO seed")

    def read(name, limit):
        span = graphics["graphics/"+name]
        if not 0 < span.size <= limit:
            raise ValueError("Invalid size of "+name)
        return b"".join(span.chunks())

    blobs = {}
    for key, name in SHADERS.items():
        blobs[key] = data = read(name, LIMITS[key])
        identity[key] = digest(data)
        if pins[key] != bytes.fromhex(identity[key]):
            raise ValueError(name+" differs from Pair.plist")
    meta = json.loads(blobs["meta"])
    if (meta.get("target") != "iphoneos" or meta.get("title") != "CUSA01740" or
            meta.get("minimum_os") != "26.0" or meta.get("metal") != "4.0" or meta["deferred"] or
            meta["sha256"] != identity["library"] or meta["display_sha256"] != identity["display"]):
        raise ValueError("Unexpected guest target, version or library digest")
    programs, recipes, catalog = {}, {}, {}
    for row in meta["programs"]:
        name = row["function"]
        if name in programs or not NAME.fullmatch(name):
            raise ValueError("Duplicate or invalid guest function "+name)
        programs[name] = row
        key = "ShaderCatalog/"+name[3:]+".recipe"
        if "graphics/"+key in graphics:
            recipes[name] = read(key, 16384)
    for line in blobs["programs"].decode().splitlines():
        key, offset, size, stage, sha, path = line.split("\t")
        if key in catalog:
            raise ValueError("Duplicate catalog ID "+key)
        catalog[key] = (int(stage), sha, path, int(offset), int(size))
    if not programs or not catalog:
        raise ValueError("Empty guest program list or catalog")
    for key in ("variants", "layouts", "fetches"):
        if not isinstance(extra.get(key, {}), dict):
            raise ValueError("Invalid supplement "+key)
    bindings = resource_bindings.validate(pins, programs, recipes, extra["layouts"])
    identity["supplement"] = digest(extra["library"])
    with image.open("rb") as stream:
        identity["image"] = hashlib.file_digest(stream, "sha256").hexdigest()
    if bytes.fromhex(identity["image"]) != pins["shader_image_sha256"]:
        raise ValueError("shaders.img changed during inspection")

    def reflect(bank, data):
        if air_cache is not None:
            return air_cache.library(bank, data)
        return inspect_library(data, with_access="compute" if bank != "display" else False)

    banks = {"guest": reflect("guest", blobs["library"]),
             "supplement": reflect("supplement", extra["library"]),
             "display": reflect("display", blobs["display"])}
    if pins.get("aux_layouts") != aux_layout.catalog(banks, pins):
        raise ValueError("Signed AUX layouts differ from the actual Metal functions")
    prebake = None
    span = graphics.get(prebake_index.MEMBER)
    if span:
        if not identity["prebake_linked"]:
            raise ValueError("Precompiled shader index has no runtime loader")
        prebake = prebake_index.inspect(image, span.offset, span.size, reflect=True, air_cache=air_cache)
    if identity.get("bundled_pso"):
        with zipfile.ZipFile(ipa) as z:
            pso_seed.bundled_bytes(z.read(PREFIX+"Game/pso_manifest.tsv"), primary, pso_exports(banks, prebake))
    return dict(internal_profiles=primary.get("internal_profiles"), prebake=prebake, prebake_span=(span.offset, span.size) if span else None,
                routes=extra.get("routes"), identity=identity, banks=banks, programs=programs, recipes=recipes, catalog=catalog,
                layouts=extra["layouts"], variants=extra["variants"], fetches=extra.get("fetches", {}),
                compiled=extra.get("compiled"), resource_bindings=bindings)
