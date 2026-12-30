// SPDX-License-Identifier: GPL-2.0-or-later
#include "../packaging/ios/BenchPad.h"
#include <assert.h>
#include <unistd.h>

int main(void) {
    G3BenchPad pad;
    const uint32_t expected[]={0x8000,5,250,120,128,128};
    assert(g3ReadBenchPad(STDIN_FILENO,&pad)==1);
    assert(!memcmp(&pad,expected,sizeof(pad)));
    for (int i=0;i<4;i++) {
        assert(g3ReadBenchPad(STDIN_FILENO,&pad)==-1 && errno==EPROTO);
        assert(!memcmp(&pad,expected,sizeof(pad)));
    }
    assert(g3ReadBenchPad(STDIN_FILENO,&pad)==0);
    assert(g3ReadBenchPad(-1,&pad)==-1 && errno==EBADF);
    return 0;
}
