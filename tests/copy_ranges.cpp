// SPDX-License-Identifier: GPL-2.0-or-later
#include "video_core/buffer_cache/copy_ranges.h"
#include <cassert>
using namespace VideoCore;

int main() {
    const CopyRange unordered[] = {{60, 8}, {8, 4}, {0, 6}, {4, 4}, {70, 0}, {20, 2}, {4, 4}};
    const auto ranges = NormalizeCopyRanges(70, unordered);
    assert(ranges && (*ranges == std::vector<CopyRange>{{0, 12}, {20, 2}, {60, 8}}));
    // Two intervals share the page [16,32) because the base is unaligned.
    std::vector<CopyRange> spans;
    ForEachCopyPageSpan(7, 16, *ranges, [&](auto at, auto size) { spans.emplace_back(at, size); });
    assert((spans == std::vector<CopyRange>{{7, 22}, {67, 8}}));
    const CopyRange wrapped[] = {{UINT32_MAX - 4, 5}};
    assert(!NormalizeCopyRanges(UINT32_MAX, wrapped));
    assert(!NormalizeCopyRanges(67, unordered));
    assert(NormalizeCopyRanges(0, {})->empty());
}
