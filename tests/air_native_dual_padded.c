// SPDX-License-Identifier: GPL-2.0-or-later
#include "AirNativeDualPadded.h"
#include <assert.h>
int main(void) {
    const uint64_t msaa=11010048, destination=4838400;
    assert(g3AirDualPaddedCandidate(1680,720,1792,1792,msaa,msaa,destination,destination,destination)==msaa);
    assert(g3AirDualPaddedCandidate(1680,720,1680,1680,msaa,msaa,destination,destination,destination)==msaa);
    assert(!g3AirDualPaddedCandidate(1680,720,1792,1680,msaa,msaa,destination,destination,destination));
    assert(!g3AirDualPaddedCandidate(1680,720,1792,1792,msaa-1,msaa,destination,destination,destination));
    assert(!g3AirDualPaddedCandidate(1680,720,1792,1792,msaa,msaa-1,destination,destination,destination));
    assert(!g3AirDualPaddedCandidate(1680,720,1792,1792,msaa,msaa,destination,destination-1,destination));
    assert(!g3AirDualPaddedCandidate(1680,720,1792,1792,msaa,msaa,destination,destination,destination-1));
    assert(!g3AirDualPaddedCandidate(1280,960,1280,1280,msaa,msaa,destination,destination,destination));
    assert(!g3AirDualPaddedCandidate(1680,720,1920,1920,msaa,msaa,destination,destination,destination));
}
