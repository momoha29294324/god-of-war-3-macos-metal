// SPDX-License-Identifier: GPL-2.0-or-later
#include <cassert>
#include "packaging/ios/Gnm.cpp"

int main() {
    uint32_t words[26] = {};
    words[25] = 0x1234;
    const uint32_t cs[] = {0x19000, 0, 1, 3, 8, 8, 1};
    assert(g3_set_cs(words, 24, cs) != 0 && !words[0]);
    assert(g3_set_cs(words, 25, cs) == 0);
    assert(words[0] == 0xc0027600 && words[1] == 0x20c && words[2] == cs[0]);
    assert(words[5] == 0x212 && words[6] == 1 && words[7] == 3);
    assert(words[9] == 0x207 && words[10] == 8 && words[11] == 8 && words[12] == 1);
    assert(words[13] == 0xc00a1000 && words[25] == 0x1234);
    words[9] = 0x5678;
    assert(g3_dispatch(words, 8, 8, 4, 1, 0) != 0);
    assert(g3_dispatch(words, 9, 8, 4, 1, 0) == 0);
    assert(words[0] == 0xc0031502 && words[1] == 8 && words[2] == 4);
    assert(words[3] == 1 && words[4] == 1 && words[5] == 0xc0021000);
    assert(words[9] == 0x5678);
}
