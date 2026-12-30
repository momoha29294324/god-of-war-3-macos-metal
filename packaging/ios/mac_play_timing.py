# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind the adaptive Mac Play clock in the private CUSA01740 AOT unit."""
import hashlib

UNIT = "recomp_0000f.c"
# Pin the whole translated function, including the cached register, clock
# source, mode checks and the order of the four time-channel multipliers.
BODY_SHA256 = "9b308704c5a968c709ae0ab5671cca55af3c20f45cdf8fefec1dfbca3ddb0821"
ENTRY = "void f_1ef8b0(BbCpu *c) {"
LABEL = "L_1efc54:"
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
    if source.count(ENTRY) != 1:
        raise ValueError("Missing or duplicate Mac timing entry")
    start = source.index(ENTRY) + len(ENTRY)
    end = source.index("\n}", start)
    body = source[start:end]
    if hashlib.sha256(body.encode()).hexdigest() != BODY_SHA256 or body.count(LABEL) != 1:
        raise ValueError("Unqualified Mac timing translation")
    declaration = "#include <stdint.h>\nextern float g3MacStep(float,uint64_t,int);\n"
    return declaration + source[:start] + body.replace(LABEL, LABEL + STEP) + source[end:]
