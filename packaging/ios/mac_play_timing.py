# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind the adaptive Mac Play clock in the private CUSA01740 AOT unit."""
from guest_version import find, moved

UNIT = "recomp_0000f.c"
# Pin the whole translated function, including the cached register, clock
# source, mode checks and the order of the four time-channel multipliers.
BODY_SHA256 = "9b308704c5a968c709ae0ab5671cca55af3c20f45cdf8fefec1dfbca3ddb0821"
ENTRY = "1ef8b0"
LABEL = "1efc54"
# At this join the original scalar has been stored, but the game hasn't
# scaled its four channels yet. Keep fixed, averaged and loading steps intact.
STEP = """
    {
        float step = g3MacStep(vr[1].f[0], rc_ld(B+0x1a77f40ull,8),
            rc_ld(B+0x44cbb0ull,4)==5 && rc_ld(B+0x1a77f30ull,4)==60 &&
            (rc_ld(B+0x3cdcc0ull,4)&3)==1 && !rc_ld(B+0x1a77f50ull,4) && !rc_ld(B+0x1a77f34ull,4));
        if (step != vr[1].f[0]) {
            vr[1].f[0] = step;
            rc_vst(B+0x3cdca0ull,4,vr[1]);
        }
    }
"""


def bind_clock(source):
    start, end, shift = find(source, ENTRY, BODY_SHA256, "Mac timing", inner=True)
    label = f"L_{moved(LABEL, shift)}:"
    body = source[start:end]
    if body.count(label) != 1:
        raise ValueError("Unqualified Mac timing translation")
    declaration = "#include <stdint.h>\nextern float g3MacStep(float,uint64_t,int);\n"
    return declaration + source[:start] + body.replace(label, label + STEP) + source[end:]
