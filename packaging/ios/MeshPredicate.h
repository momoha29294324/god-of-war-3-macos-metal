// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>

// A SET_PREDICATION remains live across packets and nested IBs. Select a
// GPU predicate only for a locally bounded run of indexed mesh draws. Never
// inspect an indirect buffer, follow pointers or execute PM4 in lookahead.
static inline bool g3IndexedPredicateRun(const uint32_t *p,unsigned left) {
    bool indexed=false;
    for (unsigned i=0;i<256 && left;i++) {
        if ((*p>>30)==2) { ++p; --left; continue; }
        unsigned n=2+((*p>>16)&0x3fff);
        if ((*p>>30)!=3 || n>left) return false;
        switch ((*p>>8)&255) {
            case 0x12: return indexed; // context reset also clears predication
            case 0x20: return n==3 && indexed;
            case 0x27:
                if (n!=6) return false;
                if (*p&1) indexed=true;
                break;
            case 0x46:
                if (n!=2 || (p[1]!=0x716 && p[1]!=0x72a && p[1]!=0x72c)) return false;
                break;
            case 0x10: case 0x28: case 0x58: case 0x2a: case 0x2f:
            case 0x69: case 0x76: case 0x79: break;
            default: return false;
        }
        p+=n;
        left-=n;
    }
    return false;
}
