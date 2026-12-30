# SPDX-License-Identifier: GPL-2.0-or-later
"""Opt-in CUSA01740 AOT scheduling experiment. Never modify the source dump."""
import hashlib
import re

# This revision's loader entry is 0x1f3a80, not the CUSA01623 entry.
# Both units include direct calls. Pin the entire translations (including
# caller conventions, state address and frame-rate loads), not a prologue.
UNITS = {
    'recomp_00008.c': ({'fe8500e0a75a3ed758a2fe77c4cc08b47bd5dc9c493ad45e6e2a3d961a382a9a'}, 7),
    'recomp_0000f.c': ({
        # Fixed 720p, fixed 540p and adaptive Play. Only display operands
        # differ between these translations. The loader call is identical.
        'c359f9bf8521dda726f1e4c0267458eba3f1b4bf9e98d49682025b81a7f9c2fa',
        '3035f1ce6554233993e5a0f4b2bb94fc6121c81cf564d4794e971bf380bb6cef',
        '019047e930477dbb2d2772aa5f1fa3d7786a85a08770c6330453127a27b3f1d1',
    }, 1),
}

# Repeat the original complete generated call, including register spills,
# only when the game consumed its full slice in load/restart state 3.
# Gameplay streaming (5), I/O stalls yielding early and completion all exit.
LOOP = r'''{
    uint64_t begin = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW), start = begin;
    for (;;) {
        @CALL@
        if (!(uint32_t)r[0] || rc_ld(B + 0x44cbb0ull, 4) != 3) break;
        uint64_t now = clock_gettime_nsec_np(CLOCK_MONOTONIC_RAW);
        uint32_t bits = rc_ld(B + 0x3cdc80ull, 4);
        float hz;
        memcpy(&hz, &bits, sizeof(hz));
        if (!(hz >= 1 && hz <= 1000) || now - begin >= 12000000 ||
            (now - start) * (double)hz < 100000000.0) break;
#ifdef G3_WAD_TRACE
        fprintf(stderr, "WAD repeat: elapsed=%llu hz=%g\n", now - begin, hz);
#endif
        start = now;
    }
}'''


def expand(path):
    data = path.read_bytes()
    digests, count = UNITS[path.name]
    if hashlib.sha256(data).hexdigest() not in digests:
        raise ValueError(f"Unqualified WAD loader translation: {path.name}")
    source, actual = re.subn(r'(?m)^L_[a-f0-9]+: (\{ extern RcFn d_1f3a80; .*? \})$',
        lambda match: match[0].split(': ', 1)[0] + ': ' + LOOP.replace('@CALL@', match[1]),
        data.decode())
    if count != actual:
        raise ValueError("Unexpected loader call count")
    return ('#include <time.h>\n#include <stdio.h>\n' + source).encode()
