# SPDX-License-Identifier: GPL-2.0-or-later
"""Separate evidence about the shipped paths from values supplied by future draws."""
from collections import defaultdict

# Bootstrap.h and Submit.c define these adapter ABIs. Check independently
# against the header recovered from the original game and the final AIR.
COPY, AMBIENT, VOLUME, PREBAKED = range(1, 5)
_SUPPORT = {
    COPY: (((27, 1, 2, 0), (0, 0, 4, 3), (2, 0, 12, 0), (4, 0, 16, 3)), (8, 8, 1)),
    AMBIENT: (((10, 0, 0, 1), (26, 0, 2, 0)), (8, 8, 1)),
    VOLUME: (((10, 0, 0, 3), (26, 0, 4, 0), (2, 15, 6, 0)), (8, 8, 1)),
}
_BUFFER_CS = (((0, 0, 4, 0), (4, 0, 8, 0), (2, 0, 12, 0)), (64, 1, 1))
# Per variant, in Metal argument order. The copy adapter selects _1 when
# both guest descriptors are unbound. That entry must also exist.
_DIRECT = {
    COPY: ([0, 1, 25], [(("texture2d", "sample"), ("texture2d", "write")), ()]),
    AMBIENT: ([0, 1], [(("texture2d_array", "write"),)]),
    VOLUME: ([0, 1, 2, 25], [(("texture3d", "write"),)]),
}


def compute_contract(ident, program, mode, product, verified_ids):
    identity = product["identity"]
    if not program.get("embedded_header"):
        return False
    abi = tuple(map(tuple, program["usage"] or ())), tuple(program.get("threads", ()))
    if mode == PREBAKED:
        return bool(abi in (_BUFFER_CS, _SUPPORT[VOLUME]) and ident in verified_ids and
                    identity.get("compute_prebake_linked"))
    if not identity.get("compute_direct_linked") or _SUPPORT.get(mode) != abi:
        return False
    buffers, cases = _DIRECT[mode]
    banks = product["banks"]
    for variant, textures in enumerate(cases):
        name = f"g3_{ident}_{variant}"
        entry = banks["supplement"].get(name, banks["guest"].get(name))
        if (not entry or entry["stage"] != "compute" or entry["samplers"] or entry["buffers"] != buffers or
                entry["textures"] != {i: view for i, (view, _) in enumerate(textures)}):
            return False
        access = entry.get("access", {})
        if (access.get("buffer", {}) != {i: "read" for i in buffers} or
                access.get("texture", {}) != {i: mode for i, (_, mode) in enumerate(textures)}):
            return False
        if any(i in entry.get("unused", {}).get("texture", ()) for i in range(len(textures))):
            return False
    return True


def known_table(program):
    # The resource-table and sampler-table walkers are implemented by
    # static_fragment.py and GCN. Never recategorize unknown usage kinds.
    if program["stage"] != "fragment":
        return False
    usage = program["usage"] or []
    tables = set()
    for kind, slot, reg, flags in usage:
        if kind in (0, 1, 2, 0x1b):
            continue
        if (kind not in (0x13, 0x15) or flags != 16 or not 0 <= reg <= 14 or
                not 0 <= slot < 64 or kind in tables):
            return False
        tables.add(kind)
    return 0x13 in tables


def finalize(required, product, report):
    """Only invoked after checking the actual image, GCNS payloads and AIR.

    A possible later binding is never evidence for a missing offline entry.
    No signing mode, game location, playthrough or per-ID exception is used.
    """
    programs = required["programs"]
    identity = product["identity"]
    checked = report.get("verified_specializations")
    bank = product.get("prebake")
    verified_ids = set()
    if checked and bank:
        if (checked["objects"] != len(bank["objects"]) or checked["routes"] != bank["routes"] or
                checked["libraries"] != bank["libraries"] or not identity.get("prebake_linked")):
            raise ValueError("Incomplete linked specialization evidence")
        if any(n for kind, n in checked.get("compiler_omitted_arguments", {}).items()
               if kind != "vertex_clip_plane_buffer"):
            raise ValueError("Unaccounted argument absent from a linked specialization")
        verified_ids = {i for obj in bank["objects"] for i in obj["ids"]}
    graphics = verified_ids if identity.get("indexed_first_use_linked") else set()
    adapters = identity.get("compute_adapters", {})
    compute = {i for i, p in programs.items() if p["stage"] == "compute"}
    good_cs = {i for i in compute if compute_contract(i, programs[i], adapters.get(i), product, verified_ids)}
    blocked, runtime = defaultdict(list), defaultdict(list)
    for i in sorted(compute - good_cs):
        blocked["compute-dispatch-or-binding"].append(i)
    for i in sorted(adapters.keys() - compute):
        blocked["unattributed-compute-adapter"].append(i)

    def guarded(reason, value):
        if not isinstance(value, str):
            return False
        ident = value
        if reason == "unproven-prebake-domain" and value in report["inactive_recipes"]:
            if not identity.get("checked_pairs_linked"):
                return False
            ident = value.split("_")[1]
        p = programs.get(ident)
        if not p:
            return False
        if p["stage"] == "compute":
            return ident in good_cs and reason in (
                "unproven-compute-descriptor-domain", "unproven-indirect-or-unsupported-resources",
                "unproven-unknown-texture-semantic", "unproven-prebake-domain")
        if ident not in graphics:
            return False
        if reason == "unproven-prebake-domain":
            return True
        if reason == "unproven-indirect-or-unsupported-resources":
            return known_table(p)
        if reason == "unproven-vertex-fetch-domain":
            return p["stage"] == "vertex" and any(u[0] == 0x12 for u in p["usage"])
        if reason == "unproven-additional-view-domain":
            return bool(p["contract"]["textures"])
        if reason == "unproven-unknown-texture-semantic":
            # No material technique exists for these executable passes.
            # The static source locations were checked by binding_contract
            # or the program only has a checked, descriptor-driven pair.
            return bool(p["stage"] == "fragment" and p.get("embedded_header") and
                        identity.get("checked_pairs_linked") and
                        (any(ident == ps for _, ps in report["checked_pairs"]) or
                         report["variants"].get(ident, {}).get("0", {}).get("incompatible") == []))
        return False

    for reason, entries in report["issues"].items():
        for entry in entries:
            if guarded(reason, entry):
                runtime[reason.removeprefix("unproven-")].append(entry)
            else:
                blocked[reason].append(entry)
    if report["ids_with_artifacts"] != len(programs):
        blocked["incomplete-offline-count"].append(report["ids_with_artifacts"])
    report.update(status="blocked" if blocked else "pass", scope="static-package-and-linked-routes",
                  issues=dict(blocked), counts={k: len(v) for k, v in blocked.items()},
                  runtime_checks=dict(runtime), runtime_counts={k: len(v) for k, v in runtime.items()},
                  verified_compute_adapters=len(good_cs))
