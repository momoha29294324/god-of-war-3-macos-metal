// SPDX-License-Identifier: GPL-2.0-or-later
#include "AirNativeDualAudit.h"
#include "DualColorLayout.h"
#include <assert.h>
int main(void) {
    assert(g3AirDualReject(0x24a,0xe4e10f2e,1280,960,1280,960,
           g3DualColorBytes(1280,960,1280,false),true)==0);
    assert(g3AirDualReject(0x24a,0xe4e10f2e,1680,720,1680,720,
           g3DualColorBytes(1680,720,1792,false),true)==G3_AIR_DUAL_FOOTPRINT);
    assert(g3AirDualReject(0x23a,0,1680,720,1280,960,123,false)==
           (G3_AIR_DUAL_FORMAT|G3_AIR_DUAL_FLAGS|G3_AIR_DUAL_EXTENT|G3_AIR_DUAL_DEST));
    return 0;
}
