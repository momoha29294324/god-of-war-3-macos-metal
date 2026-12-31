# SPDX-License-Identifier: GPL-2.0-or-later
"""Observe the CUSA01740 Thin1D tiler before it consumes the linear WAD bytes."""
from guest_version import find

UNIT = "recomp_00012.c"
ENTRY = "241de0"
SHA256 = "d69f803e4a0344fc5beef5879d49ddceb16237391d74e0f25d40deb9c6ab5ce8"


def bind(source):
    start, _, _ = find(source, ENTRY, SHA256, "Play 1D tiler", inner=False)
    at = source.index("{", start) + 1
    # Keep all guest registers and run the original tiler unconditionally.
    probe = "\n    extern void g3TraceTiler(const uint64_t *);\n    g3TraceTiler(c->r);"
    return source[:at] + probe + source[at:]


def bind_sources(sources, destination):
    unit, = (path for path in sources if path.name == UNIT)
    destination.mkdir(exist_ok=True)
    path = destination / UNIT
    path.write_text(bind(unit.read_text()))
    return [path if item == unit else item for item in sources]
