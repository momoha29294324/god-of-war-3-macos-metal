# SPDX-License-Identifier: GPL-2.0-or-later
"""Use the game's paired low-resolution FX targets and original compositor."""
import hashlib

UNIT = 'recomp_0000c.c'
DIGEST = '0615c2bde5c87bdacba487bf099df30adcf5018ca23a7b2f8a7e7c57bb677106'


def enable_half_resolution(path):
    data = path.read_bytes()
    if path.name != UNIT or hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("Unqualified particle mode translation")
    # In this translation the mode selector is at 0x198ba0. Use its native
    # lock check after the prologue, before the timing-based selection.
    marker = b'r[0] = ((B + 0x476304ull)'
    entry = data.index(b'void f_198ba0(BbCpu *c) {')
    pos = data.index(marker, entry)
    if pos >= data.index(b'L_198bdb:', entry):
        raise ValueError("Particle mode lock check moved")
    selector = b"""{
    const char *half = getenv("G3_HALF_PARTICLES");
    if (!half || (half[0] == '1' && !half[1])) {
        rc_st(B + 0x476300ull, 4, 1);
        rc_st(B + 0x476304ull, 4, 1);
    }
}
"""
    return b'#include <stdlib.h>\n' + data[:pos] + selector + data[pos:]
