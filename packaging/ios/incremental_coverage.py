# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in private, authenticated coverage reuse; never waives release gates."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import plistlib
import re
import secrets
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile

from build import BUNDLE, info
from metal_guard import audit as graphics_audit
from paired_profiles import NAMES, verify_symbol_names, version_for_manifest
import shader_package as package
import pso_seed
from sign_coverage import _only_appended_signature, file_digest

PREFIX = package.PREFIX
EXEC = PREFIX + "GOW3"
PROVISION = PREFIX + "embedded.mobileprovision"
CODE_RESOURCES = PREFIX + "_CodeSignature/CodeResources"
PAIR = PREFIX + "Game/Pair.plist"
APP_SEED = PREFIX + "Game/pso_manifest.tsv"
SEED_POLICY = "verified-bundled-pso-projection-v2"
# Static exports plus the authenticated digest -> stage map for prebaked libraries.
PROOF_LIMIT = 8 << 20
PAIR_LIMIT = 4 << 20
SIG = {PROVISION, CODE_RESOURCES}
RESULT = "g3-authenticated-incremental-coverage-v1"
PROFILE_LIMIT = 1 << 20
# All transitive checker Python files are bounded below; pin the native checker
# rather than relying on an untrusted coverage JSON or a revision label.
HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent / "macos" / "native"


class NeedFullAudit(ValueError):
    pass


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _new(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def _private(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        s = os.fstat(handle.fileno())
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077
                or s.st_nlink != 1 or s.st_size > maximum):
            raise NeedFullAudit("Unsafe audit key or proof storage")
        payload = handle.read(maximum + 1)
    if len(payload) > maximum:
        raise NeedFullAudit("Oversized audit key or proof")
    return payload


class ProofStore:
    """Per-account local trust domain; do not copy a proof OR its authority.

    Like the signer checkout and keychain, the user's own executing account is
    trusted. Private local paths protect against untrusted package/receipt
    input, not malicious code already executing as this account.
    """
    record_limit = PROOF_LIMIT

    def __init__(self, directory, *, create=False):
        self.directory, self.create = Path(directory).absolute(), create
        if self.directory.resolve().is_relative_to(HERE.parents[1]):
            raise NeedFullAudit("Keep the audit authority and proofs outside the source checkout")

    def __enter__(self):
        if self.create:
            self.directory.mkdir(mode=0o700, parents=False, exist_ok=True)
        try:
            s = self.directory.lstat()
        except FileNotFoundError as error:
            raise NeedFullAudit("Missing private coverage store; perform an explicit full audit first") from error
        if (not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o077):
            raise NeedFullAudit("Use an account-private existing coverage store (0700)")
        self.fd = os.open(self.directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            hardware = subprocess.check_output(
                ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], text=True)
            ids = re.findall(r'"IOPlatformUUID" = "([0-9A-Fa-f-]{36})"', hardware)
            if len(ids) != 1:
                raise NeedFullAudit("Cannot bind local coverage authority to this Mac")
            local = os.fstat(self.fd)
            self.domain = digest(canonical([ids[0], os.getuid(), local.st_dev, local.st_ino,
                                            str(self.directory.resolve())])).encode()
            key_path = self.directory / "local-audit.key"
            if self.create and not key_path.exists():
                _new(key_path, secrets.token_bytes(32))
            self.key = _private(key_path, 32)
            if len(self.key) != 32:
                raise NeedFullAudit("Invalid local audit key")
        except (FileNotFoundError, BlockingIOError) as error:
            os.close(self.fd)
            raise NeedFullAudit("No available local audit authority; run a full seed audit") from error
        except BaseException:
            os.close(self.fd)
            raise
        return self

    def __exit__(self, *_exc):
        os.close(self.fd)

    def _mac(self, body):
        return hmac.new(self.key, b"GOW3 incremental coverage\0" + self.domain + canonical(body),
                        hashlib.sha256).hexdigest()

    def path(self, bindings):
        return self.directory / (digest(canonical(bindings)) + ".json")

    def get(self, bindings):
        try:
            record = json.loads(_private(self.path(bindings), self.record_limit))
            body = record["body"]
            if (body["schema"] != RESULT or body["bindings"] != bindings or
                    not hmac.compare_digest(self._mac(body), record["mac"])):
                raise NeedFullAudit("Coverage proof is not locally authenticated and exact")
            return body["audit"]
        except (FileNotFoundError, ValueError, KeyError, TypeError) as err:
            if isinstance(err, NeedFullAudit):
                raise
            raise NeedFullAudit("No authenticated matching coverage proof; run a full seed audit") from err

    def runtime_for(self, binary_hash):
        key = {"building_binary": binary_hash}
        try:
            self.path(key).lstat()
        except FileNotFoundError:
            return {"exact_binary": binary_hash}
        return self.get(key)["runtime"]


    def _put_verified(self, bindings, audit):
        body = dict(schema=RESULT, bindings=bindings, audit=audit)
        record = canonical(dict(body=body, mac=self._mac(body)))
        if len(record) > self.record_limit:
            raise NeedFullAudit("The authenticated proof exceeds its bounded size")
        tmp = self.directory / (".stage-" + secrets.token_hex(12))
        _new(tmp, record)
        try:
            tmp.replace(self.path(bindings))
        finally:
            tmp.unlink(missing_ok=True)


def attest_link(store_path, binary, objects, frameworks):
    """Called by play.link, after the normal linked graphics verification.

    Only the separately compiled TouchPad UI is outside the render cohort.
    App.m, shaders, compiler libraries, native runtime and the single AOT stay pinned.
    """
    rows = [[p.name, file_digest(p)] for p in map(Path, objects) if p.name != "TouchPad.m.o"]
    context = {"cohort": digest(canonical({"objects": rows, "frameworks": frameworks,
                                               "abi": "ordinary-single-iphoneos26-v2"}))}
    executable = file_digest(binary)
    with ProofStore(store_path) as store:
        store._put_verified({"building_binary": executable}, {"runtime": context})


class SealedInput:
    """Verify full bytes from one held regular inode, require unchanged path/inode."""
    def __init__(self, path):
        self.path = Path(path).absolute()

    @staticmethod
    def _marker(s):
        if not stat.S_ISREG(s.st_mode):
            raise NeedFullAudit("Nonregular release audit input")
        return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns

    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            self.initial = self._marker(os.fstat(self.fd))
        except BaseException:
            os.close(self.fd)
            raise
        return self

    def __exit__(self, *_exc):
        os.close(self.fd)

    def check(self):
        if (self._marker(os.fstat(self.fd)) != self.initial or
                self._marker(self.path.stat(follow_symlinks=False)) != self.initial):
            raise NeedFullAudit("Release audit input changed: " + self.path.name)

    def stream(self):
        return os.fdopen(os.dup(self.fd), "rb")

    def sha(self):
        with self.stream() as file:
            file.seek(0)
            result = hashlib.file_digest(file, "sha256").hexdigest()
        self.check()
        return result


def tool_identity(touchnx, deps):
    # Full content identities, plus the active external checker binaries. A
    # version bump is package metadata only, not a change to the verifier.
    if deps is None:
        raise NeedFullAudit("Incremental proof requires the full audit dependencies")
    files = [("ios/" + p.name, p) for p in sorted(HERE.glob("*.py"))]
    files += [("native/" + p.name, p) for p in sorted(NATIVE.glob("*.py"))]
    files += [("checker", HERE / "VerifyPrebake.cpp"),
              ("checker-index", HERE / "PrebakeIndex.h"),
              ("checker-live-abi", HERE / "LiveShader.h"),
              ("aux-layout", HERE.parents[1] / "gpu/shadps4/shader_recompiler/aux_layout.h"),
              ("aux-writers", HERE / "GuestAux.h"),
              ("native-launch", HERE.parents[1] / "scripts/native_launch.py"),
              ("requirements-source-reader", HERE.parents[1] / "scripts/prepare.py"),
              ("touch-reader", touchnx / "tools/resource_files.py"),
              ("touch-index", touchnx / "tools/dmromfs.py")]
    hroot = deps / "ps4-native-mac/3rdparty/gcn-recompiler/include"
    files += [("gcn-inc/" + p.relative_to(hroot).as_posix(), p) for p in sorted(hroot.rglob("*.h*")) if p.is_file()]
    files += [("gcn-lib", deps / "shaders-macosx/gcn/libgcn_recompiler.a")]
    if not any(k.startswith("gcn-inc/") for k, _ in files):
        raise NeedFullAudit("Missing host audit compiler headers")
    cross = deps / "spirv-cross"
    if not (cross / "spirv_cross.hpp").is_file():
        raise NeedFullAudit("Missing host SPIRV-Cross headers")
    files += [("cross-inc/" + p.name, p) for p in sorted(cross.glob("*.h*")) if p.is_file()]
    files += [("cross-core", deps / "shaders-macosx/cross/libspirv-cross-core.a")]
    xcode = subprocess.check_output(["xcodebuild", "-version"], text=True)
    metal = Path(subprocess.check_output(
        ["xcrun", "--sdk", "iphoneos", "--find", "metal-opt"], text=True).strip())
    clang = shutil.which("clang++")
    if not clang:
        raise NeedFullAudit("Missing clang++ used by the full audit")
    files.extend((("apple-metal-opt", metal), ("host-clang", Path(clang))))
    if clang == "/usr/bin/clang++":
        files.append(("active-xcode-clang", Path(subprocess.check_output(
            ["xcrun", "--find", "clang++"], text=True).strip())))
    result = {}
    for name, path in files:
        raw = path.read_bytes()
        if name == "ios/build.py":
            raw, matched = re.subn(rb'(CFBundleVersion=\("17" if os.getenv\("G3_IOS_FIRST_BATTLE_BUILD"\)=="1" else )"[0-9]+"', rb'\1"OFFICIAL_BUILD_NUMBER"', raw)
            if matched != 1:
                raise NeedFullAudit("Unknown Play build-number policy")
        result[name] = digest(raw)
    return digest(canonical(dict(files=result, xcode=xcode, python=sys.version,
                                 developer_dir=os.getenv("DEVELOPER_DIR", ""))))


def _safe_member(item):
    name = item.filename
    mode = item.external_attr >> 16
    if (item.orig_filename != name or not name.startswith(PREFIX) or "\\" in name or
            PurePosixPath(name).as_posix() != name or ".." in PurePosixPath(name).parts or
            not all(c.isascii() and c.isprintable() for c in name) or
            stat.S_IFMT(mode) not in (0, stat.S_IFREG) or mode & 0o7000 or
            item.flag_bits & 1 or item.file_size > (512 << 20)):
        raise NeedFullAudit("Unexpected or unsafe IPA member: " + name)
    return name


def extract_ipa(source, stage, expected, *, signed=False, historical=False):
    """One decompression of every ZIP member (CRC checked) into a new stage."""
    hashes = {}
    with zipfile.ZipFile(source) as z:
        entries = z.infolist()
        names = {_safe_member(item) for item in entries}
        if len(entries) != len(names) or len(names) != len({name.lower() for name in names}):
            raise NeedFullAudit("Duplicate IPA member")
        required = {PREFIX + "Info.plist", EXEC, PAIR}
        if (not required <= names or names & SIG != (SIG if signed else set()) or
                any(name not in SIG and (name.startswith(PREFIX+"_CodeSignature/") or
                                        name.endswith(".mobileprovision")) for name in names) or
                sum(item.file_size for item in entries) > (512 << 20)):
            raise NeedFullAudit("Unexpected IPA contents")
        for item in entries:
            if item.filename==PAIR and not 0<item.file_size<=PAIR_LIMIT:
                raise NeedFullAudit("Pair exceeds its bounded input")
            if item.filename==APP_SEED and not 0<item.file_size<=pso_seed.LIMIT:
                raise NeedFullAudit("Bundled PSO seed exceeds the bounded input")
            leaf = stage / item.filename
            leaf.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with z.open(item) as original, leaf.open("xb") as target:
                while data := original.read(1 << 20):
                    h.update(data)
                    target.write(data)
            leaf.chmod(0o755 if item.filename == EXEC else 0o644)
            hashes[item.filename] = h.hexdigest()
    app = stage / PREFIX
    current = plistlib.loads((app / "Info.plist").read_bytes())
    if historical:
        expected = dict(expected, CFBundleVersion=current.get("CFBundleVersion"))
    if current != expected or not re.fullmatch(r"[0-9]{1,8}", current["CFBundleVersion"]):
        raise NeedFullAudit("Wrong Play build metadata")
    raw_pair=(stage / PAIR).read_bytes()
    pair=plistlib.loads(raw_pair)
    try:
        manifest = version_for_manifest(pair.get("internal_profiles")).manifest
    except ValueError as exc:
        raise NeedFullAudit("Missing exact Play profile seal") from exc
    if pair.get("play") is not True:
        raise NeedFullAudit("Missing exact Play profile seal")
    bundled="bundled_pso" in pair
    if any(n.rsplit("/",1)[-1].lower()=="pso_manifest.tsv" and n!=APP_SEED for n in names):
        raise NeedFullAudit("Unexpected bundled PSO seed path")
    if bundled:
        # All other Pair bytes must be canonical. The only projected change is
        # this explicit, independently checked resource descriptor.
        if raw_pair!=plistlib.dumps(pair,fmt=plistlib.FMT_BINARY) or APP_SEED not in hashes:
            raise NeedFullAudit("Expected the canonical Pair and its bundled PSO resource")
        try:
            # Check Pair, bytes and full SHA on both extractions. require()
            # or seed() validates every descriptor against the authenticated
            # stage catalogue once. finish() also requires identical bytes.
            pso_seed.authenticate((stage/APP_SEED).read_bytes(),pair)
        except (ValueError,UnicodeError,TypeError) as e:
            raise NeedFullAudit("Invalid bundled PSO seed: "+str(e)) from e
    elif APP_SEED in hashes or "legacy_graphics" in pair:
        raise NeedFullAudit("Missing signed bundled PSO pins")
    if any(n.startswith(PREFIX+"Game540/") for n in names):
        raise NeedFullAudit("Changed sealed loader assets")
    for row in manifest["profiles"].values():
        anchor = PREFIX + row["directory"] + "/"
        wanted = {anchor + n for n in NAMES}
        if row["directory"] == "Game":
            wanted.add(PAIR)
            if bundled: wanted.add(APP_SEED)
        if ({n for n in names if n.startswith(anchor)} != wanted or
                any(hashes[anchor + n] != row[n] for n in NAMES)):
            raise NeedFullAudit("Changed sealed loader assets")
    package.reject_loose_shaders(names)
    return app, hashes, current, pair


def _linked(app, contents, pair_hash):
    binary = app / "GOW3"
    def run(*cmd):
        return subprocess.check_output(cmd, text=True)
    with ThreadPoolExecutor(max_workers=2) as jobs:
        nm = jobs.submit(run, "xcrun", "nm", binary)
        ot = jobs.submit(run, "xcrun", "otool", "-l", binary)
        nm, headers = nm.result(), ot.result()
    if "architecture arm64" in headers or len(contents) < 32:
        raise NeedFullAudit("Expected a thin iPhoneOS executable")
    magic, cpu, sub, kind = struct.unpack_from("<4I", contents)
    builds = re.findall(r"(?m)^\s*cmd LC_BUILD_VERSION\s*\n\s*cmdsize \d+\s*\n\s*platform (\S+)\s*\n\s*minos (\S+)", headers)
    if (magic, cpu, sub, kind) != (0xfeedfacf, 0x0100000c, 0, 2) or builds != [("2", "26.0")]:
        raise NeedFullAudit("Unexpected iPhoneOS executable target")
    lines = nm.splitlines()
    if any(forbidden in name for name in lines if re.match(r"^\s*[Uu]\s", name)
           for forbidden in ("_dlopen", "_dlsym", "_pthread_jit_write_protect_np")):
        raise NeedFullAudit("Unexpected dynamic lookup in iPhoneOS executable")
    linked = {parts[2] for row in lines if len(parts := row.split(maxsplit=2)) == 3
              and re.fullmatch(r"[0-9a-fA-F]+", parts[0])}
    verify_symbol_names(linked, True)
    package.reject_embedded_headers(headers)
    graphics_audit(nm, headers, contents)
    return package.link_identity(linked, binary, headers, pair_hash,
                                 b"G3_IOS_FIRST_BATTLE_DIAGNOSTIC_V1" in contents)


def _eligible(hashes, info_plist, pair, image, required, tool, linked, runtime):
    metadata = {k: v for k, v in info_plist.items() if k != "CFBundleVersion"}
    if linked["diagnostic"] or pair.get("graphics_integrity", {}).get("version") != 1:
        raise NeedFullAudit("Uncovered diagnostic executable or member-pin schema")
    if pair.get("shader_image_sha256") != bytes.fromhex(image):
        raise NeedFullAudit("Full image differs from signed Pair pins")
    fixed = {k: v for k, v in hashes.items() if k not in SIG | {EXEC, PREFIX + "Info.plist"}}
    bindings=dict(image=image,requirements=required,tool=tool,linked=linked,assets=fixed,
                  metadata=digest(plistlib.dumps(metadata,sort_keys=True)),runtime=runtime)
    if "bundled_pso" in pair:
        sealed={k:v for k,v in pair.items() if k!="bundled_pso"}
        projected=digest(plistlib.dumps(sealed,fmt=plistlib.FMT_BINARY))
        # Project only this validated optional data leaf in the cache lookup.
        # The actual full Pair/TSV hashes remain in self.hashes for finish().
        fixed.pop(APP_SEED)
        fixed[PAIR]=projected
        bindings["linked"]=dict(linked,pair=projected)
        bindings["pso_policy"]=SEED_POLICY
    return bindings


def verify_pso_seed_in_audit(seed,pair,product):
    banks=product.get("pso_exports")
    # Stage names come only from the locally authenticated, fully audited
    # device-library banks. Never use TSV function names as an authority.
    if (not isinstance(banks,list) or len(banks)!=3 or
        any(not isinstance(m,dict) or len(m)>(65536 if i==2 else 8192) or not all(
            (pso_seed.HEX if i==2 else pso_seed.FUNCTION).fullmatch(n) and stage in ("vertex","fragment","compute")
            for n,stage in m.items()) for i,m in enumerate(banks))):
        raise NeedFullAudit("No complete shader-bank stage proof for bundled PSO")
    try:
        return pso_seed.bundled_bytes(seed,pair,banks)
    except (ValueError,UnicodeError,TypeError) as e:
        raise NeedFullAudit("Unverified bundled PSO shader descriptor: "+str(e)) from e



def check_signature(app, expected_profile, rights):
    subprocess.run(["codesign", "--verify", "--strict", "--deep", app], check=True)
    claims = subprocess.check_output(["codesign", "-d", "--xml", "--entitlements", "-", app],
                                     stderr=subprocess.DEVNULL)
    if (plistlib.loads(claims) != rights or (app / "embedded.mobileprovision").read_bytes() != expected_profile):
        raise NeedFullAudit("Real signature metadata differs from selected profile or entitlements")


class Incremental:
    """The timed proof begins before input opening and ends after staged Apple verification."""
    def __init__(self, store, image, required, touchnx, deps):
        self.store, self.paths = store, (image, required)
        self.touchnx, self.deps = touchnx, deps

    def __enter__(self):
        self.stack = ExitStack()
        try:
            self.image, self.required = [self.stack.enter_context(SealedInput(f)) for f in self.paths]
        except BaseException:
            self.stack.close()
            raise
        return self

    def __exit__(self, *_exc):
        self.stack.close()

    def inputs(self):
        return self.image.sha(), self.required.sha(), tool_identity(self.touchnx, self.deps)

    def prepare(self, ipa, stage, expected, *, linked_exe=None, historical=False):
        with (SealedInput(ipa) as source, source.stream() as stream,
              ThreadPoolExecutor(max_workers=2) as executor):
            inputs = executor.submit(self.inputs)
            app, hashes, metadata, pair = extract_ipa(stream, stage, expected, historical=historical)
            source.check()
            self.raw = (app / "GOW3").read_bytes()
            if linked_exe is not None and hashes[EXEC] != file_digest(linked_exe):
                raise NeedFullAudit("IPA executable does not match the most recent local iPhoneOS link")
            linked = _linked(app,self.raw,hashes[PAIR])
            image, required, tool = inputs.result()
        runtime = self.store.runtime_for(hashes[EXEC])
        bindings = _eligible(hashes, metadata, pair, image, required, tool, linked, runtime)
        self.hashes,self.metadata,self.bindings=hashes,metadata,bindings
        self.linked,self.pair=linked,pair
        self.psos=(app/"Game/pso_manifest.tsv").read_bytes() if APP_SEED in hashes else None
        self.image.check()
        self.required.check()
        return bindings

    def require(self):
        proof=self.store.get(self.bindings)
        if self.psos is not None:
            verify_pso_seed_in_audit(self.psos,self.pair,proof)
        return proof

    def finish(self, signed, stage, profile, rights):
        with SealedInput(signed) as source, source.stream() as stream:
            app, hashes, _, _ = extract_ipa(stream, stage, self.metadata, signed=True)
            if {k:v for k,v in hashes.items() if k not in SIG | {EXEC}} != {
                    k:v for k,v in self.hashes.items() if k != EXEC}:
                raise NeedFullAudit("IPA resources changed during signing")
            if not _only_appended_signature(self.raw, (app / "GOW3").read_bytes()):
                raise NeedFullAudit("Unsupported changed executable; use fresh full coverage")
            check_signature(app, profile, rights)
            source.check()
        self.image.check()
        self.required.check()

    def seed(self, product):
        # Called only after an actual complete audit and final signature checks.
        # Nothing in a previously serialized coverage JSON can authorize this.
        if (product["image"] != self.bindings["image"] or
                any(product.get(k)!=v for k,v in self.linked.items())):
            raise NeedFullAudit("Full audit product does not match the candidate bindings")
        if self.psos is not None:
            receipt=verify_pso_seed_in_audit(self.psos,self.pair,product)
            if receipt!=product.get("bundled_pso"):
                raise NeedFullAudit("Full audit did not authenticate this exact bundled PSO resource")
        self.image.check()
        self.required.check()
        self.store._put_verified(self.bindings, product)
