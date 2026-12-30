// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/AirWideRectangle.h"
#include <assert.h>
#define CHECK(x,S,db,R) g3AirRectGate(x,3,1,17,false,15,15,1664,1277952,S,0x772,db,R)
int main(void) {
 G3Draw d={.address=1,.vs=0x2bde139b2d7fe5beULL,.ps=0x2bde139bde4ef56eULL,
           .width=1560,.height=720,.format=0x28828};
 assert(CHECK(&d,10,false,false));
 assert(!CHECK(&d,14,false,false)); assert(!CHECK(&d,10,true,false));
 assert(!CHECK(&d,10,false,true));assert(!CHECK(&d,10|1<<12,false,false));
 d.width=1440;assert(!CHECK(&d,10,false,false));
}
