# SPDX-License-Identifier: GPL-2.0-or-later
"""Transaction-local duplicate coverage elimination for the real Play signer."""
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import zipfile

from shader_package import PREFIX, archive as linked_package

_BINARY = PREFIX + "GOW3"
_SIGNING = {PREFIX + "embedded.mobileprovision", PREFIX + "_CodeSignature/CodeResources"}
_ARM64_EXEC = (0xfeedfacf, 0x0100000c, 0, 2)
_SEGMENT_64, _CODE_SIGNATURE = 0x19, 0x1d
_PAGE = 0x4000


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _snapshot(source, target):
    # Same-volume APFS can provide an independent copy-on-write snapshot.
    # Never use a hard link: downstream tools reopen these paths.
    if not source.is_file():
        raise ValueError("Coverage input is not a regular file: " + source.name)
    if subprocess.run(["/bin/cp", "-c", source, target],
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        shutil.copyfile(source, target)
    target.chmod(0o400)
    return target


def _round(length, step):
    return (length + step - 1) & -step


def _macho(data):
    """Recognize the thin arm64 ld/codesign layout used by Play, else use full audit."""
    if len(data) < 32:
        return None
    magic, cpu, sub, kind, count, size, _, _ = struct.unpack_from("<8I", data)
    end = 32 + size
    if (magic, cpu, sub, kind) != _ARM64_EXEC or not 0 < count <= 4096 or end > len(data):
        return None
    cursor, link, sig, mapped, sections = 32, None, None, [], []
    for _ in range(count):
        if cursor + 8 > end:
            return None
        cmd, n = struct.unpack_from("<II", data, cursor)
        if n < 8 or n % 8 or cursor + n > end:
            return None
        if cmd == _SEGMENT_64:
            if n < 72:
                return None
            _, vm_size, offset, length, _, _, nsects, _ = struct.unpack_from(
                "<4Q4I", data, cursor + 24)
            if n != 72 + 80*nsects or offset + length > len(data):
                return None
            if data[cursor+8:cursor+24].rstrip(b"\0") == b"__LINKEDIT":
                if link is not None or nsects or not length or offset + length != len(data):
                    return None
                link = (cursor, vm_size, offset, length)
            elif length:
                mapped.append((offset, offset + length))
            for j in range(nsects):
                start, = struct.unpack_from("<I", data, cursor + 72 + 80*j + 48)
                if start:
                    sections.append(start)
        elif cmd == _CODE_SIGNATURE:
            if sig is not None or n != 16:
                return None
            offset, length = struct.unpack_from("<II", data, cursor + 8)
            if not length or offset + length != len(data):
                return None
            sig = (cursor, offset)
        cursor += n
    if (cursor != end or link is None or not sections or min(sections) < end or
            min(sections) > link[2] or any(last > link[2] for _, last in mapped)):
        return None
    return count, end, link, sig, min(sections)


def _only_appended_signature(unsigned, signed):
    """Compare every non-signing byte. This does NOT validate the signature."""
    first, last = _macho(unsigned), _macho(signed)
    if not first or not last or first[3] is not None or last[3] is None:
        return False  # e.g. signing a previously ad-hoc-signed executable
    u_count, u_end, (u_link, u_vm, u_offset, u_size), _, u_section = first
    s_count, s_end, (s_link, s_vm, s_offset, s_size), (sig_command, sig_data), s_section = last
    if (s_count != u_count+1 or s_end != u_end+16 or sig_command != u_end or
            s_link != u_link or s_offset != u_offset or s_section != u_section or
            s_end > u_section or sig_data != _round(len(unsigned), 16) or
            u_vm != _round(u_size, _PAGE) or s_vm != _round(s_size, _PAGE)):
        return False
    if any(unsigned[u_end:s_end]) or any(signed[len(unsigned):sig_data]):
        raise ValueError("Unexpected executable padding changed while signing")
    # The only excluded bytes are ncmds/sizeofcmds, the two __LINKEDIT
    # lengths (validated above), and the newly appended LC_CODE_SIGNATURE.
    a, b = memoryview(unsigned), memoryview(signed)
    for lo, hi in ((0, 16), (24, u_link+32), (u_link+40, u_link+48),
                   (u_link+56, u_end), (s_end, len(unsigned))):
        if a[lo:hi] != b[lo:hi]:
            raise ValueError("Executable payload changed while signing")
    return True


def _same_archive_payload(unsigned, signed):
    """Read every final ZIP member, enforcing its CRC, and compare package bytes."""
    with zipfile.ZipFile(unsigned) as a, zipfile.ZipFile(signed) as b:
        before, after = set(a.namelist()), set(b.namelist())
        if (len(before) != len(a.infolist()) or len(after) != len(b.infolist()) or
                before & _SIGNING or before | _SIGNING != after or _BINARY not in before):
            raise ValueError("IPA members changed while signing")
        for name in sorted(before - {_BINARY}):
            a_entry, b_entry = a.getinfo(name), b.getinfo(name)
            if a_entry.file_size != b_entry.file_size:
                raise ValueError("IPA member changed while signing: " + name)
            with a.open(a_entry) as left, b.open(b_entry) as right:
                while chunk := left.read(1 << 20):
                    if chunk != right.read(len(chunk)):
                        raise ValueError("IPA member changed while signing: " + name)
                if right.read(1):
                    raise ValueError("IPA member changed while signing: " + name)
        for name in _SIGNING:
            with b.open(name) as item:
                while item.read(1 << 20):
                    pass
        return _only_appended_signature(a.read(_BINARY), b.read(_BINARY))


class CoverageTransaction:
    """Each transaction audits its own private inputs, never a previous report."""

    def __init__(self, work, source, image, touchnx, requirements, report, *, deps=None, air_cache=None):
        from shader_coverage import verify
        self.verify = verify
        self.air_cache = air_cache
        self.source, self.image, self.requirements = source, image, requirements
        self.touchnx, self.report, self.deps = touchnx, report, deps
        self.unsigned = _snapshot(source, work / "unsigned.ipa")
        self.audited_image = _snapshot(image, work / "shaders.img")
        self.audited_requirements = _snapshot(requirements, work / "required.json")
        self.unsigned_digest = file_digest(self.unsigned)
        self.requirements_digest = file_digest(self.audited_requirements)
        self.product = None

    def preverify(self):
        self.product = self.verify(self.unsigned, self.audited_image, self.touchnx,
                                   self.audited_requirements, self.report, deps=self.deps, air_cache=self.air_cache)

    def postverify(self, signed, *, signed_sha256):
        # The caller pins this ZIP before unpacking and checking its real
        # signature and entitlements. Reuse cannot approve a different signed file.
        if self.product is None:
            raise ValueError("Missing successful unsigned shader coverage")
        if (file_digest(self.source) != self.unsigned_digest or
                file_digest(self.requirements) != self.requirements_digest):
            raise ValueError("Unsigned package or requirements changed during signing")
        if _same_archive_payload(self.unsigned, signed):
            pins, signed_linked = linked_package(signed)
            if (signed_linked != {k: self.product[k] for k in signed_linked} or
                    pins["shader_image_sha256"].hex() != self.product["image"]):
                raise ValueError("Shader payload or pairing changed while signing")
            mode = "same audited image and signing-only executable delta"
        else:
            product = self.verify(signed, self.audited_image, self.touchnx,
                                  self.audited_requirements, self.report, deps=self.deps, air_cache=self.air_cache)
            if product != self.product:
                raise ValueError("Shader payload or pairing changed while signing")
            mode = "full post-sign audit for an unrecognized executable signing layout"
        # Full bytes, not mtime/index alone. The first full audit already
        # checked image SHA against Pair and inspected its exact private copy.
        if file_digest(self.image) != self.product["image"]:
            raise ValueError("Paired shader image changed during signing")
        if file_digest(signed) != signed_sha256:
            raise ValueError("Signed IPA changed after signature verification")
        return mode
