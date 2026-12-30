# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile the optional surface layout specialization into private Play AOT."""
import hashlib
from pathlib import Path

UNIT = "recomp_00011.c"
# Pin the caller and its transitive layout helpers before the independent
# texture tracer instruments the tiler in the second unit.
PINS = {
    UNIT: "eefd5341e82bbbd7ed75e6a9f4029cb8891217c36d9d64067ee52f0fee8e76f0",
    "recomp_00012.c": "aee6af532c2cffdce494a05e222080fd4c929ddb092cfe116130a5dcef5d0c87",
}
ENTRY = '__attribute__((visibility("hidden"))) void f_23f7e0(BbCpu *c) {'
PATH = "r[9] = (r[0]);\n{ extern RcFn d_241370;"


def bind_sources(sources, destination, mode):
    if mode not in ("verify", "1"):
        raise ValueError("Unknown surface layout cache mode")
    for name, expected in PINS.items():
        unit, = (path for path in sources if path.name == name)
        if hashlib.sha256(unit.read_bytes()).hexdigest() != expected:
            raise ValueError(f"Unqualified surface layout translation in {name}")
    unit, = (path for path in sources if path.name == UNIT)
    text = unit.read_text()
    if text.count(ENTRY) != 1:
        raise ValueError("Expected one surface layout entry")
    start = text.index(ENTRY)
    end = text.index("\n}", start) + 2
    body = text[start:end]
    if body.count(PATH) != 1:
        raise ValueError("Expected one surface layout helper call")
    # Keep the original function's external symbol and entry in the dispatch
    # table. Only the successful path through this helper can populate a slot.
    original = body.replace(ENTRY, "static void g3LayoutOriginal(BbCpu *c, int *qualified) {")
    original = original.replace(PATH, "*qualified = 1;\n" + PATH)
    code = Path(__file__).with_name("SurfaceLayout.inc").read_text()
    destination.mkdir(exist_ok=True)
    output = destination / UNIT
    output.write_text(text[:start] + original + "\n" + code +
                      f"\n{ENTRY}\n    g3Layout(c, {int(mode == 'verify')});\n}}" + text[end:])
    return [output if path == unit else path for path in sources]
