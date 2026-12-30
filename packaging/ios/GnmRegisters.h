// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdint.h>
#include <string.h>

// The caller has bounds-checked the packet and register range. Only a
// changed dynamic state needs a dirty bit. All other writes can copy the
// packet directly, without reading the old register file first.
static inline unsigned g3WriteRegisters(uint32_t *dst,const uint32_t *src,
                                        unsigned words,unsigned state) {
    if (state && !memcmp(dst,src,words*sizeof(*dst))) return 0;
    // Give Clang constant sizes for the common SET_*_REG packets.
    switch (words) {
        case 1: *dst=*src; break;
        case 2: memcpy(dst,src,8); break;
        case 4: memcpy(dst,src,16); break;
        case 8: memcpy(dst,src,32); break;
        default: memcpy(dst,src,words*sizeof(*dst)); break;
    }
    return state;
}
