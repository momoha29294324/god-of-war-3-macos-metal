// SPDX-License-Identifier: GPL-2.0-or-later
#include <metal_stdlib>
using namespace metal;
kernel void g3_pair_fill(texture2d<uint, access::write> output [[texture(0)]],
                         constant uint &seed [[buffer(0)]], uint2 xy [[thread_position_in_grid]]) {
    output.write(uint4(seed,xy.x,xy.y,seed^xy.x^xy.y),xy);
}
