// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirCheckpointRead.h"
#include <assert.h>
int main(void) {
    G3CheckpointRead s={0};
    assert(!g3CheckpointRead(&s,278528,1,278527));
    assert(!g3CheckpointRead(&s,278528,0,0));
    assert(!g3CheckpointRead(&s,278528,0,278529));
    assert(!g3CheckpointRead(&s,278528,0,4096));
    assert(!g3CheckpointRead(&s,278528,2048,4096));
    assert(!g3CheckpointRead(&s,278528,6145,272383));
    assert(g3CheckpointRead(&s,278528,6144,272384));
    assert(!g3CheckpointRead(&s,278528,0,278528));
}
