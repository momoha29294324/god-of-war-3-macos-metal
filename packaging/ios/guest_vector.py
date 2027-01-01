# SPDX-License-Identifier: GPL-2.0-or-later
"""Replace the barrier around every guest vector access. See GuestVector.h."""
from pathlib import Path
import re

INCLUDE = '#include "recomp/rc.h"\n'
CONSTANT = re.compile(r"\brc_vld\(\(B \+ 0x([0-9a-f]+)ull\), (\d+)\)")


def bind(source, read_only):
    """read_only: first address after the executable's leading read-only segment."""
    if source.count(INCLUDE) != 1:
        raise ValueError("Unexpected translated unit")

    def constant(match):
        at, size = int(match[1], 16), int(match[2])
        return match[0].replace("rc_vld", "g3VldConstant") if at + size <= read_only else match[0]
    source = CONSTANT.sub(constant, source)
    source = re.sub(r"\brc_vld\(", "g3Vld(", source)
    source = re.sub(r"\brc_vst\(", "g3Vst(", source)
    header = Path(__file__).with_name("GuestVector.h").read_text()
    return source.replace(INCLUDE, INCLUDE + header, 1)


def bind_sources(sources, destination, read_only):
    destination.mkdir(exist_ok=True)
    result = []
    for path in sources:
        text = path.read_text()
        if INCLUDE in text and ("rc_vld(" in text or "rc_vst(" in text):
            path = destination / path.name
            path.write_text(bind(text, read_only))
        result.append(path)
    return result
