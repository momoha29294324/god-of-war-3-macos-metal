#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reconstruct a completed Play frame from a private Mac battle diagnostic run."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import runpy
import statistics

PROF = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                          "packaging/ios/third_party/nxnative/dm/tools/gpuprof.py"))
ATTACH = {"color", "depth", "stencil"}
BREAKS = ("target compute upload hazard readback query submit present barrier capacity fullscreen "
          "label predicate memory dma exposure transfer segment longpass inputs outputs").split()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_trace(lines):
    """Bindings can precede encoder creation, including intervening resolves."""
    jobs = {}
    job = node = None
    bindings, transfers = [], []
    for number, line in enumerate(lines, 1):
        token, *args = line.split()
        error = f"Invalid trace at line {number}: {line.strip()}"
        if token == "job":
            key = int(args[0])
            require(job is None and (not jobs or key == max(jobs)+1), error)
            job = jobs[key] = dict(job=key, nodes=[], outputs=[], commits={})
            continue
        require(job is not None, error)
        if token == "begin":
            idx, kind, seg = args
            require(node is None and int(idx) == len(job["nodes"]) and kind in {"R", "C", "B"}, error)
            node = dict(id=int(idx), kind=kind, segment=int(seg), images=[], draws=[])
            job["nodes"].append(node)
            if kind == "C":
                node["images"].extend(transfers)
                transfers = []
        elif token == "image":
            role, slot, root, view, *dims = args
            mip, layer, w, h, d, samples, fmt, levels = map(int, dims)
            im = dict(root=root, view=view, mip=mip, layer=layer, width=w, height=h,
                      depth=d, samples=samples, format=fmt, levels=levels, role=role, slot=int(slot))
            if role in ("vs", "ps"):
                bindings.append(im)
            elif role == "transfer":
                im["role"] = "write" if int(slot) else "sample"
                transfers.append(im)
            elif role == "output":
                require(job["outputs"] and job["outputs"][-1]["slot"] == int(slot), error)
                job["outputs"][-1]["image"] = im
            else:
                require(node and role in ATTACH | {"sample", "write", "copy", "readback", "optimize", "resolve"}, error)
                node["images"].append(im)
        elif token == "actions":
            require(node and node["images"], error)
            im = node["images"][-1]
            require(im["role"] in ATTACH and "load" not in im, error)
            level, layer, load, store = map(int, args)
            im.update(mip=im["mip"]+level, layer=im["layer"]+layer, load=load, store=store)
        elif token == "visibility":
            require(node and "visibility" not in node, error)
            node["visibility"] = list(map(int, args))
        elif token == "predicate":
            require(node and "pending" not in node, error)
            node["pending"] = list(map(int, args))
        elif token == "shadow-hold":
            require(node and node["kind"] == "R" and len(args) == 1 and "shadow_hold" not in node and
                    0 < int(args[0]) == len(node["draws"]) < 512, error)
            node["shadow_hold"] = int(args[0])
        elif token == "quad-hold":
            require(node and node["kind"] == "R" and len(args) == 1 and "quad_hold" not in node and
                    0 < int(args[0]) == len(node["draws"]) < 256, error)
            node["quad_hold"] = int(args[0])
        elif token == "mesh":
            require(node and node["kind"] == "R" and len(args) == 3 and "mesh" not in node, error)
            fields, stride, mask = map(int, args)
            require(3 <= fields <= 12 and stride in (20, 28, 32, 40) and
                    0 < mask < (1 << fields) and not mask & 1, error)
            node["mesh"] = dict(attributes=fields, stride=stride, shared_mask=mask)
        elif token == "quad":
            require(node and node["kind"] == "R" and not args and "packed" not in node, error)
            node["packed"] = True
        elif token == "overlay":
            require(node and node["kind"] == "R" and node["draws"] and len(args) == 1, error)
            switches = node.setdefault("overlay", [])
            index = len(node["draws"])
            require(int(args[0]) == 1 + len(switches) % 2 and (not switches or switches[-1][0] < index), error)
            switches.append((index, int(args[0])))
        elif token == "draw":
            require(node and node["kind"] == "R", error)
            vs, ps, indices, instances, query, predicate = args
            counter = node.pop("pending", None)
            require(bool(counter) == bool(int(predicate)), error)
            node["draws"].append(dict(counter=counter, vs=vs, ps=ps, indices=int(indices), instances=int(instances),
                                      query=int(query), predicate=int(predicate), bindings=bindings))
            if mesh := node.pop("mesh", None):
                require("packed" not in node and any(t["role"] == "depth" for t in node["images"]), error)
                node["draws"][-1]["mesh"] = mesh
                node["mesh_draws"] = node.get("mesh_draws", 0) + 1
                node["mesh_fields"] = node.get("mesh_fields", 0) + mesh["shared_mask"].bit_count()
            if node.pop("packed", False):
                require((vs, ps) == ("558438755163cc2e", "55843875f540132a") and
                        (indices, instances, query, predicate) == ("6", "1", "0", "0"), error)
                node["draws"][-1]["interleaved"] = True
                node["quads"] = node.get("quads", 0) + 1
            bindings = []
        elif token == "break":
            require(node and node["draws"] and 0 <= int(args[0]) < len(BREAKS), error)
            node["break"] = BREAKS[int(args[0])]
            for im in node["images"]:
                if im["role"] in ("depth", "stencil"):
                    im["store"] = 0 if int(args[1]) else 1
        elif token == "end":
            require(node and node["id"] == int(args[0]) and "pending" not in node and
                    "packed" not in node and "mesh" not in node, error)
            node["count"] = int(args[1])
            require(not node["draws"] or len(node["draws"]) == node["count"], error)
            if "shadow_hold" in node:
                index = node["shadow_hold"]
                first = node["draws"][0]
                require(index < len(node["draws"]) and not node["draws"][index]["predicate"] and
                        (first["vs"], first["ps"]) == ("a80c854a2e2637ea", "a80c854a850abe7d") and
                        node["images"] and shadow_depth(node, node["images"][0]["root"], 2) and
                        not any(d["query"] for d in node["draws"]), error)
            if "quad_hold" in node:
                index = node["quad_hold"]
                require(index < len(node["draws"]) and node["draws"][index].get("interleaved"), error)
            node = None
        elif token == "commit":
            seg, reason = args
            require(node is None and int(seg) == len(job["commits"]), error)
            job["commits"][int(seg)] = reason
        elif token == "eop":
            ingress, slot, write = map(int, args)
            job["outputs"].append(dict(ingress=ingress, slot=slot, write=write, after=len(job["nodes"])))
        elif token == "seal":
            require(not bindings and not transfers and node is None, error)
            job["ingress"] = int(args[0])
            job = None
        else:
            raise ValueError(error)
    require(job is None and jobs, "Truncated or empty capture")
    return jobs


def read_log(lines):
    labels, flips = defaultdict(list), defaultdict(list)
    matches = Counter()
    timing = []
    for line in lines:
        if "[gpuprof]" in line:
            timing.append(line)
        elif line.startswith("[gnm-program] "):
            _, job, idx, op, shader, *groups = line.split()
            labels[int(job[1:]), int(idx)].append(dict(op=op, shader=shader, size=list(map(int, groups))))
        elif line.startswith("VideoOut guest-eop "):
            fields = dict(pair.split("=") for pair in line.split()[2:])
            if fields["directMatch"] == "1" and fields["slot"] == fields["writerSlot"]:
                matches[int(fields["job"]), int(fields["slot"]), int(fields["write"])] += 1
        elif line.startswith("[graph-flip] "):
            flip, ingress, slot, write = map(int, line.split()[1:])
            flips[ingress, slot, write].append(flip)
    counters, totals = PROF["parse"](timing)
    return counters, totals, labels, flips, matches


def joined_output(node):
    programs = node["programs"]
    return (node["kind"] == "R" and node["count"] == 2 and not node["draws"] and
            [(p["op"], p["shader"]) for p in programs] ==
            [("fullscreen", "2bde139bde4ef56e"), ("fullscreen", "6d2dc8a47f6d9c23")] and
            programs[0]["size"] == programs[1]["size"] and
            [(i["role"], i["slot"]) for i in node["images"]] == [("color", 0), ("sample", 0)] and
            node["images"][0]["root"] != node["images"][1]["root"])


def joined_fills(node):
    programs, images = node["programs"], node["images"]
    return (node["kind"] == "R" and node["count"] == 2 and not node["draws"] and
            [(p["op"], p["shader"]) for p in programs] == [("fullscreen", "2bde139bde4ef56e")]*2 and
            programs[0]["size"] == programs[1]["size"] and
            [(i["role"], i["slot"], i["format"]) for i in images] ==
            [("color", 0, 80), ("color", 1, 81)] and
            images[0]["root"] != images[1]["root"] and
            len({(i["width"], i["height"]) for i in images}) == 1 and
            all(i["samples"] == 1 and i.get("load") == 0 and i.get("store") == 1 for i in images))


def join_job(job, evidence):
    counters, totals, labels, flips, matches = evidence
    key, nodes = job["job"], job["nodes"]
    measured = counters.get(key, [])
    require(key in totals and len(nodes) == totals[key]["encoders"] and nodes, f"Missing counters F{key}")
    by_id = {stamp.idx: stamp for stamp in measured}
    require(len(by_id) == len(measured) and set(by_id) <= set(range(len(nodes))), f"Bad ordinals F{key}")
    for node in nodes:
        idx = node["id"]
        stamp = by_id.get(idx)
        if stamp is None:
            # A clear without a vertex stage can have no timestamp pair.
            require(node["kind"] == "R" and node["count"] == 0 and not labels[key, idx] and
                    any(i.get("load") == 2 for i in node["images"]), f"Missing timestamp F{key} e{idx}")
            node.update(us=None, start=None, programs=[])
            continue
        require(stamp.idx == idx and node["segment"] == stamp.seg and
                (node["kind"] == "R") == (stamp.kind == "R") and node["count"] == stamp.draws,
                f"Counter mismatch F{key} e{idx}")
        programs = labels[key, idx]
        node.update(us=stamp.us, start=stamp.start, programs=programs)
        if node["draws"]:
            require(len(programs) == 1 and programs[0]["op"] == "first-ps" and
                    programs[0]["shader"] == node["draws"][0]["ps"], f"Draw mismatch F{key} e{idx}")
        elif stamp.draws:
            require(joined_output(node) or joined_fills(node) or
                    (stamp.draws == 1 and len(programs) == 1 and programs[0]["op"] in {"fullscreen", "resize"}),
                    f"Unaccounted draws F{key} e{idx}")
        elif node["kind"] == "C":
            require(programs, f"Missing dispatch label F{key} e{idx}")
    require(len(job["outputs"]) == 1, f"F{key} does not have exactly one output")
    out = job["outputs"][0]
    identity = out["ingress"], out["slot"], out["write"]
    receipt = flips[identity]
    require(matches[identity] == 1, f"F{key} has no unique direct EOP writer match")
    require(out["ingress"] == job["ingress"] and out["write"] and "image" in out and len(receipt) == 1,
            f"F{key} has no unique matching VideoOut completion")
    job.update(flip=receipt[0], span_ms=totals[key]["span_ms"])


def dependencies(job):
    """Conservative texture versions. Load carries the prior version through a pass.
    A store is a possible producer even for read-only depth. Do not infer dead stores.
    """
    edges, inputs, discarded = set(), set(), set()
    writers, resources, visibility = {}, {}, {}

    def name(im):
        return resources.setdefault(im["root"], f"T{len(resources)+1:03}")

    def read(im, plane, kind, dst):
        resource = name(im)
        key = resource, plane
        if key in writers:
            edges.add((writers[key], dst, resource, plane, kind))
        else:
            inputs.add((dst, resource, plane, kind, "discarded" if key in discarded else "external"))

    for n in job["nodes"]:
        idx = n["id"]
        if "visibility" in n:
            buffer, start, count = n["visibility"]
            for slot in range(start, start+count):
                visibility[buffer, slot] = idx
        attachments = [im for im in n["images"] if im["role"] in ATTACH]
        require(all("load" in a and a["load"] in (0, 1, 2) and a["store"] in (0, 1, 2, 3)
                    for a in attachments), f"Unresolved attachment actions e{idx}")
        writes = []
        for im in n["images"] + [b for d in n["draws"] for b in d["bindings"]]:
            require(im["mip"] == im["layer"] == 0, "Non-base subresource requires a range-aware trace")
            im["resource"] = name(im)
            role = im["role"]
            if role in ATTACH:
                if im["load"] == 1:
                    read(im, role, "load", idx)
                writes.append((im, role, im["store"] in (1, 3)))
            elif role in ("write", "resolve"):
                writes.append((im, "color", True))
            else:
                plane = {260: "depth", 261: "stencil", 252: "depth", 253: "stencil"}.get(im["format"], "color")
                read(im, plane, role, idx)
        for im, plane, keep in writes:
            key = im["resource"], plane
            if keep:
                writers[key] = idx
                discarded.discard(key)
            else:
                writers.pop(key, None)
                discarded.add(key)
        if n["kind"] == "C" and n["programs"][0]["op"] == "predicate":
            require(idx+1 < len(job["nodes"]) and any(d["predicate"] for d in job["nodes"][idx+1]["draws"]),
                    f"Unmatched predicate e{idx}")
            slots = Counter(tuple(d["counter"]) for d in job["nodes"][idx+1]["draws"] if d["counter"])
            for key in slots:
                resource = f"Q{key[0]}"
                if key in visibility:
                    edges.add((visibility[key], idx, resource, "buffer", "visibility"))
                else:
                    inputs.add((idx, resource, "buffer", "visibility", "external"))
            edges.add((idx, idx+1, "indirect", "buffer", "predicate"))
    out = job["outputs"][0]
    out["image"]["resource"] = resource = name(out["image"])
    src = writers.get((resource, "color"))
    require(src is not None and src < out["after"], "No final writer before EOP")
    edges.add((src, len(job["nodes"]), resource, "color", "output"))
    job.update(resources=len(resources), edges=sorted(edges), inputs=sorted(inputs),
               encoder_us=round(sum(n["us"] for n in job["nodes"] if n["us"] is not None), 1),
               draws=sum(n["count"] for n in job["nodes"]))


# First-battle hints only. Exact program IDs are labels, never resource evidence.
STAGES = {
    "29966d1be34790b4": "运动矢量准备", "782d705bc1c01219": "全分辨率深度转换",
    "475a4146e3a74097": "双目标合成",
    "5ef487a5facae08f": "半分辨率合成", "1b4f84d1cc5f5f9e": "全分辨率后处理",
    "a8c2265fd27a6203": "颜色分级（快照采样）", "b39d16879bf216de": "末段叠加",
    "6d2dc8a47f6d9c23": "输出转换", "2bde139bde4ef56e": "全屏填充",
}
MOTION = {"d0b03eebc03ffde3", "d5294e78f998dd83"}


def stage(n, main_colors):
    images = n["images"]
    program = n["programs"][0] if n["programs"] else {}
    shader = program.get("shader")
    if n["kind"] == "B":
        return "曝光回读" if any(i["role"] == "readback" for i in images) else "纹理复制"
    if n["kind"] == "C":
        if program["op"] == "exposure-tail":
            require(len(n["programs"]) == 1 and program["shader"] == "7c0bee17cbe29a81" and
                    len({i["root"] for i in images}) == 3 and all(i["format"] == 65 and i["samples"] == 1 for i in images) and
                    [(i["role"], i["slot"], i["width"], i["height"]) for i in images] ==
                    [("sample", 0, 40, 45), ("write", 1, 8, 9), ("write", 2, 1, 1)],
                    "Invalid exposure tail bindings")
            return "曝光缩减（线程组）"
        return {"ambient-groups": "环境光计算", "depth-stencil": "深度与模板提取",
                "depth-only": "深度提取", "predicate": "绘制条件计算"}.get(program["op"], "计算")
    colors = [i for i in images if i["role"] == "color"]
    depth = next((i for i in images if i["role"] == "depth"), None)
    if n.get("quads"):
        require(colors and depth and all((i["width"], i["height"], i["samples"]) == (1280, 720, 1)
                                         for i in colors+[depth]) and depth["format"] == 260 and
                all(i["format"] == 80 for i in colors), "Invalid quad attachment layout")
    if n.get("overlay"):
        stencil = next((i for i in images if i["role"] == "stencil"), None)
        roots = {i["root"] for i in colors}
        require(n["draws"] and (n["draws"][0]["vs"], shader) in
                {("423cbad4798c023d", "423cbad4a8ceedf0"), ("6247c40c7100f5f3", "6247c40ce8256acd")} and
                n["overlay"][-1][0] < n["count"] and len(colors) == len(roots) == 2 and
                {i["slot"] for i in colors} == {0, 1} and
                all(i["format"] == 80 and i["load"] == i["store"] == 1 for i in colors) and
                depth and stencil and depth["root"] == stencil["root"] and depth["root"] not in roots and
                depth["load"] == stencil["load"] == 2 and depth["format"] == 260 and
                all((i["width"], i["height"], i["samples"]) == (1280, 720, 1) for i in colors+[depth]) and
                all(not d["predicate"] and not d["query"] and
                    all(b["root"] not in roots and b["root"] != depth["root"] for b in d["bindings"])
                    for d in n["draws"]), "Invalid overlay attachment transition")
        return "末段叠加（保留双目标）"
    if n.get("quads") == n["count"]:
        return "末段四边形（交错顶点）"
    if not n["count"]:
        return "多采样解析" if any(i["role"] == "resolve" for i in images) else "清屏"
    if program.get("op") == "resize":
        return "深度缩放" if depth else "颜色缩放"
    if shader in ("29966d1be34790b4", "782d705bc1c01219"):
        label = "运动矢量准备与绘制" if shader == "29966d1be34790b4" and n["count"] > 1 else STAGES[shader]
        taps = {im["slot"]: im for im in images if im["role"] == "sample"}
        z, mask = taps.get(0), taps.get(1)
        if z and z["format"] == 260 and z["samples"] == 1:
            if shader == "782d705bc1c01219" and not mask:
                return label + "（直读深度）"
            if (shader == "29966d1be34790b4" and mask and mask["format"] == 261
                    and mask["root"] == z["root"] and mask["samples"] == 1):
                return label + "（直读深度和模板）"
        return label
    if shader == "a8c2265fd27a6203" and len(n["draws"]) == 1 and len(colors) == 1:
        bindings = n["draws"][0]["bindings"]
        if (colors[0]["load"] == 1 and colors[0]["format"] == 80 and len(bindings) == 1
                and bindings[0]["role"] == "ps" and bindings[0]["slot"] == 1 and bindings[0]["depth"] == 32):
            return "颜色分级（片上读取）"
    particle_depth = shader == "cf6a05f19eaf8a09" and bool(colors)
    if particle_depth or (shader == "2bde139bde4ef56e" and n["draws"]):
        offset = int(particle_depth)
        require(len(n["draws"]) >= 2+offset and len(colors) == 2 and depth and depth["load"] == 1+offset and
                all(i["load"] == 0 and i["format"] == 80 for i in colors) and
                len({i["root"] for i in colors + [depth]}) == 3 and
                all(d["ps"] == "2bde139bde4ef56e" and d["indices"] == 4 and not d["bindings"]
                    for d in n["draws"][offset:offset+2]), "Invalid particle pass prefix")
        if particle_depth:
            stencil = next((i for i in images if i["role"] == "stencil"), None)
            first = n["draws"][0]
            require(stencil and stencil["root"] == depth["root"] and stencil["load"] == 2 and
                    first["indices"] == 3 and len(first["bindings"]) == 1 and
                    first["bindings"][0]["role"] == "ps" and first["bindings"][0]["format"] == 260 and
                    first["bindings"][0]["root"] not in {i["root"] for i in images},
                    "Invalid particle depth input")
            return "深度生成、双目标填充与粒子绘制" if n["count"] > 3 else "深度生成与双目标填充"
        return "双目标填充与粒子绘制" if n["count"] > 2 else "双目标填充（未接入粒子）"
    if shader == "2bde139bde4ef56e" and joined_output(n):
        return "全屏填充与输出转换"
    if shader == "2bde139bde4ef56e" and joined_fills(n):
        return "双目标填充"
    if shader in STAGES:
        return STAGES[shader]
    if not colors:
        return "深度绘制"
    color = colors[0]
    if color["resource"] in main_colors and len(colors) == 1 and depth:
        return "主场景着色"
    if shader in MOTION:
        return "运动矢量"
    if color["format"] == 65 and program.get("op") == "fullscreen":
        return "曝光缩减"
    if (color["width"], color["height"]) == (320, 180):
        return "低分辨率后处理"
    if (color["width"], color["height"]) == (640, 360):
        return "半分辨率特效"
    if len(colors) == 2:
        return "双目标绘制"
    return "颜色绘制"


def ping_pong(job):
    """Find A → B → A and longer feedback chains, requiring actual shader bindings."""
    pairs = {(a, b, r) for a, b, r, _, role in job["edges"] if role in ("ps", "sample")}
    targets, marked = [], set()
    for n in job["nodes"]:
        colors = [im for im in n["images"] if im["role"] == "color"]
        targets.append(colors[0] if len(colors) == 1 else None)
        i = n["id"]
        if i < 2:
            continue
        a, b, c = targets[-3:]
        if not (a and b and c and a["resource"] == c["resource"] != b["resource"]):
            continue
        if any(a[k] != b[k] for k in ("width", "height", "samples", "format")):
            continue
        if (i-2, i-1, a["resource"]) in pairs and (i-1, i, b["resource"]) in pairs:
            marked.update((i-2, i-1, i))
    return marked


def scene_color_writers(job):
    """Trace the composite's sampled versions through resolves and attachment loads."""
    consumers = {n["id"] for n in job["nodes"] if n["programs"] and
                 n["programs"][0]["shader"] == "475a4146e3a74097"}
    pending, loads = [], {}
    for src, dst, resource, plane, role in job["edges"]:
        if plane != "color":
            continue
        if role == "ps" and dst in consumers:
            pending.append((src, resource))
        elif role == "load":
            loads[dst, resource] = src

    writers = defaultdict(set)
    while pending:
        src, resource = pending.pop()
        node = job["nodes"][src]
        if node["kind"] != "R":
            continue
        # A resolve writes a different allocation. Match its own attachment
        # slot, then follow only the version actually loaded by this pass.
        images = node["images"]
        slots = {i["slot"] for i in images if i["role"] == "resolve" and i["resource"] == resource}
        for target in images:
            if target["role"] != "color":
                continue
            root = target["resource"]
            if slots:
                if target["slot"] not in slots or target["samples"] <= 1 or target["store"] not in (2, 3):
                    continue
            elif root != resource:
                continue
            if root in writers[src]:
                continue
            writers[src].add(root)
            if (src, root) in loads:
                pending.append((loads[src, root], root))
    return writers


def overlay_prefix_ranges(node):
    """One-based runs of the nine-input program with RT1 attached but masked."""
    runs = []
    for i, (start, outputs) in enumerate(node["overlay"]):
        if outputs != 1:
            continue
        end = node["overlay"][i+1][0] if i+1 < len(node["overlay"]) else len(node["draws"])
        for j in range(start, end):
            draw = node["draws"][j]
            if (draw["vs"], draw["ps"]) != ("45ba1f549ca1c413", "45ba1f5416e28ec2"):
                continue
            if runs and runs[-1][1] == j:
                runs[-1][1] += 1
            else:
                runs.append([j+1, j+1])
    return runs


SHADOW_PROGRAMS = {
    ("3af97853d381d0b6", "3af97853811d0c07"),
    ("78458896d381d0b6", "78458896aae103da"),
    ("3edcadc3d381d0b6", "3edcadc394cfdbf7"),
}


def shadow_depth(node, root, load):
    roles = ["depth", "stencil"] if load == 2 else ["depth"]
    return (node["kind"] == "R" and bool(node["draws"]) and
            [a["role"] for a in node["images"]] == roles and
            all((a["root"], a["width"], a["height"], a["samples"], a["format"], a["load"], a["store"]) ==
                (root, 2048, 2048, 1, 260, load, 1) for a in node["images"]))


def shadow_chains(job):
    """Follow the sampled version back through depth loads, stopping at its own clear."""
    sources = {(dst, resource, kind): src for src, dst, resource, plane, kind in job["edges"] if plane == "depth"}
    for n in job["nodes"]:
        if n["kind"] != "R" or len(n["draws"]) != 1:
            continue
        d = n["draws"][0]
        if ((d["vs"], d["ps"]) not in SHADOW_PROGRAMS or
                (d["indices"], d["instances"], d["query"], d["predicate"]) != (4, 1, 0, 0)):
            continue
        if [(t["role"], t["slot"], t["width"], t["height"], t["samples"], t["format"])
                for t in d["bindings"]] != [("ps", 0, 1280, 720, 1, 55), ("ps", 1, 2048, 2048, 1, 260)]:
            continue
        if [(a["role"], a["slot"], a["width"], a["height"], a["format"], a["load"], a["store"])
                for a in n["images"]] != [("color", 0, 1280, 720, 80, 1, 1), ("stencil", 0, 1280, 720, 260, 1, 1)]:
            continue
        color, stencil = n["images"]
        if color["samples"] not in (1, 2) or color["samples"] != stencil["samples"]:
            continue
        shadow = d["bindings"][1]
        writers = []
        dst, kind = n["id"], "ps"
        while (src := sources.get((dst, shadow["resource"], kind))) is not None:
            writer = job["nodes"][src]
            if src+1 != dst or writer.get("break") != ("barrier" if kind == "ps" else "longpass"):
                break
            writers.append(src)
            if shadow_depth(writer, shadow["root"], 2):
                yield dict(depth=writers[::-1], projection=n["id"], resource=shadow["resource"])
                break
            if not shadow_depth(writer, shadow["root"], 1):
                break
            dst, kind = src, "load"


def annotate(job):
    main = scene_color_writers(job)
    groups = {}
    alternating = ping_pong(job)
    job["shadow_chains"] = list(shadow_chains(job))
    shadows = {i: "阴影深度" for chain in job["shadow_chains"] for i in chain["depth"]}
    shadows.update({chain["projection"]: "阴影投影" for chain in job["shadow_chains"]})
    for n in job["nodes"]:
        title = stage(n, main[n["id"]])
        title = shadows.get(n["id"], title)
        if n.get("overlay"):
            n["overlay_prefix"] = overlay_prefix_ranges(n)
        if n["id"] in alternating:
            color = next(i for i in n["images"] if i["role"] == "color")
            title = f'{color["width"]}×{color["height"]} 交替读写'
        n["stage"] = title
        group = groups.setdefault(title, dict(stage=title, ids=[], draws=0, us=0, missing=0))
        group["ids"].append(n["id"])
        group["draws"] += n["count"]
        if n["us"] is None:
            group["missing"] += 1
        else:
            group["us"] = round(group["us"] + n["us"], 1)
        n["shaders"] = Counter(draw["ps"] for draw in n["draws"])
    job["groups"] = sorted(groups.values(), key=lambda row: -row["us"])


def load_capture(directory):
    with (directory / "frame-graph.trace").open() as f:
        jobs = read_trace(f)
    with (directory / "play.log").open() as f:
        evidence = read_log(f)
    summary = json.loads((directory / "summary.json").read_text())
    require(summary.get("frame_graph_first_job") == min(jobs) and len(jobs) == 6, "Incomplete six-job window")
    return jobs, evidence, summary


def frame(capture, key):
    jobs, evidence, summary = capture
    require(key in jobs, f"Requested job not captured. Available jobs {list(jobs)}")
    job = jobs[key]
    join_job(job, evidence)
    require(job["outputs"][0]["after"] == len(job["nodes"]), "Additional encoders after EOP")
    require(all(n["segment"] in job["commits"] for n in job["nodes"]), "Missing commit boundaries")
    previous = [flip for (ingress, _, _), flips in evidence[3].items()
                if ingress == job["ingress"]-1 for flip in flips]
    require(previous == [job["flip"]-1], "Previous flip did not complete the preceding job")
    require(summary["run_ok"] and summary["anchor"] and job["flip"] > summary["anchor"],
            "Need a successful battle run after the input anchor")
    job.update(anchor=summary["anchor"], device=summary["pass_split_policy"]["device"],
               within_tolerance=summary["reference_inputs_within_tolerance"])
    dependencies(job)
    annotate(job)
    return job


def analyze(directory, key):
    return frame(load_capture(directory), key)


def compare(capture):
    """Keep each frame separate, use the full window only for the stage ranking."""
    rows = []
    for key in capture[0]:
        job = frame(capture, key)
        groups = {g["stage"]: g["us"] for g in job["groups"] if not g["missing"]}
        rows.append(dict(job=key, flip=job["flip"], draws=job["draws"], span_ms=job["span_ms"],
                         prefix_draws=sum(b-a+1 for n in job["nodes"] for a,b in n.get("overlay_prefix", [])),
                         quad_draws=sum(n.get("quads", 0) for n in job["nodes"]),
                         deferred_cuts=sum("quad_hold" in n for n in job["nodes"]),
                         mesh_draws=sum(n.get("mesh_draws", 0) for n in job["nodes"]),
                         mesh_fields=sum(n.get("mesh_fields", 0) for n in job["nodes"]),
                         projections=len(job["shadow_chains"]),
                         shadow_cuts=sum(len(c["depth"])-1 for c in job["shadow_chains"]),
                         shadow_holds=sum("shadow_hold" in n for n in job["nodes"]),
                         encoder_us=job["encoder_us"], stages=groups))
    common = set.intersection(*(set(r["stages"]) for r in rows))
    medians = {name: round(statistics.median(r["stages"][name] for r in rows), 2) for name in sorted(common)}
    return dict(frames=rows, median_us=medians)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--job", type=int, help="job to display (default: first captured job)")
    parser.add_argument("--output", type=Path, required=True, help="new private report directory")
    parser.add_argument("--compare", action="store_true", help="also verify all six frames and report stage medians")
    args = parser.parse_args()
    capture = load_capture(args.run)
    if args.job is None:
        args.job = capture[2]["frame_graph_first_job"]
    require(args.job in capture[0], f"Requested job not captured. Available jobs {list(capture[0])}")
    if args.compare:
        comparison = compare(capture)
        job = capture[0][args.job]
        job["comparison"] = comparison
    else:
        job = frame(capture, args.job)
    template = Path(__file__).with_suffix(".html").read_text()
    data = json.dumps(job, ensure_ascii=False, separators=(",", ":"))
    args.output.mkdir(mode=0o700)
    (args.output / "frame.json").write_text(data + "\n")
    (args.output / "index.html").write_text(template.replace("__GRAPH_DATA__", data.replace("<", r"\u003c")))
    print(f'F{job["job"]} → flip {job["flip"]}, {len(job["nodes"])} encoders, {job["draws"]} draws')
    if args.compare:
        print("6-job medians (µs)", comparison["median_us"])
    for row in job["groups"]:
        print(f'{row["stage"]}  {row["us"]:.1f} µs  {row["missing"]} untimed  {row["ids"]}')


if __name__ == "__main__":
    main()
