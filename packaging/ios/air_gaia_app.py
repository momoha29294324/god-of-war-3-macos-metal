"""Build an isolated macOS bundle around the byte-identical test host; do not launch."""
import argparse
import json
from pathlib import Path
import plistlib
import shutil
import subprocess

from air_wide_probe_link import sha
from air_gaia_checkpoint import game_root

ID="org.gow3pc.air.gaia-isolated-test"
TITLE="God of War III — Isolated Gaia Test"
HOST="774f3faefdd984d61a7d2b0903eea4932062e19fcc4b038c1034048ea28d1050"

DIM_HOST="bf04143234945c876af391c20cb99cdfb847f60e4ed3c4650578e6211f77180b"
TIMING_HOST="df85fcd3edb468824f9cfcb77b524471c0c2b901897c13f28fbaa31bd619d60f"
SEALED_HOSTS=frozenset((HOST,DIM_HOST,TIMING_HOST))

def verify(bundle, executable_digest):
    info=bundle/"Contents/Info.plist"
    p=plistlib.loads(info.read_bytes())
    exe=bundle/"Contents/MacOS/capture43"
    if p.get("CFBundleIdentifier")!=ID or p.get("CFBundleExecutable")!="capture43" or sha(exe)!=executable_digest:
        raise ValueError("not the exact isolated app")
    return exe

def stage(link,bundle):
    binary=link/"capture43"
    seal=json.loads((link/"link.json").read_text())
    source_sha=seal["host"]
    if source_sha not in SEALED_HOSTS or not seal["checkpoint_reader"] or not seal["no_audio_device"] or seal["game_run"] or sha(binary)!=source_sha:
        raise ValueError("not the sealed input")
    if bundle.suffix!=".app" or bundle.exists() or bundle.is_symlink() or not bundle.parent.resolve(strict=True).is_relative_to(game_root()):
        raise ValueError("require a fresh external bundle")
    receipt_path=bundle.parent/"gaia-app-signing-receipt.json"
    if receipt_path.exists() or receipt_path.is_symlink():
        raise ValueError("refuse to replace existing signing receipt")
    bundle.mkdir(mode=0o700)
    m=bundle/"Contents/MacOS"
    m.mkdir(parents=True)
    plist=dict(CFBundleIdentifier=ID,CFBundleName=TITLE,CFBundleDisplayName=TITLE,
        CFBundleExecutable="capture43",CFBundleInfoDictionaryVersion="6.0",CFBundlePackageType="APPL",
        CFBundleVersion="1",CFBundleShortVersionString="1.0",LSMinimumSystemVersion="26.0",
        NSHighResolutionCapable=True)
    (bundle/"Contents/Info.plist").write_bytes(plistlib.dumps(plist))
    shutil.copy2(binary,m/"capture43")
    exe=verify(bundle,source_sha)
    subprocess.run(["/usr/bin/plutil","-lint",bundle/"Contents/Info.plist"],check=True)
    subprocess.run(["/usr/bin/codesign","--force","--sign","-","--identifier",ID,bundle],check=True)
    subprocess.run(["/usr/bin/codesign","--verify","--strict",bundle],check=True)
    signed_sha=sha(exe)
    verify(bundle,signed_sha)
    if sha(binary)!=source_sha:raise ValueError("source executable changed")
    r=dict(bundle_id=ID,source_sha256=source_sha,exe_sha256=signed_sha,exe=str(exe),
           plist_sha256=sha(bundle/"Contents/Info.plist"),live_target_verified=False,game_run=False)
    receipt_path.write_text(json.dumps(r,indent=2)+"\n")
    return r

if __name__=="__main__":
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument("--link",required=True,type=Path);a.add_argument("--app",required=True,type=Path)
    v=a.parse_args(); print(json.dumps(stage(v.link,v.app)))
