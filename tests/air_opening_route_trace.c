// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirOpeningRouteTrace.h"
#include <assert.h>
int main(void) {
    assert(!strcmp(g3AirRouteMember("/app0/EXEC/WAD/PS4_LE/R_POSHORSE00.WAD"),"EXEC/WAD/PS4_LE/R_POSHORSE00.WAD"));
    assert(g3AirRouteMember("/app0/ENGLISH/abc_01.XVAG"));
    assert(!g3AirRouteMember("/app0/EXEC/../test") && !g3AirRouteMember("/app0/EXEC//test"));
    assert(!g3AirRouteMember("/data/EXEC/item") && !g3AirRouteMember("/app0/EXEC/a\nb"));
    return 0;
}
