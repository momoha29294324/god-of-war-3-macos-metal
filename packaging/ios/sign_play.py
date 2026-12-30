#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sign a verified local --play build with an explicitly supplied registered-device profile."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import time
import zipfile

from build import BUNDLE, add_bundle_suffix, check_target, info, ipa_name

SIGNED = ipa_name(signed=True)
PREFIX = "Payload/GOW3.app/"


def entitlements(profile, identity, device, bundle_id=BUNDLE):
    if ("iOS" not in profile["Platform"] or not profile.get("ProvisionedDevices") or
            profile["ExpirationDate"] <= datetime.now(timezone.utc).replace(tzinfo=None)):
        raise ValueError("Expected a valid registered-device iOS profile")
    if device and device not in profile["ProvisionedDevices"]:
        raise ValueError("Device is absent from the selected profile")
    if identity.upper() not in {hashlib.sha1(der).hexdigest().upper() for der in profile["DeveloperCertificates"]}:
        raise ValueError("Signing identity is absent from the selected profile")
    allowed = profile["Entitlements"]
    identifier = profile["ApplicationIdentifierPrefix"][0] + "." + bundle_id
    pattern = allowed["application-identifier"]
    if pattern != identifier and not (pattern.endswith(".*") and identifier.startswith(pattern[:-1])):
        raise ValueError(f"The profile does not cover bundle ID {bundle_id}")
    claims = {"application-identifier": identifier,
              "com.apple.developer.team-identifier": allowed["com.apple.developer.team-identifier"],
              "get-task-allow": bool(allowed.get("get-task-allow"))}
    # Game mappings and Metal allocations compete for address space. A
    # profile may authorize either memory capability independently.
    for key in ("com.apple.developer.kernel.increased-memory-limit",
                "com.apple.developer.kernel.extended-virtual-addressing"):
        if allowed.get(key) is True:
            claims[key] = True
    return claims


def inspect_play_ipa(archive, *, bundle_suffix=None, signed=False):
    expected = info(play=True, bundle_suffix=bundle_suffix)
    names = archive.namelist()
    if len(names) != len(set(names)) or any(
            not n.startswith(PREFIX) or ".." in Path(n).parts or "\\" in n or n.endswith(
                ("/", ".dylib", ".img")) for n in names):
        raise ValueError("Unexpected IPA contents")
    required = {PREFIX + n for n in ("Info.plist", "GOW3", "Game/Pair.plist")}
    signing = {PREFIX + n for n in ("embedded.mobileprovision", "_CodeSignature/CodeResources")}
    if signed:
        required |= signing
    elif any(n.endswith(".mobileprovision") or n.startswith(PREFIX + "_CodeSignature/") for n in names):
        raise ValueError("Expected an unsigned play IPA")
    if not required.issubset(names):
        raise ValueError("Missing play IPA files")
    actual = plistlib.loads(archive.read(PREFIX + "Info.plist"))
    if actual.get("CFBundleIdentifier") != expected["CFBundleIdentifier"]:
        raise ValueError(f"Expected bundle ID {expected['CFBundleIdentifier']}, "
                         f"got {actual.get('CFBundleIdentifier')!r}")
    if actual != expected or plistlib.loads(archive.read(PREFIX + "Game/Pair.plist")).get("play") is not True:
        raise ValueError("Expected current iOS play package metadata")
    if int(actual["CFBundleVersion"])>=22:
        from paired_profiles import verify_archive
        verify_archive(archive,PREFIX,plistlib.loads(archive.read(PREFIX+"Game/Pair.plist")),required=True)
    return actual


def check_release_ipa(ipa):
    """Local distribution preflight, not a substitute for codesign verification."""
    with zipfile.ZipFile(ipa) as archive:
        actual = inspect_play_ipa(archive, signed=True)
        # Local-only input/measurement code cannot be published, even when the
        # official ID was used to reuse the installed read-only game volumes.
        marker = b"G3_IOS_FIRST_BATTLE_DIAGNOSTIC_V1"
        tail = b""
        with archive.open(PREFIX + actual["CFBundleExecutable"]) as binary:
            while chunk := binary.read(1 << 20):
                window = tail + chunk
                if marker in window:
                    raise ValueError("Local first-battle diagnostic cannot be released")
                tail = window[-(len(marker) - 1):]
        if archive.testzip() is not None:
            raise ValueError("Invalid release IPA archive")
    return actual["CFBundleIdentifier"]


def sign(root, profile, identity, device=None, *, bundle_suffix=None,
         shader_requirements=None, shaders=None, touchnx=None, deps=None,
         coverage_store=None, incremental=False, record_coverage=False, fresh_air=False):
    verification_start = time.perf_counter()
    release = root / "iOS-Play"
    binary = root / "_ios-arm64-build/iphoneos/play-linked"
    source = release / ipa_name(bundle_suffix=bundle_suffix)
    signed_name = ipa_name(bundle_suffix=bundle_suffix, signed=True)
    if incremental and record_coverage:
        raise ValueError("Choose incremental reuse or a full proof seed, not both")
    if (incremental or record_coverage) and coverage_store is None:
        raise ValueError("Use a separate private --coverage-store for authenticated reuse")
    with tempfile.TemporaryDirectory(dir=release) as tmp, ExitStack() as lifetime:
        stage = Path(tmp)
        app = stage / "Payload/GOW3.app"
        if not all((shader_requirements, shaders, touchnx)):
            # Preserve profile validation for ordinary sign callers below.
            if incremental or record_coverage:
                raise ValueError("Coverage requires --shader-requirements, --shaders and --touchnx")
        if incremental:
            actual = info(play=True, bundle_suffix=bundle_suffix)
        else:
            with zipfile.ZipFile(source) as z:
                actual = inspect_play_ipa(z, bundle_suffix=bundle_suffix)
        profile_bytes = profile.read_bytes()
        profile_copy = stage / "profile.mobileprovision"
        profile_copy.write_bytes(profile_bytes)
        profile_copy.chmod(0o600)
        settings = plistlib.loads(subprocess.check_output(["security", "cms", "-D", "-i", profile_copy]))
        rights = entitlements(settings, identity, device, actual["CFBundleIdentifier"])
        if not all((shader_requirements, shaders, touchnx)):
            raise ValueError("Signing requires --shader-requirements, --shaders and --touchnx")
        from sign_coverage import CoverageTransaction, file_digest
        report = release / (source.stem + ".shader-coverage.json")
        if incremental or record_coverage:
            from incremental_coverage import Incremental, ProofStore
            store = lifetime.enter_context(ProofStore(coverage_store, create=record_coverage))
            fast = lifetime.enter_context(Incremental(store, shaders, shader_requirements, touchnx, deps))
        if incremental:
            fast.prepare(source, stage, actual, linked_exe=binary)
            fast.require()
        else:
            # Keep repeated reads on the Mac even if the final IPA lives on
            # an external disk. Only the signed IPA needs same-volume rename.
            snapshots = Path(lifetime.enter_context(tempfile.TemporaryDirectory(
                prefix="g3-coverage-", dir=Path.home() / "Library/Caches")))
            cache = None
            if not (record_coverage or fresh_air):
                from air_cache import AirCache
                cache = lifetime.enter_context(AirCache.local())
            coverage = CoverageTransaction(snapshots, source, shaders, touchnx, shader_requirements, report,
                                           deps=deps, air_cache=cache)
            audit_start = time.perf_counter()
            print(f"Signing preflight and snapshots: {audit_start-verification_start:.2f}s", flush=True)
            with zipfile.ZipFile(coverage.unsigned) as z:
                if inspect_play_ipa(z, bundle_suffix=bundle_suffix) != actual:
                    raise ValueError("Unsigned metadata changed during signing")
                coverage.preverify()
                print(f"Shader coverage: {time.perf_counter()-audit_start:.2f}s", flush=True)
                z.extractall(stage)
        exe = app / "GOW3"
        if not incremental and exe.read_bytes() != binary.read_bytes():
            raise ValueError("Expected the most recent local iOS play executable")
        exe.chmod(0o755)
        if not incremental:
            check_target(exe)
        verification_before = time.perf_counter() - verification_start
        shutil.copyfile(profile_copy, app / "embedded.mobileprovision")
        claims = stage / "Entitlements.plist"
        claims.write_bytes(plistlib.dumps(rights))
        subprocess.run(["codesign", "--force", "--sign", identity, "--timestamp=none", "--entitlements",
                        claims, "--generate-entitlement-der", app], check=True)
        ipa = stage / signed_name
        with zipfile.ZipFile(ipa, "w", zipfile.ZIP_DEFLATED, compresslevel=2) as z:
            for path in sorted(app.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(stage))
        if incremental:
            post_start = time.perf_counter()
            fast.finish(ipa, stage / "check", profile_bytes, rights)
            total = verification_before + (time.perf_counter() - post_start)
            if total > 5.0:
                raise ValueError(f"Incremental revalidation exceeded 5 seconds ({total:.3f}s); no IPA published")
            print(f"Verified incremental shader coverage in {total:.3f}s with an authenticated prior full audit")
        else:
            with zipfile.ZipFile(ipa) as archive:
                inspect_play_ipa(archive, bundle_suffix=bundle_suffix, signed=True)
            signed_sha256 = file_digest(ipa)
            unpack = stage / "check"
            subprocess.run(["ditto", "-x", "-k", ipa, unpack], check=True)
            checked = unpack / "Payload/GOW3.app"
            subprocess.run(["codesign", "--verify", "--strict", "--deep", checked], check=True)
            check_target(checked / "GOW3")
            signed = subprocess.check_output(["codesign", "-d", "--xml", "--entitlements", "-", checked],
                                             stderr=subprocess.DEVNULL)
            if (plistlib.loads(signed) != rights or
                    (checked / "embedded.mobileprovision").read_bytes() != profile_bytes):
                raise ValueError("Device archive failed signature metadata verification")
            mode = coverage.postverify(ipa, signed_sha256=signed_sha256)
            print("Verified post-sign shader coverage:", mode)
            if record_coverage:
                fast.prepare(coverage.unsigned, stage / "proof", actual, linked_exe=binary)
                fast.seed(coverage.product)
                print("Recorded private proof of the completed full coverage and signature audit")
        ipa.replace(release / signed_name)
        elapsed = time.perf_counter() - verification_start
        print(f"Sign, package and verify: {elapsed-verification_before:.2f}s (total {elapsed:.2f}s)")
    print("Verified device package", release / signed_name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--shader-requirements", type=Path, help="Independent CUSA01740 static requirements JSON")
    parser.add_argument("--shaders", type=Path, help="The exact paired iPhone shaders.img")
    parser.add_argument("--touchnx", type=Path, help="Local TouchNX image reader checkout")
    parser.add_argument("--deps", type=Path, help="Play compiler dependencies for GCN and AIR verification")
    parser.add_argument("--coverage-store", type=Path, help="Private local audited coverage proof store")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fresh-air", action="store_true", help="Disassemble every AIR module without the local cache")
    mode.add_argument("--incremental", action="store_true", help="Require a trusted exact prior full audit")
    mode.add_argument("--record-coverage", action="store_true", help="Run a full audit and record a private proof")
    mode.add_argument("--init-coverage-store", type=Path, help="Initialize only a private local proof authority")
    parser.add_argument("--identity", help="Certificate fingerprint from security find-identity")
    parser.add_argument("--device", help="Check this device UDID against the profile")
    parser.add_argument("--check-release", type=Path, metavar="IPA",
                        help="Check that a signed archive has the official, unsuffixed play bundle ID")
    add_bundle_suffix(parser)
    args = parser.parse_args()
    if args.init_coverage_store:
        if any((args.fresh_air, args.check_release, args.root, args.profile, args.identity, args.device, args.bundle_suffix,
                args.shader_requirements, args.shaders, args.touchnx, args.deps, args.coverage_store)):
            parser.error("--init-coverage-store is a stand-alone local action")
        from incremental_coverage import ProofStore
        with ProofStore(args.init_coverage_store, create=True):
            pass
        return
    if args.check_release:
        if any((args.root, args.profile, args.identity, args.device, args.bundle_suffix,
                args.shader_requirements, args.shaders, args.touchnx, args.deps,
                args.coverage_store, args.incremental, args.record_coverage, args.fresh_air)):
            parser.error("--check-release does not accept signing or test build options")
        try:
            print("Verified release metadata:", check_release_ipa(args.check_release))
        except (ValueError, OSError, zipfile.BadZipFile, plistlib.InvalidFileException) as exc:
            parser.exit(1, str(exc) + "\n")
        return
    if not all((args.root, args.profile, args.identity)):
        parser.error("signing requires --root, --profile, and --identity")
    if not all((args.shader_requirements, args.shaders, args.touchnx)):
        parser.error("signing requires --shader-requirements, --shaders and --touchnx")
    sign(args.root.resolve(), args.profile.resolve(), args.identity, args.device, bundle_suffix=args.bundle_suffix,
         shader_requirements=args.shader_requirements, shaders=args.shaders, touchnx=args.touchnx, deps=args.deps,
         coverage_store=args.coverage_store, incremental=args.incremental, record_coverage=args.record_coverage, fresh_air=args.fresh_air)


if __name__ == "__main__":
    main()
