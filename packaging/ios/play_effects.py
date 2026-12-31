# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind optional game effects in the private CUSA01740 Play translation."""
from pathlib import Path
import re

from guest_version import SHIFTS, find, moved

EXPOSURE_SHA256 = "561f92536a889507af8a706c6ab3fca2a7b85010694311c48a356fdce990a7a1"
CAMERA_UNIT = "recomp_00001.c"
CAMERA_SHA256 = "ca670e99a663323cc0bc92a84887bacc7813e33e896ee76da337096cd1aa77a4"

# The gate for each effect is in its guest producer, before PM4 is built.
# Pin the entire function, including the local exit, not just its address.
# These are CUSA01740 offsets, independent of the Android patch addresses.
GATES = {
    "recomp_0000b.c": (
        ("161e40", "7f96a3c71eec34cc2e89fa3b538fe3af5c7b4354b236c2bc3e70958e9a811bdb",
         "G3Bloom", "1626ea"),
        ("16b0e0", "b03b0350e12a1a7671ddffbaf3fb9faebddf1f19b7c7daee364b7400f9cb1440",
         "G3MotionBlur", "16bcbe"),
    ),
    "recomp_0000c.c": (
        ("19d2f0", "2e3f146e0adcb63ba039d26f9c0ddfc57d50b6eea0b83540fd073af30c39144d",
         "G3SoftParticles", "19d88a"),
    ),
    "recomp_0000d.c": (
        ("1b7240", "2099d44b3de27396af1a09e16703d10be7e19980ab4c35c10e0b1a8a8c24c117",
         "G3Shadows", "1b729f"),
    ),
    "recomp_00010.c": (
        ("20b030", "5b7f6884a2796b19463ea4e1a886a783c78204037f81ab944647533a194a4a48",
         "G3SSAO", "20be87"),
    ),
}
# These CUSA01623 bodies differ from the pinned ones elsewhere. Their guard,
# its only target and the shared epilogue were reviewed on their own.
DIGESTS_01623 = {
    "G3Bloom": "be88397c3149b442429642a6d880fb80f35a8eb37f6b46f6f8067ea30ac0d103",
    "G3MotionBlur": "60149592ae919b78c15b09bab66d7ef45d1358f024336abd9eaba644e3771e02",
    "G3SSAO": "a1f58eaf62c550a9a8ce929d2ee8dacd76310c9d88f9e797d3933606a8276e75",
}


def qualified_body(source, entry, digest, effect):
    start, end, shift = find(source, entry, digest, effect)
    return start, end, source[start:end], shift


def bind_camera_shake(source):
    # The registration at 0x114320 gives CameraSway and CameraShake separate
    # owners. At 0x3f563 only the latter's transform is loaded, after both
    # updates. Leave the effect clocks and the stored guest matrices intact.
    start, end, body, _ = qualified_body(source, "3f490", CAMERA_SHA256, "CameraShake")
    loads = "\n".join(
        f"rc_vset(&vr[{reg}], rc_vld((0x{offset:x}ull + r[0]), 16), 16, 1);"
        for reg, offset in zip((0, 1, 2, 9), (0x90, 0xa0, 0xb0, 0xc0))
    )
    if body.count(loads) != 1:
        raise ValueError("Missing CameraShake transform")
    scale = "g3ScaleCameraShake(vr[0].f, vr[1].f, vr[2].f, vr[9].f, g3ActiveQuality.cameraShakePercent);"
    return source[:start] + body.replace(loads, loads + "\n" + scale) + source[end:]


def bind_exposure(source):
    # HDRLuminance sets position (0) and UV (2) once for all five passes.
    # The immediate draw helper sums every enabled attribute to get stride.
    # A stale float2 makes its 60-byte triangle yield only 60 / 28 = 2 vertices,
    # leaving the death screen's 1x1 luminance in place after a retry.
    start, end, body, _ = qualified_body(source, "1642d0", EXPOSURE_SHA256, "HDRLuminance")
    position = "r[6] = (uint32_t)(0x0ull);\nr[2] = (uint32_t)(0x14ull);"
    if body.count(position) != 1:
        raise ValueError("Missing HDRLuminance position binding")
    # Match the guest vertex reset: clear only DATA_FORMAT in descriptor word 3.
    reset = """for (unsigned slot = 0; slot < 16; ++slot) {
    const uint64_t word = r[7] + 0x434ull + 16 * slot;
    const uint32_t value = rc_ld(word, 4);
    if (value & 0x78000u) rc_st(word, 4, value & ~0x78000u);
}
"""
    return source[:start] + body.replace(position, reset + position) + source[end:]


def bind_gate(source, entry, digest, effect, target):
    if effect in DIGESTS_01623 and f"void f_{moved(entry, SHIFTS[1])}(BbCpu *c) {{" in source:
        digest = DIGESTS_01623[effect]
    start, end, body, shift = qualified_body(source, entry, digest, effect)
    label = f"L_{moved(target, shift)}"
    if body.count(label + ":") != 1:
        raise ValueError(f"Unqualified {effect} translation")

    disabled = f"!g3ActiveQuality.enabled[{effect}]"
    if effect == "G3SoftParticles":
        # Material setup has already looked up PS3_RF_SoftParticles. Only
        # change its boolean result. Keep the emitter and its normal variant.
        body = body.replace(label + ":", f"{label}: if ({disabled}) r[0] &= ~0xffull;\n")
    else:
        # Select the existing inactive path. Preserve the prologue, stack
        # checks and, for bloom, the game's inactive-state bookkeeping.
        if effect == "G3Bloom":
            # Shell, pause and upgrade menus depend on the original composite.
            disabled += " && !rc_ld(B+0x4203d0ull,4) && !rc_ld(B+0x4203d4ull,4) && !rc_ld(B+0x4203d8ull,4)"
        match = re.search(r"^if \(rc_cond\([^\n]+\)\) goto " + label + r";$", body, re.M)
        if not match:
            raise ValueError(f"Missing {effect} inactive path")
        body = body[:match.start()] + f"if ({disabled}) goto {label};\n" + body[match.start():]
    return source[:start] + body + source[end:]


def bind_sources(sources, destination):
    units = set(GATES) | {CAMERA_UNIT}
    if sorted(p.name for p in sources if p.name in units) != sorted(units):
        raise ValueError("Missing or duplicate Play effect units")
    destination.mkdir(exist_ok=True)
    # Embed the shared ABI in each affected unit so compile_units includes
    # it in the source digest without invalidating unrelated AOT objects.
    header = Path(__file__).with_name("PlayQuality.h").read_text()
    result = []
    for path in sources:
        if path.name in units:
            source = path.read_text()
            if path.name == CAMERA_UNIT:
                camera = Path(__file__).with_name("CameraShake.h").read_text()
                source = camera + "\n" + bind_camera_shake(source)
            if path.name == "recomp_0000b.c":
                source = bind_exposure(source)
            for gate in GATES.get(path.name, ()):
                source = bind_gate(source, *gate)
            path = destination / path.name
            path.write_text(header + "\n" + source)
        result.append(path)
    return result
