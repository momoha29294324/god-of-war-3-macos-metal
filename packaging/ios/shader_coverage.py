#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Join original game requirements, compiler declarations, iPhone exports and actual routing."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import struct
import subprocess
import zipfile

import shader_inventory
import shader_dispatch
import shader_package as package
from shader_layout import describe
import shader_requirements as requirements


def runtime_name(name, stage, aliases, supplement):
    """Mirror Geometry.inc. Only guest exports can be alias destinations."""
    target = aliases.get(name, name)
    if stage == "compute":
        return ("supplement" if name in supplement else "guest"), name
    if stage == "vertex" and "clip_"+name in supplement:
        return "supplement", "clip_"+name
    if stage == "fragment" and not name.endswith("_0"):
        return "guest", name  # explicit nonzero fragment override
    return ("supplement" if name not in aliases and name in supplement else "guest"), target


def binding_contract(required, declarations, ident, layout):
    """Join only descriptor addresses with independent PS4 provenance.

    A compact record names the real pointer SGPR and dword offset. GSR2
    stores a *flattened* neutral snapshot. Its offsets cannot be used as
    offsets into the original PtrResourceTable.
    """
    p = required["programs"][ident]
    original = p["contract"]
    usage = p.get("usage") or ()
    tables = [(slot, reg) for kind, slot, reg, flags in usage
              if kind == 0x13 and flags == 16 and reg <= 14]
    textures = {tuple(t["source"]): t for t in original["textures"]}
    if p.get("embedded_header") and "unknown-texture-semantic" in original["unresolved"]:
        # The program header still supplies the exact source, even for a
        # utility shader with no material. Only the view type is dynamic.
        extended = [reg for kind, _, reg, _ in usage if kind == 0x1b and reg <= 14]
        for kind, slot, reg, flags in usage:
            if kind != 0 or not flags & 1:
                continue
            if reg <= 8:
                address = (255, reg)
            elif reg >= 16 and len(extended) == 1:
                address = (extended[0], reg-16)
            else:
                continue
            textures.setdefault(address, dict(slot=slot, source=list(address), shape=None))
    if len(tables) == 1 and layout["format"] in ("G3P2", "G3L2"):
        first, table = tables[0]
        for reg, offset in layout["image_sources"]:
            if reg != table or offset % 8 or offset >= 64*8:
                continue
            slot = first + offset//8
            rows = declarations.get(ident, ())
            values = [{sem for i, sem in row["textures"] if i == slot} for row in rows]
            if not values or len(values[0]) != 1 or any(v != values[0] for v in values):
                continue
            semantic = next(iter(values[0]))
            desc = required.get("semantics", {}).get(str(semantic))
            if desc:
                textures[(reg, offset)] = dict(slot=slot, source=[reg, offset],
                                                semantic=semantic, shape=desc["shape"])
    return dict(original, textures=list(textures.values()))


def mismatches(contract, layout, signature):
    """Compare through guest descriptor address, never equate API and AIR indices."""
    expected = {tuple(item["source"]): item for item in contract["textures"]}
    unused = signature.get("unused", {})
    for slot, shape in signature["textures"].items():
        if slot in unused.get("texture", ()):
            continue
        if slot >= layout["images"]:
            yield dict(reason="image-index-outside-layout", index=slot, actual=shape)
            continue
        source = layout["image_sources"][slot]
        item = expected.get(tuple(source))
        if not item:
            yield dict(reason="unproven-image-source", index=slot, source=source)
        elif item["shape"] is not None and item["shape"] != shape:
            yield dict(reason="texture-type", index=slot, source=source, guest_slot=item["slot"],
                       expected=item["shape"], actual=shape)
    # A declared source with no corresponding AIR argument might be dead.
    # Only the compiler can establish that. Keep it distinct from a wrong type.
    declared = {tuple(layout["image_sources"][i]) for i in signature["textures"] if i < layout["images"]}
    for source in sorted(expected.keys()-declared):
        yield dict(reason="unproven-image-argument", source=list(source), guest_slot=expected[source]["slot"])
    for slot in signature["samplers"]:
        if slot not in unused.get("sampler", ()) and slot >= layout["samplers"]:
            yield dict(reason="sampler-index-outside-layout", index=slot)
    # BindingPlan.h resolves typed aliases by argument name. Several AIR
    # bindings can use the same guest buffer, even with different slot numbers.
    for slot in signature["buffers"]:
        if not 0 < slot < 16 or slot in unused.get("buffer", ()):
            continue
        name = signature.get("buffer_names", {}).get(slot, "")
        alias = re.match(r"(constant_alias_|ssbo_)([0-9]+)", name)
        index = slot-1
        if alias:
            index = int(alias[2])-layout["base"]-int(alias[1] == "ssbo_")
        if not 0 <= index < layout["buffers"]:
            yield dict(reason="buffer-index-outside-layout", index=slot, descriptor=index, name=name)


def families(programs, variants):
    """Prioritize offline work without treating a code twin as an ID alias."""
    code, abi = set(), set()
    buckets = defaultdict(list)

    def keys(p):
        family = (p["stage"], p["code_sha256"])
        return family, (family, p["abi_sha256"], p.get("inputs_sha256"))

    for ident, program in programs.items():
        if ident in variants:
            family, identity = keys(program)
            code.add(family)
            if program["abi_sha256"] and program.get("inputs_sha256"):
                abi.add(identity)
    for ident, program in programs.items():
        if ident in variants:
            continue
        family, identity = keys(program)
        if identity in abi:
            buckets["same_code_and_header"].append(ident)
        elif family in code:
            buckets["same_code_only"].append(ident)
        else:
            buckets["no_code_twin"].append(ident)
    return dict(represented_code_families=len(code), counts={k: len(v) for k, v in buckets.items()},
                missing_by_family=dict(buckets))


def equivalent_variant(pair, compiled):
    """A capture's local permutation number is not the shader identity."""
    other = pair.get("equivalent_selected")
    name = pair.get("name")
    def read(source):
        match = re.fullmatch(r"0x([0-9a-f]{16})_(0|[1-9][0-9]?)\.spv", source or "")
        if not match or int(match[2]) >= 32:
            return None
        row = compiled.get("g3_"+source[2:-4])
        if not row or row.get("source") != source or row.get("stage") not in ("vert", "frag"):
            return None
        return {k: row[k] for k in ("sha256", "layout", "fetch") if k in row}
    return bool(other and other != name and other[:18] == name[:18] and
                "layout" in pair["shadowed"] and "layout" in pair["selected"] and
                read(name) == pair["selected"] and read(other) == pair["shadowed"])


def runtime_plan(required, banks, recipes, aliases, fetches, guarded):
    """Recompute every conditional route from the actual layouts and AIR."""
    checked, pairs = {}, set()
    declarations = requirements.declarations_for(required)
    for name, data in recipes.items():
        match = package.NAME.fullmatch(name)
        if not match or match[1] not in guarded:
            continue
        program = required["programs"][match[1]]
        stage = program["stage"]
        if stage not in ("vertex", "fragment"):
            continue
        bank, target = runtime_name(name, stage, aliases, banks["supplement"])
        signature = banks[bank].get(target)
        if not signature or signature["stage"] != stage:
            continue
        try:
            layout = describe(name, stage, data, fetches.get(name))
        except ValueError as error:
            # The GSR2 format lacks an address map above this bound. Never
            # truncate the resource table or treat it as contiguous SGPRs.
            if str(error) == "Invalid GSR2 descriptor length" and len(data) >= 48:
                words, = struct.unpack_from("<Q", data, 40)
                if words > 128 and not words % 4 and 48 + 4*words <= len(data):
                    checked[name] = str(error)
            continue
        if match[2] == "0" and stage == "fragment":
            contract = binding_contract(required, declarations, match[1], layout)
            diff = list(mismatches(contract, layout, signature))
            if any(d["reason"] == "texture-type" for d in diff):
                checked[name] = "static texture type mismatch"
            elif (layout["format"] == "GSR2" and any(u[0] == 0x13 for u in program["usage"]) and
                  any(d["reason"] == "unproven-image-source" for d in diff)):
                checked[name] = "flattened texture table requires GCN descriptor walker"
    for f in required["files"]:
        if f["path"] != "eboot.bin":
            continue
        for group in f.get("embedded", {}).get("groups", []):
            for row in group["rows"]:
                ids = {r["stage"]: r["id"] for r in row}
                if set(ids) != {"vertex", "fragment"} or not set(ids.values()) <= guarded:
                    continue
                if any(not any(banks[bank].get("g3_"+key+"_0", {}).get("stage") == stage
                               for bank in ("guest", "supplement")) for stage, key in ids.items()):
                    pairs.add((int(ids["vertex"], 16), int(ids["fragment"], 16)))
    return dict(version=1, requirements=required["sha256"], checked=sorted(checked),
                pairs=b"".join(struct.pack("<QQ", *pair) for pair in sorted(pairs))), checked


def compare(required, product):
    issues = defaultdict(list)
    if product["identity"].get("diagnostic"):
        issues["unproven-diagnostic-routing"].append("First-battle conditional override")
    banks, base = product["banks"], product["programs"]
    mobile, guest = banks["supplement"], banks["guest"]
    extra = product["compiled"]
    if not extra or extra.get("version") != 1:
        issues["unproven-supplement-input"].append("no compiler receipt in shaders.img")
        extra = {}
    compiled = extra.get("programs", {})
    duplicates = extra.get("duplicates", [])
    for pair in duplicates:
        if (pair["selected"] != pair["shadowed"] or pair["shadowed"].get("unsupported")) and not equivalent_variant(pair, compiled):
            code = ("conflicting-input" if pair["selected"]["sha256"] != pair["shadowed"]["sha256"]
                    else "unproven-duplicate-metadata")
            issues[code].append(pair["name"])
    aliases, fetches = product["variants"], product["fetches"]
    recipes = {**product["recipes"], **product["layouts"]}
    # Validate all declarations, including functions outside the required set.
    for bank, symbols in (("display", {"g3_screen_vertex": "vertex", "g3_screen_fragment": "fragment",
                                       "g3_read_depth": "compute"}),
                          ("supplement", {"g3_video_gamma": "compute", "g3_ps4_material_detile": "compute"})):
        for name, stage in symbols.items():
            if banks[bank].get(name, {}).get("stage") != stage:
                issues["missing-utility-export"].append([bank, name, stage])
    for source, rows in (("guest", base), ("supplement", compiled)):
        for name, row in rows.items():
            match = package.NAME.fullmatch(name)
            stage = package.STAGES.get(row.get("stage"))
            if (not match or not stage or row.get("source") != "0x"+name[3:]+".spv" or
                    not re.fullmatch("[0-9a-f]{64}", row.get("sha256", ""))):
                issues["bad-declaration"].append(name)
                continue
            if source == "guest":
                export = guest.get(name)
            else:
                target = aliases.get(name, name)
                export = mobile.get(name) or guest.get(target)
                if stage == "vertex" and mobile.get("clip_"+name, {}).get("stage") != stage:
                    issues["missing-viewport-export"].append(name)
                if name not in mobile and row["sha256"] != base.get(target, {}).get("sha256"):
                    issues["alias-source-mismatch"].append([name, target])
                for label, records in (("layout", product["layouts"]), ("fetch", fetches)):
                    actual = package.digest(records[name]) if name in records else None
                    if actual != row.get(label):
                        issues["compiled-"+label+"-mismatch"].append(name)
            if not export:
                issues["missing-export"].append([source, name])
            elif export["stage"] != stage:
                issues["wrong-stage"].append([source, name, stage, export["stage"]])
    for name, target in aliases.items():
        if (not package.NAME.fullmatch(name) or not package.NAME.fullmatch(target)
                or name.rsplit("_", 1)[0] != target.rsplit("_", 1)[0] or
                target not in guest or name not in recipes or name in mobile):
            issues["invalid-alias"].append([name, target])
    for name in fetches.keys()-recipes.keys():
        issues["orphan-fetch"].append(name)
    for name in guest.keys()-base.keys():
        issues["undeclared-guest-export"].append(name)
    for name in mobile.keys() | product["layouts"].keys() | aliases.keys():
        if package.NAME.fullmatch(name.removeprefix("clip_")) and name.removeprefix("clip_") not in compiled:
            issues["undeclared-supplement"].append(name)

    required_ids = required["programs"]
    declarations = requirements.declarations_for(required)
    plan = product.get("routes")
    rejected = {}
    routed_pairs = []
    if plan is not None:
        prebake = product.get("prebake")
        if not prebake or not product["identity"].get("checked_pairs_linked"):
            raise ValueError("State-checked routes need a matching runtime and shader bank")
        ids = {key for item in prebake["objects"] for key in item["ids"]}
        expected, rejected = runtime_plan(required, banks, recipes, aliases, fetches, ids)
        if plan != expected:
            raise ValueError("Shader routes disagree with independent program bindings")
        routed_pairs = [[f"{v:016x}", f"{p:016x}"] for v, p in struct.iter_unpack("<QQ", plan["pairs"])]
    # Reproduce the image route decision first. The signed app can supply
    # additional compiler maps but cannot reactivate an excluded variant.
    bindings = product.get("resource_bindings", {})
    recipes.update(bindings.get("layouts", {}))
    fetches = {**fetches, **bindings.get("fetches", {})}
    for name in bindings.get("live", ()):
        if name not in rejected:
            rejected[name] = "missing compiler resource map"
            if not product["identity"].get("indexed_first_use_linked"):
                issues["missing-compiler-resolver"].append(name)
    variants = defaultdict(dict)
    for name in sorted(set(base) | set(compiled) | set(recipes) | set(guest) | set(mobile) | set(aliases)):
        if not (match := package.NAME.fullmatch(name)):
            if name in recipes:
                issues["unindexable-layout"].append(name)
            continue
        ident, part = match.groups()
        if int(part) >= 32:
            issues["unindexable-variant"].append(name)
            continue
        program = required_ids.get(ident)
        stage = program["stage"] if program else package.STAGES.get(
            compiled.get(name, base.get(name, {})).get("stage"))
        bank, target = runtime_name(name, stage, aliases, mobile)
        signature = banks[bank].get(target)
        # Nonzero fragment recipes are alternatives, not evidence that
        # the normal renderer can select them under a particular binding.
        route = ("compute" if stage == "compute" else "entry" if part == "0" else
                 "conditional-vertex" if stage == "vertex" else "fragment-candidate")
        row = dict(bank=bank, target=target, stage=stage, route=route, indexed=name in recipes)
        variants[ident][part] = row
        if not program:
            issues["unattributed-generated-id"].append(name)
        if stage == "compute":
            if not signature or signature["stage"] != "compute":
                issues["unroutable-variant"].append([name, bank, target])
            continue
        if name not in recipes:
            # Functions for compute and fullscreen passes do not always have
            # indexed recipes. Report them separately from missing functions.
            continue
        if not signature:
            issues["unroutable-variant"].append([name, bank, target])
            continue
        if signature["stage"] != stage:
            issues["selection-stage-mismatch"].append([name, target, stage, signature["stage"]])
            continue
        if name in rejected:
            row.update(route="checked-specialization", inactive_recipe=rejected[name])
            issues["unproven-prebake-domain"].append(name)
            continue
        try:
            layout = describe(name, stage, recipes[name], fetches.get(name))
        except ValueError as exc:
            issues["invalid-layout"].append([name, str(exc)])
            continue
        row["layout"] = layout
        if stage == "vertex" and layout["attributes"] and layout["format"] == "G3L2" and name not in fetches:
            issues["unproven-fetch"].append(name)
        if program and stage in ("vertex", "fragment"):
            contract = binding_contract(required, declarations, ident, layout)
            row["incompatible"] = list(mismatches(contract, layout, signature))

    if required["source"] != "dump":
        issues["incomplete-input"].append("A resource image alone omits executable and system resources")
    for file in required["files"]:
        for gap in file["gaps"]:
            issues["input-"+gap].append(file["path"])
    issues["duplicate-conflict"].extend(required["conflicts"])
    guarded = set()
    prebake = product.get("prebake")
    if prebake:
        if prebake["requirements_sha256"] != required["sha256"]:
            raise ValueError("Prebake bank built for a different independent inventory")
        for item in prebake["objects"]:
            owner = required_ids.get(item["owner"])
            for ident in item["ids"]:
                program = required_ids.get(ident)
                if (not program or not owner or not program.get("abi_sha256") or
                        (program.get("embedded_header") and ident != item["owner"]) or
                        any(item[key] != program[key] for key in ("stage", "length", "code_sha256")) or
                        any(program.get(k) != owner.get(k) for k in
                            ("stage", "length", "code_sha256", "abi_sha256", "inputs_sha256", "usage"))):
                    raise ValueError("Prebake route disagrees with required program " + ident)
                guarded.add(ident)
    present = 0
    for ident, program in required_ids.items():
        stage = program["stage"]
        contract = program["contract"]
        if contract["unresolved"]:
            for gap in contract["unresolved"]:
                issues["unproven-"+gap].append(ident)
        catalog = product["catalog"].get(ident)
        if catalog:
            raw_stage, sha, path, offset, size = catalog
            if (shader_inventory.STAGES.get(raw_stage) != stage or program["code_sha256"] != sha or
                    program["length"] != size or not any(s["file"] == path and s["offset"] == offset
                                                        for s in program["sites"])):
                issues["catalog-mismatch"].append(ident)
        elif any(s["file"].lower().endswith(".wad") for s in program["sites"]):
            issues["missing-catalog-row"].append(ident)
        available = variants.get(ident)
        if not available:
            if ident in guarded:
                if stage == "compute" and not product["identity"].get("compute_prebake_linked"):
                    issues["missing-compute-dispatch"].append(ident)
                if (stage in ("vertex", "fragment") and program.get("embedded_header")
                        and not any(ident in pair for pair in routed_pairs)):
                    issues["missing-embedded-route"].append(ident)
                # A real Metal function exists, but additional views, resource
                # formats or draw states can still need another specialization.
                present += 1
                issues["unproven-prebake-domain"].append(ident)
            else:
                issues["missing-program"].append(ident)
            continue
        present += 1
        # Embedded fullscreen and compute programs use a direct library
        # lookup. An indexed fragment alias cannot satisfy that entry.
        if any(site["file"] == "eboot.bin" for site in program["sites"]):
            name = "g3_"+ident+"_0"
            bank = "supplement" if name in mobile else "guest"
            if banks[bank].get(name, {}).get("stage") != stage:
                issues["missing-direct-export"].append([bank, name, stage])
        if stage not in ("vertex", "fragment"):
            if "0" not in available:
                issues["missing-entry-variant"].append(ident)
            continue
        first = str(contract["first_recipe"])
        selected = available.get(first)
        if selected is None:
            issues["missing-entry-variant"].append(ident)
        elif not selected["indexed"]:
            issues["missing-layout"].append(ident)
        elif selected.get("incompatible"):
            # Never accept an alternative just because it exists. This path
            # has to validate the layout and function selected by the runtime.
            candidates = [k for k, v in available.items() if v.get("incompatible") == []]
            for group, unproven in (("unproven-image-source", True), ("binding-mismatch", False)):
                differences = [d for d in selected["incompatible"]
                               if d["reason"].startswith("unproven-") == unproven]
                if differences:
                    issues[group].append(dict(id=ident, selected=selected["target"],
                                              differences=differences, candidates=candidates))
    for key in product["catalog"].keys()-required_ids.keys():
        issues["unattributed-catalog-row"].append(key)
    problems = {k: sorted(v, key=str) for k, v in sorted(issues.items()) if v}
    # A linked compiler is a recovery path. It does not prove that every
    # program, fetch and resource class can be translated on the device.
    missing = problems.get("missing-program", ())
    split = {stage: sum(required_ids[key]["stage"] == stage for key in missing)
             for stage in ("vertex", "fragment", "compute")}
    return dict(schema="g3-coverage-v1", missing_offline_by_stage=split, status="blocked" if problems else "pass",
                title=required["title"], version=required["version"], requirements_sha256=required["sha256"],
                product=product["identity"], inventory=shader_inventory.summarize(required),
                ids_with_artifacts=present, exports={k: len(v) for k, v in banks.items()},
                counts={k: len(v) for k, v in problems.items()}, issues=problems, variants=variants,
                functions=banks, duplicate_inputs=duplicates, families=families(required_ids, variants.keys() | guarded),
                prebaked_ids=len(guarded), prebake=prebake,
                inactive_recipes=rejected, checked_pairs=routed_pairs)


def audit_compiler_order(product, cache):
    """Re-extract all original compiler inputs, including shadowed guest exports."""
    import resource_bindings
    from collections import Counter
    from shaders import entry_point

    plans = product["resource_bindings"]
    checked = set((product.get("routes") or {}).get("checked", ()))
    counts = Counter()
    for name, row in product["programs"].items():
        path = cache / row["source"]
        source = path.read_bytes()
        if package.digest(source) != row["sha256"] or entry_point(source)[0] != row["stage"]:
            raise ValueError("Wrong compiler input for "+name)
        record = resource_bindings.capture(path, row)
        if not record or ("bindings" in row and record != row["bindings"]):
            raise ValueError("Missing or different compiler output for "+name)
        plan, fetch = bytes.fromhex(record["layout"]), bytes.fromhex(record["fetch"]) or None
        stage = package.STAGES[row["stage"]]
        signature = product["banks"]["guest"][name]
        if stage != "compute":
            check_argument_bounds(name, stage, signature, plan, fetch)
        counts["guest_inputs"] += 1
        if name in plans["layouts"]:
            if (plan, fetch) != (plans["layouts"][name], plans["fetches"].get(name)):
                raise ValueError("Signed plan differs from cache for "+name)
            counts["checked" if name in checked else "indexed_guest"] += 1
    for name, row in product["compiled"]["programs"].items():
        stage = package.STAGES[row["stage"]]
        if stage == "compute":
            continue  # Dispatch-specific access and slots are checked in shader_dispatch.
        target = product["variants"].get(name, name)
        mobile = product["banks"]["supplement"]
        signatures = [mobile.get(name) or product["banks"]["guest"][target]]
        if "clip_"+name in mobile:
            signatures.append(mobile["clip_"+name])
        for signature in signatures:
            check_argument_bounds(name, stage, signature, product["layouts"][name], product["fetches"].get(name))
        counts["supplement_inputs"] += 1
    return dict(counts)


def check_argument_bounds(name, stage, signature, plan, fetch):
    layout = describe(name, stage, plan, fetch)
    for difference in mismatches({"textures": []}, layout, signature):
        if difference["reason"].endswith("-outside-layout"):
            raise ValueError(f"{name} AIR resource outside compiler plan: {difference}")


def verify(ipa, image, touchnx, manifest, output, *, deps=None, air_cache=None, binding_cache=None):
    data = requirements.load(manifest, requirements.SCHEMA)
    product = package.inspect(ipa, image, touchnx, air_cache=air_cache)
    if product.get("internal_profiles") is not None:
        from paired_profiles import version_for_manifest
        version = version_for_manifest(product["internal_profiles"])
        version.check(data["title"], data["version"], data["eboot_sha256"])
    result = compare(data, product)
    if binding_cache:
        result["compiler_order"] = audit_compiler_order(product, binding_cache)
    if product.get("prebake"):
        if deps is None:
            result["issues"]["unverified-gcn-objects"] = ["Pass --deps with the Play compiler dependencies"]
            result["counts"]["unverified-gcn-objects"] = 1
            result["status"] = "blocked"
        else:
            import verify_prebake
            result["verified_specializations"] = verify_prebake.verify(
                deps, image, *product["prebake_span"], data, product["prebake"])
    shader_dispatch.finalize(data, product, result)
    with output.open("w") as stream:
        json.dump(result, stream, sort_keys=True, separators=(",", ":"))
    detail = {"issues", "runtime_checks", "variants", "functions", "duplicate_inputs",
              "families", "prebake", "inactive_recipes", "checked_pairs"}
    print(json.dumps({k: v for k, v in result.items() if k not in detail}, indent=2))
    if result["status"] != "pass":
        raise ValueError(f"iPhone shader coverage blocked. See {output}")
    identity=result["product"]
    if identity.get("bundled_pso") is not None:
        # Keep the exported stage catalogue out of the public report. The
        # local signing transaction can seal it after a full coverage pass.
        from shader_package import pso_exports
        identity=dict(identity,pso_exports=pso_exports(product["banks"],product.get("prebake")))
    return identity


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("ipa", "shaders", "touchnx", "requirements", "output"):
        parser.add_argument("--"+key, type=Path, required=True)
    parser.add_argument("--deps", type=Path, help="Play compiler dependencies for GCN and AIR verification")
    parser.add_argument("--binding-cache", type=Path, help="Re-extract every guest resource map from its compiler cache")
    args = parser.parse_args()
    try:
        verify(args.ipa, args.shaders, args.touchnx, args.requirements, args.output, deps=args.deps,
               binding_cache=args.binding_cache)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        parser.exit(1, str(error)+"\n")


if __name__ == "__main__":
    main()
