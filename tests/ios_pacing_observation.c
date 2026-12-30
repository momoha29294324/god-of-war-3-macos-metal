// Synthetic IDs with adversarial ordering. No iPhone, Metal or game needed.
#include "PacingObservation.h"
#include <assert.h>
#include <stdio.h>
int main(void) {
    G3PaceObservation p={0};
    G3PaceWindowStats w={0};
    assert(g3PaceStableSource(2,2)==1);
    assert(!g3PaceStableSource(0,2) && !g3PaceStableSource(2,4) &&
           !g3PaceStableSource(2,0) && !g3PaceStableSource(3,3));
    assert(!g3PaceCopy(&p,1,41,7,&w));
    assert(!g3PaceCopy(&p,1,42,7,&w));
    assert(!g3PaceCopy(&p,1,43,8,&w));
    assert(!g3PaceCopy(&p,1,44,0,&w)); // clear or writer touched during copy
    g3PaceObserveEvent(&p,G3PaceCap,1);
    g3PaceObserveEvent(&p,G3PaceOpportunity,1);
    g3PaceObserveEvent(&p,G3PaceNoDrawable,1);
    g3PaceObserveEvent(&p,G3PaceOpportunity,1);
    g3PaceObserveEvent(&p,G3PaceSubmit,1);
    g3PacePresented(&p,1,42,1.033);
    g3PacePresented(&p,1,41,1.000); // callback reordered, exact same source
    g3PacePresented(&p,1,43,1.067);
    g3PacePresented(&p,1,43,1.067); // one confirmed visible instant
    g3PacePresented(&p,1,44,1.100);
    g3PacePresented(&p,1,45,0); // no hardware confirmation
    g3PacePresented(&p,1,46,1.133); // no matching picture
    assert(p.window.attributedCopies==3 && p.window.generated==2);
    assert(p.window.cap==1 && p.window.offered==2 && p.window.unavailable==1 && p.window.submits==1);
    assert(p.window.callbacks==7 && p.window.confirmed==5 && p.window.zeroTime==1 && p.window.duplicateTime==1);
    assert(p.window.newSource==2 && p.window.repeatSource==1 && p.window.unknownSource==2);
    assert(p.window.first==1.000 && p.window.last==1.133);
    for(unsigned i=4;i<G3PaceWindow;i++)
        assert(g3PaceCopy(&p,1,i+100,0,&w)==(i==G3PaceWindow-1));
    assert(w.copies==300 && w.confirmed==5 && p.window.copies==0);
    g3PacePresented(&p,1,41,2.0); // repeats still deduped across summary boundary
    assert(p.window.repeatSource==1 && p.window.newSource==0);
    g3PaceObserveEvent(&p,G3PaceOpportunity,2);
    g3PacePresented(&p,1,43,2.067); // late previous scene
    assert(p.scene==2 && p.window.offered==1 && p.window.confirmed==0);
    assert(!g3PaceCopy(&p,2,500,7,&w));
    assert(!g3PaceCopy(&p,2,500+G3PaceSources,8,&w));
    g3PacePresented(&p,2,500,3); // ledger slot reused but stale ticket cannot alias
    g3PacePresented(&p,2,500+G3PaceSources,4);
    assert(p.window.unknownSource==1 && p.window.newSource==1);
    assert(g3PaceTimedTake(&p,2,1000,5000001000ull,&w));
    for (unsigned i=0;i<100;++i) {
        g3PaceObserveEvent(&p,G3PaceOpportunity,2);
        g3PacePresented(&p,2,500+G3PaceSources,5+i/30.);
    }
    assert(!g3PaceTimedTake(&p,1,1000,5000001000ull,&w)); // stale scene
    assert(!g3PaceTimedTake(&p,2,1000,5000000999ull,&w));
    assert(g3PaceTimedTake(&p,2,1000,5000001000ull,&w));
    assert(w.copies==0 && w.confirmed==100 && w.repeatSource==100 && w.repeatPicture==100 && w.offered==100);
    assert(!g3PaceTimedTake(&p,2,1000,5000001000ull,&w)); // no empty log burst
    g3PacePresented(&p,2,0,10.0);
    assert(p.window.interpolated==1 && p.window.confirmed==1 && !p.window.newSource && !p.window.repeatPicture);
    puts("pacing observation: exact picture and source, bounded scenes, low-motion window without new copies OK");
}
