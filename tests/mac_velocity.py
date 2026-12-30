#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Diagnostic Mac replay only. See docs/metal4-velocity-handoff.md."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import plistlib
import sys
from unittest.mock import patch

import mac_battle as battle

IOS = Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
UNIT = "recomp_0000b.c"
# The normal empty-list exit follows allocation and still runs cleanup.
# Only the disabled motion-blur path is a candidate. Never patch Metal draws.
VELOCITY = ("175100", "5282d3878109ce56b414767b26bcd4a59fd391c15e7d253075d2c0c92b89ba31",
            "G3MotionBlur", "175557")
# Preserve the original input pass. At high rates its last frame can still
# show the opening dialogue. Repeat the same inputs 24 reporting blocks later.
LATE_OFFSET = 24 * 60


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def build(args):
    import aot
    import play
    import play_effects

    if os.getenv("G3_IOS_FIRST_BATTLE_BUILD") == "1":
        raise ValueError("Use adaptive Play, not the fixed first-battle build")
    if aot.optimization("macosx", play=True)[0] != "3":
        raise ValueError("Expected the Play -O3 compiler setting")
    if aot.aot_options(True) != aot.aot_options(True, {}):
        raise ValueError("Disable other AOT experiments for the velocity comparison")
    if (args.train_aot or "G3_AOT_PROFILE" in os.environ) and not args.control_only:
        raise ValueError("Use --control-only to retain every draw with AOT profiles")
    work = args.work
    work.mkdir()
    aot.configure(work)
    records = {"shaders": sha(args.shaders)}
    gates = play_effects.GATES[UNIT]
    arms = [("A", ())]
    if not args.control_only:
        arms.append(("B", (VELOCITY,)))
    for arm, extra in arms:
        with patch.dict(play_effects.GATES, {UNIT: gates + extra}):
            binary = play.link("macosx", args.resources, args.profile, work,
                               args.touchnx, args.jobs, args.deps, args.shaders,
                               train_aot=args.train_aot)
        source = binary.parent / "aot-O3" / "effects" / UNIT
        count = source.read_text().count("if (!g3ActiveQuality.enabled[G3MotionBlur]) goto L_175557;")
        if count != int(arm == "B"):
            raise RuntimeError(f"Unexpected velocity gate in {arm}")
        dest = work / arm
        dest.mkdir()
        for path in (binary, binary.with_suffix(".map"), binary.parent / "shader-image.json"):
            path.rename(dest / path.name)
        records[arm] = {"binary": sha(dest / binary.name), "unit": sha(source)}
        if args.train_aot or "G3_AOT_PROFILE" in os.environ:
            policy = json.loads((source.parents[1] / "aot-policy.json").read_bytes())
            key = "training" if args.train_aot else "profile_sha256"
            records[arm][key] = policy[key]
    if "B" in records and records["A"]["binary"] == records["B"]["binary"]:
        raise RuntimeError("Expected distinct A/B executables")
    (work / "velocity.json").write_text(json.dumps(records, indent=2) + "\n")
    return 0


def capture_stamp(path):
    if not path.exists():
        return None
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size


def save_capture(path, before, bundle, directory):
    import pso_seed

    if not path.is_file() or path.is_symlink() or capture_stamp(path) == before:
        raise RuntimeError("Replay did not write a fresh pipeline capture")
    sid = plistlib.loads((bundle / "Pair.plist").read_bytes())["shader_id"]
    data = pso_seed.read_bounded(path)
    if not pso_seed.parse(data, pso_seed.CAPTURE_MAGIC, sid):
        raise RuntimeError("Empty pipeline capture")
    with (directory / path.name).open("xb") as stream:
        stream.write(data)


def run(args):
    if args.arm != "A" and (args.height != 720 or args.adaptive_fps):
        raise ValueError("Velocity B requires fixed 720p with no source cap")
    size = f"{args.height * 16 // 9}x{args.height}"
    note = "velocity " + args.arm
    if args.height != 720 or args.adaptive_fps:
        note = f"scene {size} " + (f"adaptive {args.adaptive_fps}" if args.adaptive_fps else "fixed")
    capture = getattr(args, "capture_pso", False)
    if capture:
        note += " PSO capture"
    offset = LATE_OFFSET if args.late_combat else 0
    inputs = battle.BATTLE
    if offset:
        inputs = inputs + [(frame + offset, *cmd) for frame, *cmd in inputs]
        note += f" repeat inputs +{offset}"
    options = ["--batch-query-post"] if args.batch_query_post else []
    if getattr(args, "fixed_control", None):
        if args.height != 720 or args.adaptive_fps:
            raise ValueError("Fixed replay requires a fixed 720p scene with no source cap")
        options += ["--fixed-control", args.fixed_control]
    if getattr(args, "fixed_window", None):
        if not args.fixed_control:
            raise ValueError("--fixed-window requires --fixed-control")
        options += ["--fixed-window", *map(str, args.fixed_window)]
    work = args.work
    records = json.loads((work / "velocity.json").read_text())
    if args.arm not in records:
        raise ValueError(f"Build arm {args.arm} before running it")
    binary = work / args.arm / "play-test"
    if sha(binary) != records[args.arm]["binary"] or sha(args.shaders) != records["shaders"]:
        raise ValueError("Binary or shader image changed")
    training = records[args.arm].get("training")
    if training:
        note += " guest CPU training with counters"
    if "profile_sha256" in records[args.arm]:
        note += " guest CPU profile " + records[args.arm]["profile_sha256"]
    home = work / "home"
    home.mkdir(exist_ok=True)
    if capture:
        path = home / "Library/Caches/GOW3Metal4/mac-metal4-pso-v1/shader-cache/pso_seed_capture.tsv"
        before = capture_stamp(path)
    original = battle.benchmark_environment

    def environment(*a, **kw):
        env = dict(original(*a, **kw), CFFIXED_USER_HOME=str(home), G3_SCENE_SIZE=size,
                   G3_SCENE_DYNAMIC="1" if args.adaptive_fps else "0", G3_TEST_VIEWPORT="1280x720",
                   G3_PSO_ARCHIVE="1", G3_PSO_MANIFEST="1")
        if capture:
            env["G3_PSO_CAPTURE_SEED"] = "1"
        if training:
            # mac_battle starts the child in its own empty run directory.
            env["LLVM_PROFILE_FILE"] = "guest.profraw"
        return env

    # Use the guest submission cue across resolutions and pass layouts.
    with patch.object(battle, "Controller", battle.FixedController), \
            patch.object(battle, "BATTLE", inputs), \
            patch.object(battle, "WINDOW_START", battle.WINDOW_START + offset), \
            patch.object(battle, "WINDOW_END", battle.WINDOW_END + offset), \
            patch.object(battle, "benchmark_environment", environment):
        result = battle.main(["run", "--binary", str(binary), "--rom", str(args.rom),
                            "--shaders", str(args.shaders), "--pair", str(args.bundle / "Pair.plist"),
                            "--bundle", str(args.bundle), "--run-dir", str(args.run_dir),
                            "--credits-movie", "--fps-limit", str(args.adaptive_fps), "--single-sample",
                            "--frame-tolerance", "5", "--timeout", "600", "--capture-end",
                            "--gpu-every", str(args.gpu_every), "--note", note, *options])
    if capture and result == 0:
        save_capture(path, before, args.bundle, args.run_dir)
    if training and result == 0:
        import aot_profile
        aot_profile.finish_training(args.run_dir, training)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True)
    for command, inputs in ((build, ("resources", "profile", "touchnx", "deps")),
                            (run, ("rom", "bundle", "run-dir"))):
        p = modes.add_parser(command.__name__)
        p.set_defaults(command=command)
        for key in ("work", "shaders", *inputs):
            p.add_argument("--" + key, type=lambda x: Path(x).resolve(), required=True)
        if command is build:
            p.add_argument("--jobs", type=int, default=4)
            p.add_argument("--control-only", action="store_true",
                           help="Build only A, retaining all velocity draws")
            p.add_argument("--train-aot", action="store_true",
                           help="With --control-only, collect Clang IR counters during replay")
        else:
            p.add_argument("--arm", choices=("A", "B"), required=True)
            p.add_argument("--gpu-every", type=int, default=0)
            p.add_argument("--capture-pso", action="store_true",
                           help="Save this run's portable pipeline requests in the run directory")
            p.add_argument("--late-combat", action="store_true",
                           help="Repeat inputs 1440 flips later and measure the second 720-output window")
            battle.add_fixed_controls(p)
            p.add_argument("--batch-query-post", action="store_true",
                           help="Publish consecutive visibility results in ordered batches")
            scene = p.add_mutually_exclusive_group()
            scene.add_argument("--height", type=int, choices=(360, 432, 540, 720), default=720,
                               help="A only: fixed 16:9 internal height, unlocked")
            scene.add_argument("--adaptive-fps", type=int, choices=(80, 120), default=0,
                               help="A only: adaptive scene up to 720p at this source cap")
    args = parser.parse_args()
    return args.command(args)


if __name__ == "__main__":
    sys.exit(main())
