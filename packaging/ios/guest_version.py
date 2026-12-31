# SPDX-License-Identifier: GPL-2.0-or-later
"""Locate a pinned CUSA01740 function in either supported executable.

CUSA01623 holds the same functions: code 0x10 bytes further on, read-only
constants 0x20 further on, writable data at the same place. A translated body
is accepted only if undoing that layout gives back the pinned digest.
"""
import hashlib
import re

SHIFTS = (0, 0x10)
CODE_END, CONSTANT_END = 0x2f0000, 0x3c0000
ADDRESS = re.compile(r"((?:\b(?:f_|L_|d_)|\bcase 0x|\bB ?\+ ?0x|dn - B (?:>=|<) 0x))([0-9a-f]+)(?=u?l*\b)")


def original(text):
    """Rewrite CUSA01623 addresses as CUSA01740 ones."""
    def move(match):
        at = int(match[2], 16)
        return match[1] + format(at - (0x10 if at < CODE_END else 0x20 if at < CONSTANT_END else 0), "x")
    return ADDRESS.sub(move, text)


def moved(address, shift):
    return format(int(address, 16) + shift, "x")


def find(source, entry, digest, name, *, inner=False):
    """Return (start, end, shift) of one qualified function (or its inside)."""
    found = []
    for shift in SHIFTS:
        marker = f"void f_{moved(entry, shift)}(BbCpu *c) {{"
        if source.count(marker) != 1:
            continue
        start = source.index(marker)
        end = source.index("\n}", start)
        start, end = (start + len(marker), end) if inner else (start, end + 2)
        body = source[start:end]
        if hashlib.sha256((original(body) if shift else body).encode()).hexdigest() == digest:
            found.append((start, end, shift))
    if len(found) != 1:
        raise ValueError(f"Missing, duplicate or unqualified {name} function {entry}")
    return found[0]
