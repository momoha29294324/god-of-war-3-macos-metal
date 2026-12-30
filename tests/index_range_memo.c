#include "IndexRangeMemo.h"
#include <assert.h>
int main(void) {
    G3IndexRangeMemo m={0}; uint16_t a[]={2,9,3}; uint32_t last; int hit;
    assert(g3IndexMemoBound(&m,a,2,3,-2,&last,&hit) && last==7 && !hit);
    assert(g3IndexMemoBound(&m,a,2,3,-2,&last,&hit) && last==7 && hit);
    a[1]=12;
    assert(g3IndexMemoBound(&m,a,2,3,-2,&last,&hit) && last==10 && !hit);
    a[2]=1;
    assert(!g3IndexMemoBound(&m,a,2,3,-2,&last,&hit) && !hit);
    assert(g3IndexMemoBound(&m,a,2,3,0,&last,&hit) && last==12 && !hit);
    uint32_t b[]={4,0x100000};
    assert(!g3IndexMemoBound(&m,b,4,2,0,&last,&hit));
}
