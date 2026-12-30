#include <assert.h>
#include "packaging/ios/AirCheckpointRead.h"
#define GAME "/Volumes/Example/GOW3"
#define ROOT GAME "/"
#define RUN "_build/capture43-gaia-headless-native-"
#define LEAF "/User/savedata/1/CUSA01740/AUTOSAVE/SAVEDATA"
int main(void) {
    assert(!g3AirCheckpointIsolatedPath(NULL,ROOT RUN "run" LEAF));
    assert(!g3AirCheckpointIsolatedPath("",ROOT RUN "run" LEAF));
    assert(!g3AirCheckpointIsolatedPath("/Volumes/Example",ROOT RUN "run" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,GAME "-other/" RUN "run" LEAF));
    assert(g3AirCheckpointIsolatedPath(GAME,ROOT RUN "horplus-title-abi-first" LEAF));
    assert(g3AirCheckpointIsolatedPath(GAME,ROOT "_wide-air-recovery/historical" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT "_wide-air-recovery/../other" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT "_wide-air-recovery/run/other" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT "_wide-air-recovery/run/User/other"));
    assert(!g3AirCheckpointIsolatedPath(GAME,0));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT RUN LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT RUN "x/../other" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT RUN "../x" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT RUN "x" LEAF "/more"));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT "_build/not-a-test" LEAF));
    assert(!g3AirCheckpointIsolatedPath(GAME,ROOT RUN "x/User/savedata/1/CUSA01740/USERDATA/SAVEDATA"));
    assert(!g3AirCheckpointIsolatedPath(GAME,"/tmp/" RUN "x" LEAF));
}
