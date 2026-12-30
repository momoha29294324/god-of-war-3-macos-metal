# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind the seven src/cheat_hook.h options in the CUSA01740 Play AOT units."""
import hashlib
from pathlib import Path

# Each entry pins a complete translated function. There are two rage writers,
# and only the final health store after the clamp is a cheat site. The old
# x86 trampolines never run on either ARM64 host.
SITES = {
    "recomp_00002.c": (
        ("50160", "e01bfd64c347b10d91c943de35330921646209d3369a8c798703dbf5adc4ccdb", "Health"),
    ),
    "recomp_00003.c": (
        ("72c20", "3719a83b69af8c14057e94608e3862ecb0ea7ca4fb2c9f9d1e5f70737d0cc2e0", "Magic"),
        ("72d30", "6c45e48df5f831bd8cf89373c74fb2ffd5de8c5c25807072f927e95540ac658a", "Item"),
        ("6a930", "1f27106e10d7566cca413438f9d06bb1f63597c2abc9bd1033c0e845251de894", "Rage"),
        ("6a470", "cca0439b1bddc13d1df4cad75b55c7293d6d5ab7478f7f79e4c5f55da7df0074", "Rage"),
        ("6a9e0", "154a0f37b9d35aecff4d536662ab84e09eaec4f398abeb45f7f7e4546cef129d", "Orbs"),
    ),
    "recomp_00004.c": (
        ("95a40", "b3f2c9d8c824ca587088c93a4dc5c122843071d0a0cfd32502e7d6c6b7e73d62", "Jumps"),
    ),
    "recomp_00006.c": (
        ("c77d0", "e03da1eea7962f477fa05dc79db3b8f9f7dc032b2aa49a941963f9d47a0225c1", "VeryHard"),
    ),
}


def edit(cheat):
    enabled = f"g3CheatEnabled(G3Cheat{cheat})"
    if cheat == "Health":
        site = "rc_vst((0x1ccull + r[13]), 4, vr[0]);\nr[0] = (rc_ld((0x0ull + r[13]), 8));"
        return site, (f"if ({enabled} && !rc_ld(r[13]+0x298ull, 1)) "
                      "rc_vset(&vr[0], rc_vld(r[13]+0x1d0ull, 4), 16, 1);\n" + site)
    if cheat in ("Magic", "Item"):
        # The upper clamp operand holds the current upgrade's maximum.
        field = "0x1d0ull + r[3]" if cheat == "Magic" else "0x1d4ull + r[7]"
        site = f"rc_vst(({field}), 4, vr[0]);"
        return site, f"if ({enabled}) vr[0].f[0] = vr[1].f[0];\n" + site
    if cheat in ("Rage", "Orbs"):
        # Keep the game's following calculations on the original registers.
        # Use the actual caps, including 100 for rage, not an out-of-range value.
        field, reg, cap = (("0x1d8ull + r[3]", 1, "100.0f") if cheat == "Rage"
                           else ("0x1e8ull + r[7]", 0, "999999.0f"))
        site = f"rc_vst(({field}), 4, vr[{reg}]);"
        value = "(BbVec){.f={" + cap + "}}"
        return site, f"rc_vst(({field}), 4, {enabled} ? {value} : vr[{reg}]);"
    if cheat == "Jumps":
        # Mask just the player's used-air-jump test. Leave movement flags intact.
        prefix = "const uint64_t ea = (0x4acull + r[12]); const uint64_t a = rc_ld(ea, 1); "
        return (prefix + "const uint64_t b = 0x4ull;",
                prefix + f"const uint64_t b = ({enabled} && !rc_ld(r[12]+0x298ull, 1)) ? 0 : 4;")
    if cheat == "VeryHard":
        # Affect only the completion query, without storing a completion flag.
        test = "(r[1] & 0xffull); const uint64_t b = 0x8ull;"
        return "const uint64_t a = " + test, f"const uint64_t a = {enabled} ? 8 : " + test
    raise ValueError(f"Unknown Play cheat {cheat}")


def bind_site(source, entry, digest, cheat):
    marker = f"void f_{entry}(BbCpu *c) {{"
    if source.count(marker) != 1:
        raise ValueError(f"Missing or duplicate {cheat} function {entry}")
    start = source.index(marker)
    end = source.index("\n}", start) + 2
    body = source[start:end]
    original, replacement = edit(cheat)
    if hashlib.sha256(body.encode()).hexdigest() != digest or body.count(original) != 1:
        raise ValueError(f"Unqualified {cheat} translation at {entry}")
    return source[:start] + body.replace(original, replacement) + source[end:]


def bind_sources(sources, destination):
    if sorted(p.name for p in sources if p.name in SITES) != sorted(SITES):
        raise ValueError("Missing or duplicate Play cheat units")
    destination.mkdir(exist_ok=True)
    # Include the shared ABI in the object-cache digest, as for Play effects.
    header = Path(__file__).with_name("PlayCheats.h").read_text()
    result = []
    for path in sources:
        if path.name in SITES:
            source = path.read_text()
            for site in SITES[path.name]:
                source = bind_site(source, *site)
            path = destination / path.name
            path.write_text(header + "\n" + source)
        result.append(path)
    return result
