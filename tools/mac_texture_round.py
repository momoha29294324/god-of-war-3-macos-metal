# SPDX-License-Identifier: GPL-2.0-or-later
"""Rebuild from a clean pinned checkout and retain a fresh, serial A/B round.
Build uses existing, locally prepared 1280x720-60 inputs; never fetches assets.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def record(path, value):
    with path.open("x") as f:
        json.dump(value, f, indent=2)
        f.write("\n")


def checkout(repo, commit):
    def git(*opts):
        return sp.check_output(["git", "-C", repo, *opts], text=True).strip()
    if (not re.fullmatch(r"[0-9a-f]{40}", commit) or
            Path(git("rev-parse", "--show-toplevel")).resolve() != repo or
            git("rev-parse", "HEAD") != commit or git("status", "--porcelain", "-uall")):
        raise ValueError("expected exact full commit and clean repository root")


def logrun(args, dest, cwd, **kw):
    with dest.open("x") as f:
        return sp.run(list(map(str, args)), cwd=cwd, stdout=f, stderr=sp.STDOUT, **kw)


def identity(app):
    sp.run(["codesign", "--verify", "--deep", "--strict", app], check=True)
    return digest(app / "Contents/MacOS/play-test")


def build(a):
    b = a.build_root.resolve()
    w = b / "ready/_ios-arm64-build"
    app = a.app.absolute()
    if os.path.lexists(app) or not (app.parent / "GOW3-Metal4.app").is_dir():
        raise ValueError("new thin app must be beside existing GOW3-Metal4.app")
    # Import the checkout's modules, not a previously generated external link.py.
    src = a.repo / "packaging/ios"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(src),
               GOW3_IOS_SHADER_CACHE=os.pathsep.join(str(b / p) for p in
               ["host/User/cache/CUSA01740", "final-session/User/cache/CUSA01740", "gcn-outputs"]))
    code = """import sys,json,aot,play
from pathlib import Path
w,b,i=map(Path,sys.argv[1:])
aot.configure(w)
r=w/'toolchain'
profile=w/'profiles'/json.loads((r/'build-manifest.json').read_text())['preparation_recipe']/'1280x720-60'
print(play.link('macosx', r,profile,w,b/'touchnx',3,b/'repro',i/'shaders.img'))
"""
    logrun([sys.executable, "-B", "-c", code, w, b, a.inputs.resolve()], a.out/"build.log", a.repo, env=env, check=True)
    logrun([sys.executable, "-B", a.repo/"packaging/macos/native/metal4_app.py", "--thin-sibling",
            "--play-test", w/"macosx/play-test", "--output", app], a.out/"sign.log", a.repo, check=True)
    checkout(a.repo, a.commit)
    record(a.out/"build.json", {"commit": a.commit, "app": str(app), "binary_sha256": identity(app),
                                "profile": "1280x720-60", "build_root": str(b)})


def sequence():
    yield "fixed", "before"
    for i, pattern in enumerate(("ABBA", "BAAB")):
        for j, letter in enumerate(pattern, 1):
            yield ("legacy" if letter == "A" else "exact-color"), f"{pattern}-{j}-{letter}"
        yield "fixed", ("middle" if i == 0 else "after")


def quiet():
    p = sp.run(["pgrep","-x","play-test"], stdout=sp.DEVNULL)
    if p.returncode != 1:
        raise ValueError("another play-test is active or process check failed")


def host_snapshot(path):
    # Small serial snapshots; record failures when unavailable rather than
    # changing power or display settings. These are controls, not causal proof.
    with path.open("x") as f:
        for command in (["date", "-u"], ["sw_vers", "-productVersion"], ["pmset","-g","therm"]):
            f.write("$ " + " ".join(command) + "\n")
            f.flush()
            try:
                sp.run(command,stdout=f,stderr=sp.STDOUT,timeout=10)
            except (OSError,sp.TimeoutExpired) as e:
                f.write(str(e)+"\n")

def run(a):
    receipt = json.loads(a.build_receipt.read_text())
    app = Path(receipt["app"])
    sha = receipt["binary_sha256"]
    if receipt["commit"] != a.commit or receipt["profile"] != "1280x720-60" or identity(app) != sha:
        raise ValueError("build receipt, profile or app identity mismatch")
    r = a.resources.resolve()
    if r != (app.parent/"GOW3-Metal4.app/Contents/Resources").resolve():
        raise ValueError("thin app requires its own known sibling resources")
    py = [sys.executable, "-B"]
    fixture = a.out/"fixture"
    fcmd = py + [a.repo/"tests/test_mac_texture_usage_workload.py"]
    quiet()
    logrun(fcmd+["build", "--out", fixture], a.out/"fixture-build.log", a.repo, check=True)
    logrun(fcmd+["check", "--out", fixture, "--require-production-policy"], a.out/"fixture-check.log", a.repo, check=True)
    status = []
    record(a.out/"sequence.json", {"commit":a.commit,"binary_sha256":sha,"steps":list(sequence()),
           "physical_display_accepted":False,"resource_root":str(r)})
    for mode, name in sequence():
        quiet()
        checkout(a.repo, a.commit)
        if identity(app) != sha:
            raise ValueError("signed application changed between blocks")
        dst = a.out/name
        host_snapshot(a.out/(name+".before.txt"))
        if mode == "fixed":
            # Copy only the compact synthetic fixture and validated receipt, never game resources.
            shutil.copytree(fixture, dst)
            logrun(fcmd+["bench", "--out", dst, "--require-production-policy"], a.out/(name+".log"), a.repo, check=True)
            host_snapshot(a.out/(name+".after.txt"))
            continue
        res = logrun(py+[a.repo/"tests/mac_battle.py", "run", "--binary", app/"Contents/MacOS/play-test",
            "--rom",r/"rom.img","--shaders",r/"shaders.img","--pair",r/"Game/Pair.plist","--bundle",r/"Game",
            "--run-dir", dst,"--texture-usage",mode,"--credits-movie","--window","--capture-end",
            "--frame-tolerance","4","--timeout","180","--note",name], a.out/(name+".log"), a.repo)
        host_snapshot(a.out/(name+".after.txt"))
        s = json.loads((dst/"summary.json").read_text())
        if res.returncode not in (0,1) or s.get("binary_sha256") != sha or s.get("single_sample") is not False or s.get("diagnostic") is not False:
            raise ValueError("invalid quiet 2x round; see preserved logs")
        status.append({"run":name,"run_ok":s.get("run_ok"),"measurement_complete":s.get("measurement_complete"),
                       "mode":s.get("texture_usage_actual"),"returncode":res.returncode})
        quiet()
    record(a.out/"completed.json", {"observations":status,"claim":"observations only; evaluate strict acceptance separately"})
    if not all(x["run_ok"] is True and x["measurement_complete"] is True for x in status):
        raise ValueError("round completed with an ineligible measurement; retained")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    ops=p.add_subparsers(dest="operation", required=True)
    for op in ("build","run"):
        sub=ops.add_parser(op)
        for key in ("repo","out", *(("app","build-root","inputs") if op=="build" else ("build-receipt","resources"))):
            sub.add_argument("--"+key,type=Path,required=True)
        sub.add_argument("--commit",required=True)
    a=p.parse_args()
    a.repo=a.repo.resolve()
    checkout(a.repo,a.commit)
    if Path(__file__).resolve() != a.repo/"tools/mac_texture_round.py":
        raise ValueError("invoke the driver in the pinned repo")
    a.out=a.out.absolute()
    if a.out.resolve().is_relative_to(a.repo):
        raise ValueError("keep output outside the source checkout")
    a.out.mkdir(parents=False,exist_ok=False)
    (build if a.operation=="build" else run)(a)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sp.CalledProcessError, KeyError) as e:
        sys.exit(str(e))
