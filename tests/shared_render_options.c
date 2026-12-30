// SPDX-License-Identifier: GPL-2.0-or-later
#include "RenderOptions.h"
#include <assert.h>
#include <stdio.h>
#ifndef EXPECT_PLAY
#define EXPECT_PLAY 0
#endif
int main(void) {
    const uint64_t giB=1024ull*1024*1024;
    unsetenv("G3_UNIFORM_SNAPSHOTS");
    unsetenv("DM_NVN_ENC_THREAD");
    unsetenv("DM_NVN_SUB_MERGE");
    unsetenv("G3_BATCH_QUERY_POST");
    unsetenv("G3_OPTIMIZE_MATERIALS");
    G3RenderOptions a=g3ReadRenderOptions(4*giB), b=g3ReadRenderOptions(18*giB);
    assert(a.uniformSnapshots==EXPECT_PLAY && b.uniformSnapshots && !a.uniformRequested && !b.uniformRequested);
    assert(a.recordRequested && !a.merge && !a.batchQueries && !a.optimizeMaterials);
    assert(g3ReadRenderOptions(10*giB-1).uniformSnapshots==EXPECT_PLAY);
    assert(g3ReadRenderOptions(10*giB).uniformSnapshots);
    setenv("G3_UNIFORM_SNAPSHOTS","01",1);
    a=g3ReadRenderOptions(4*giB);
    assert(!a.uniformRequested && a.uniformSnapshots==EXPECT_PLAY);
    setenv("G3_UNIFORM_SNAPSHOTS","0",1);
    a=g3ReadRenderOptions(4*giB);
    assert(a.uniformRequested && !a.uniformSnapshots);
    assert(!g3ReadRenderOptions(10*giB).uniformSnapshots);
    setenv("G3_UNIFORM_SNAPSHOTS","1",1);
    setenv("DM_NVN_ENC_THREAD","0",1);
    setenv("DM_NVN_SUB_MERGE","1",1);
    setenv("G3_BATCH_QUERY_POST","1",1);
    setenv("G3_STRICT_WAITS","0",1);
    a=g3ReadRenderOptions(4*giB);
    assert(a.uniformRequested && a.uniformSnapshots && !a.recordRequested &&
           a.merge && a.batchQueries && !a.strictWaits);
    setenv("G3_STRICT_WAITS","1",1);
    assert(g3ReadRenderOptions(4*giB).strictWaits);
    puts("PASS: shared Play and diagnostic replay controls");
}
