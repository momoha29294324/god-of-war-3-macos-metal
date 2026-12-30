// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <algorithm>
#include <cstdint>
#include <optional>
#include <span>
#include <utility>
#include <vector>

// Based on Daedalus fork 239b7df. See docs/CREDITS.md.
namespace VideoCore {
using CopyRange = std::pair<std::uint32_t, std::uint32_t>; // relative offset, byte count
inline std::optional<std::vector<CopyRange>> NormalizeCopyRanges(
    std::uint32_t size, std::span<const CopyRange> input) {
    std::vector<CopyRange> result;
    result.reserve(input.size());
    for (auto [offset, length] : input) {
        if (offset > size || length > size - offset) return std::nullopt;
        if (length) result.emplace_back(offset, length);
    }
    std::sort(result.begin(), result.end());
    std::size_t used = 0;
    for (std::size_t index = 0; index < result.size(); ++index) {
        const auto range = result[index];
        if (used && std::uint64_t(result[used - 1].first) + result[used - 1].second >= range.first) {
            auto& previous = result[used - 1];
            previous.second = std::uint32_t(std::max(std::uint64_t(previous.first) + previous.second,
                std::uint64_t(range.first) + range.second) - previous.first);
        } else result[used++] = range;
    }
    result.resize(used);
    return result;
}

// Page protection covers whole pages, including unaligned endpoints.
// Visit a shared page only once, even if hot-page tracking keeps it dirty.
template <class Callback>
void ForEachCopyPageSpan(std::uint64_t base, std::uint32_t page_size,
                         std::span<const CopyRange> ranges, Callback visit) {
    std::uint64_t begin = 0, end = 0;
    for (auto [offset, length] : ranges) {
        const auto next = base + offset;
        if (end && (end - 1) / page_size != next / page_size) {
            visit(begin, end - begin);
            end = 0;
        }
        if (!end) begin = next;
        end = next + length;
    }
    if (end) visit(begin, end - begin);
}
} // namespace VideoCore
