#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Inspect an unpacked Play slot or ZIP and build a separate checkpoint ZIP."""
import argparse
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import sys
import tempfile
import zipfile


SLOT = re.compile(r"(?:AUTOSAVE|SD-[0-9]{12})")
MEMBERS = ("/SAVEDATA", ".sce_sys/param.bin", ".sce_sys/icon0.png")
PAYLOAD_SIZE = 278528
PARAM_SIZE = 1328  # src/runtime_savedata.c, OrbisSaveDataParam
LIMITS = (PAYLOAD_SIZE, PARAM_SIZE, 1024 * 1024)
XYZ = struct.Struct("<3f")
CAMERA_BASE, CAMERA_BYTES = 0x58, 0x110


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def field(data, start, length):
    raw, sep, _ = data[start:start + length].partition(b"\0")
    check(sep, f"unterminated string at {start:#x}")
    return raw.decode("utf-8")


def regular_file(path, limit):
    meta = path.lstat()
    check(stat.S_ISREG(meta.st_mode) and meta.st_size <= limit, f"invalid file: {path}")
    return path.read_bytes()


@dataclass(frozen=True)
class Slot:
    name: str
    data: bytes
    param: bytes
    icon: bytes

    def __post_init__(self):
        check(SLOT.fullmatch(self.name), "expected AUTOSAVE or SD-YYMMDDhhmmss")
        check(len(self.data) == PAYLOAD_SIZE and self.data[:4] == bytes.fromhex("0400edc0"),
              "unrecognized Play SAVEDATA")
        check(len(self.param) == PARAM_SIZE, "invalid param.bin size")
        check(self.icon.startswith(b"\x89PNG\r\n\x1a\n"), "invalid icon0.png")
        for offset in self.positions():
            check(all(map(math.isfinite, XYZ.unpack_from(self.data, offset))), "invalid coordinates")
            check(struct.unpack_from("<f", self.data, offset + 12)[0] == 1, "unexpected transform")

    def positions(self):
        """Return camera targets followed by the player translation."""
        size = struct.unpack_from("<H", self.data, 0x46)[0]
        count = struct.unpack_from("<I", self.data, 0x4C)[0]
        check(count in (1, 2) and size == 16 + CAMERA_BYTES * count, "unknown camera layout")
        offsets = []
        for i in range(count):
            start = CAMERA_BASE + i * CAMERA_BYTES
            check(field(self.data, start, 56).startswith("RCM_"), "missing camera identifier")
            check(field(self.data, start + 56, 56).startswith("WAD_"), "missing scene identifier")
            offsets.append(start + 0xB0)
        # Some levels insert a named 136-byte record before the player block.
        end = 0x48 + size
        extra = struct.unpack_from("<H", self.data, end)[0]
        check(extra in (0, 136), "unknown optional record size")
        end += extra
        check(struct.unpack_from("<HH", self.data, end) == (0, 176), "unknown player layout")
        return [*offsets, end + 4 + 48]

    def describe(self):
        return dict(slot=self.name, label=field(self.param, 128, 128),
                    detail=field(self.param, 256, 1024), area=field(self.data, 0x90, 56),
                    camera=field(self.data, CAMERA_BASE, 56), xyz=XYZ.unpack_from(self.data, self.positions()[-1]),
                    sha256=hashlib.sha256(self.data).hexdigest())

    def edit(self, name, label, at, expected):
        param = self.param
        if label is not None:
            raw = label.encode("utf-8")
            check(label.strip() and label.isprintable() and len(raw) < 128,
                  "label must be printable and fit in 127 UTF-8 bytes")
            param = param[:128] + raw.ljust(128, b"\0") + param[256:]
        if expected is not None:
            check(expected == self.describe()["sha256"], "wrong source SAVEDATA SHA-256")
        if at is None:
            return replace(self, name=name, param=param)
        check(expected is not None, "use --expect-sha256 from inspect for experimental coordinates")
        # The two positions share a coordinate frame. Translate both, preserving
        # their offset, the camera ID, the scene, orientation and the event data.
        buf = bytearray(self.data)
        *targets, player = self.positions()
        old = XYZ.unpack_from(buf, player)
        check(len(at) == 3 and all(math.isfinite(v) for v in at), "expected finite x y z")
        XYZ.pack_into(buf, player, *at)
        for offset in targets:
            target = XYZ.unpack_from(buf, offset)
            XYZ.pack_into(buf, offset, *(t + (v - p) for t, v, p in zip(target, at, old)))
        return replace(self, name=name, data=bytes(buf), param=param)


def archive_slots(archive):
    return [p.removesuffix("/SAVEDATA") for p in archive.namelist() if p.endswith("/SAVEDATA")
            and SLOT.fullmatch(p.split("/")[-2])]


def archive_slot(archive, base):
    entries = archive.namelist()
    parts = []
    for suffix, limit in zip(MEMBERS, LIMITS):
        path = base + suffix
        check(entries.count(path) == 1, f"missing or duplicate member: {path}")
        info = archive.getinfo(path)
        check(info.file_size <= limit and not stat.S_ISLNK(info.external_attr >> 16),
              f"invalid member: {path}")
        parts.append(archive.read(info))
    return Slot(base.split("/")[-1], *parts)


def source_path(source):
    source = Path(source).expanduser().absolute()
    check(source.resolve(strict=True) == source, "use a resolved source path without symlinks")
    check(source.is_dir() or source.is_file(), "expected a directory or ZIP")
    return source


def list_slots(source):
    source = source_path(source)
    if source.is_dir():
        slots = [dict(path=str(p), **read_slot(p).describe())
                 for p in sorted(source.iterdir()) if SLOT.fullmatch(p.name) and p.is_dir()]
    else:
        with zipfile.ZipFile(source) as archive:
            slots = [dict(path=base, **archive_slot(archive, base).describe())
                     for base in archive_slots(archive)]
    check(slots, "no Play slots found")
    return slots


def read_slot(source, select=None):
    """Accept a slot directory or an archive. Never extract arbitrary members."""
    source = source_path(source)
    if source.is_dir():
        check(select is None, "--select only applies to ZIP inputs")
        name = source.name
        check(not (source.parent / (name + ".sce_sys")).is_symlink(), "symlinked metadata")
        return Slot(name, *(regular_file(source.parent / (name + suffix), limit)
                            for suffix, limit in zip(MEMBERS, LIMITS)))
    with zipfile.ZipFile(source) as archive:
        candidates = archive_slots(archive)
        if select is not None:
            candidates = [p for p in candidates if p == select]
        check(len(candidates) == 1, f"select exactly one slot with --select: {candidates[:25]}")
        return archive_slot(archive, candidates[0])


def publish(slot, output):
    # Same-volume staging and exclusive publication keep incomplete ZIPs and
    # concurrent writers from replacing an existing save.
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".checkpoint-") as folder:
        stage = Path(folder) / "checked.zip"
        with zipfile.ZipFile(stage, "x", compression=zipfile.ZIP_DEFLATED) as archive:
            for suffix, content in zip(MEMBERS, (slot.data, slot.param, slot.icon)):
                archive.writestr(slot.name + suffix, content)
        check(read_slot(stage) == slot, "ZIP verification failed")
        os.link(stage, output)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    sub.add_parser("list").add_argument("source", type=Path, help="save root directory or ZIP")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("source", type=Path, help="slot directory or ZIP")
    common.add_argument("--select", help="exact path to a slot inside a multi-slot ZIP")
    sub.add_parser("inspect", parents=[common])
    cmd = sub.add_parser("create", parents=[common])
    cmd.add_argument("output", type=Path, help="new .zip outside the source tree")
    cmd.add_argument("--slot", required=True, help="destination name, e.g. SD-261228161500")
    cmd.add_argument("--label", help="new subtitle shown in Load Game")
    cmd.add_argument("--at", nargs=3, type=float, metavar=("X", "Y", "Z"),
                     help="experimental position within the same scene")
    cmd.add_argument("--expect-sha256", help="pin the source payload from inspect")
    cmd.add_argument("--apply", action="store_true", help="write after previewing without this flag")
    args = parser.parse_args(argv)
    try:
        if args.operation == "list":
            print(json.dumps(list_slots(args.source), ensure_ascii=False, indent=2))
            return
        original = read_slot(args.source, args.select)
        report = original.describe()
        if args.operation == "create":
            out = args.output.expanduser().absolute()
            check(out.suffix == ".zip" and out.parent.resolve(strict=True) == out.parent,
                  "use a resolved output directory and .zip extension")
            check(out.parent.is_dir() and os.access(out.parent, os.W_OK), "output directory is not writable")
            check(Path(__file__).resolve().parents[1] not in out.parents, "keep saves outside Git")
            if args.source.expanduser().is_dir():
                root = args.source.expanduser().absolute().parent
                check(args.source.expanduser().absolute() not in out.parents and
                      root / (original.name + ".sce_sys") not in out.parents, "output inside source slot")
            check(not os.path.lexists(out), f"output exists: {out}")
            check(shutil.disk_usage(out.parent).free >= 2 * sum(LIMITS), "insufficient working space")
            new = original.edit(args.slot, args.label, args.at, args.expect_sha256)
            report = dict(source=report, result=new.describe(), output=str(out),
                          experimental=args.at is not None, written=args.apply)
            if args.apply:
                publish(new, out)
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except (ValueError, OSError, RuntimeError, OverflowError, struct.error, zipfile.BadZipFile) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
