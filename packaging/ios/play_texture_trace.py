# SPDX-License-Identifier: GPL-2.0-or-later
"""Observe the CUSA01740 Thin1D tiler before it consumes the linear WAD bytes."""
import hashlib

UNIT = "recomp_00012.c"
ENTRY = "void f_241de0(BbCpu *c) {"
SHA256 = "d69f803e4a0344fc5beef5879d49ddceb16237391d74e0f25d40deb9c6ab5ce8"


def bind(source):
    if source.count(ENTRY) != 1:
        raise ValueError("Missing or duplicate Play 1D tiler")
    start = source.index(ENTRY)
    end = source.index("\n}", start) + 2
    if hashlib.sha256(source[start:end].encode()).hexdigest() != SHA256:
        raise ValueError("Unqualified Play 1D tiler")
    # Keep all guest registers and run the original tiler unconditionally.
    probe = "\n    extern void g3TraceTiler(const uint64_t *);\n    g3TraceTiler(c->r);"
    return source.replace(ENTRY, ENTRY + probe)


def bind_sources(sources, destination):
    unit, = (path for path in sources if path.name == UNIT)
    destination.mkdir(exist_ok=True)
    path = destination / UNIT
    path.write_text(bind(unit.read_text()))
    return [path if item == unit else item for item in sources]
