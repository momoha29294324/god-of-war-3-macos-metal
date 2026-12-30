// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

static inline bool g3PsoNormalPlay(void) {
#if defined(GOW3_IOS_PLAY) && !defined(G3_IOS_FIRST_BATTLE)
    return getenv("G3_BENCH_NO_AUTO_CAPTURE")==NULL;
#else
    return false;
#endif
}
static inline bool g3PsoRequested(const char *key) {
    const char *choice=getenv(key);
    return choice ? !strcmp(choice,"1") : g3PsoNormalPlay();
}
static inline bool g3PsoArchiveRequested(void) { return g3PsoRequested("G3_PSO_ARCHIVE"); }
static inline bool g3PsoManifestRequested(void) { return g3PsoRequested("G3_PSO_MANIFEST"); }
