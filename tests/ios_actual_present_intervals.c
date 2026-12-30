// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/PacingObservation.h"
#include <assert.h>

int main(void) {
    G3PaceObservation p={0};
    G3PaceWindowStats w;
    g3PacePresented(&p,1,0,10.05); // feedback can arrive unordered
    g3PacePresented(&p,1,0,10.01);
    g3PacePresented(&p,1,0,10.02);
    g3PacePresented(&p,1,0,10.02);
    g3PacePresented(&p,1,0,0);
    assert(g3PaceTake(&p,&w));
    assert(w.actualCount==3 && w.duplicateTime==1 && w.zeroTime==1);
    G3PaceIntervals d=g3PaceActualIntervals(&w);
    assert(d.count==2 && d.lowCount==1 && fabs(d.lowFPS-1000./30)<1e-8);
    assert(fabs(d.p95Ms-30)<1e-8 && fabs(d.maxMs-30)<1e-8);

    // The worst hitch is on the reporting boundary. A late timestamp
    // shouldn't extend it. 101 intervals have two samples in the slowest 1%.
    g3PacePresented(&p,1,0,10.04);
    g3PacePresented(&p,1,0,10.13);
    for (unsigned i=0;i<100;++i) g3PacePresented(&p,1,0,10.17+i*.01);
    assert(g3PaceTake(&p,&w) && w.confirmed==102);
    d=g3PaceActualIntervals(&w);
    assert(d.count==101 && d.lowCount==2 && fabs(d.lowFPS-1000./60)<1e-8);
    assert(fabs(d.p95Ms-10)<1e-8 && fabs(d.p99Ms-40)<1e-8 && fabs(d.maxMs-80)<1e-8);

    g3PacePresented(&p,2,0,50);
    assert(g3PaceTake(&p,&w) && !g3PaceActualIntervals(&w).count);
    for(unsigned i=1;i<=G3PaceDeltaMax+1;++i) g3PacePresented(&p,3,0,i);
    assert(g3PaceTake(&p,&w) && w.actualOverflow && !g3PaceActualIntervals(&w).count);
    g3PacePresented(&p,3,0,G3PaceDeltaMax+2);
    assert(g3PaceTake(&p,&w) && !g3PaceActualIntervals(&w).count);
    for(unsigned i=0;i<G3PaceDeltaMax;++i) g3PacePresented(&p,3,0,G3PaceDeltaMax+3+i);
    assert(g3PaceTake(&p,&w) && g3PaceActualIntervals(&w).count==G3PaceDeltaMax);
}
