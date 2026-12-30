// SPDX-License-Identifier: GPL-2.0-or-later
#include <assert.h>

#include "MobileLog.h"
#include "NxTiming.h"
#include <math.h>
int dm_thermal_now(void) { return 0; }
int main(int argc,char **argv) {
    if ((argc!=2 && argc!=3) || !g3_mobile_log_start(argv[1])) return 1;
#ifdef G3_NX_TIMING_TEST
    assert(!g3HitchStart());
    if (argc==3) {
        g3HitchEnable(true);
        for (int warm=0;warm<2;warm++) {
            for (int i=0;i<(warm ? 20 : 40);i++)
                g3HitchStage(g3HitchStart()-4000000,"archive",warm,true);
            for (int i=0;i<15;i++)
                g3HitchStage(g3HitchStart()-50000000,"live-ps-library",warm,true);
        }
    }
#endif
    uint64_t t=1000000000;
    g3NxAdd(NxSubmitPsoNs,4000000); g3NxAdd(NxHit,3); g3NxAdd(NxMiss,2);
    g3NxAdd(NxHitNs,2000000); g3NxAdd(NxMissNs,4000000);
    g3NxAdd(NxComputeBuilt,1); g3NxAdd(NxComputeBuildNs,13000000);
    g3NxResultWait(1500000); g3NxResultWait(2500000);
    for (unsigned f=1;f<=900;f++) {
        if (f==601) t+=120000000000ull; // suspend before 601
        t+=f<=300 ? 20000000 : f<=600 ? 100000000 : 16000000;
        g3NxFrame(t,f,f>600 ? 2:1,f>300 ? 2:1);
    }
    g3NxPresentGPU(NAN); g3NxPresentGPU(0); g3NxPresentGPU(-1);
    for (int i=0;i<600;i++) g3NxPresentGPU(0.002);
    return 0;
}
