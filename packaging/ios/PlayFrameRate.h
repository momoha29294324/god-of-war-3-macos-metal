// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

enum { G3DefaultFPSCap = 30 };

static const unsigned g3SourceRates[]={24,30,40,48,60,80,120};
static inline unsigned g3PrePlayCap(unsigned value) {
    for (unsigned i=0;i<sizeof g3SourceRates/sizeof *g3SourceRates;i++)
        if (g3SourceRates[i]==value) return value;
    return 0;
}
static inline bool g3CanGenerate(unsigned rate) {
    return rate<=60 && g3PrePlayCap(rate);
}
static inline unsigned g3PlayClockLimit(unsigned rate,bool mobile) {
    return !rate && mobile ? 60 : rate;
}
static inline int g3MacFPSLimit(const char *value) {
    if (!value) return G3DefaultFPSCap;
    if (!strcmp(value,"0")) return 0;
    unsigned rate=0;
    if (*value=='0') return -1;
    for (;*value;value++) {
        if (*value<'0' || *value>'9' || rate>12) return -1;
        rate=10*rate+(*value-'0');
    }
    return g3PrePlayCap(rate) ? (int)rate : -1;
}

// Never speed up fixed steps or movies. Variable gameplay above 60 uses
// the AOT measured step and still observes the chosen source ceiling.
static inline uint64_t g3SourcePeriod(unsigned limit,unsigned hold,bool unlocked) {
    uint64_t guest=unlocked && hold==1 ? 0 : hold*1000000000ull/60;
    uint64_t cap=limit ? 1000000000ull/limit : 0;
    return guest>cap ? guest : cap;
}
