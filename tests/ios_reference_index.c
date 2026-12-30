// SPDX-License-Identifier: GPL-2.0-or-later
// Direct tests of the iOS adapter around the upstream physical range index.
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "PhysicalIndex.h"

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "FAIL %s:%d: %s\n", __func__, __LINE__, #expr); \
        return false; \
    } \
} while (0)

enum { N = 8 };
static const uint64_t Cell = 4ull * 1024 * 1024;

// Compare every returned object and its multiplicity with a simple exact
// half-open-range oracle. Two objects can name the same physical interval.
static bool matches(G3PhysicalIndex *index, G3Span *spans, const bool *active,
                    uint64_t lo, uint64_t bytes) {
    unsigned counts[N] = {0};
    unsigned *seen = counts;
    __block unsigned unknown = 0;
    g3IndexVisit(index, lo, bytes, ^(G3Span *span) {
        unsigned i = 0;
        while (i < N && &spans[i] != span) ++i;
        if (i == N) ++unknown;
        else ++seen[i];
    });
    if (unknown) return false;
    bool valid = bytes && bytes <= UINT64_MAX - lo;
    for (unsigned i = 0; i < N; ++i) {
        unsigned expected = valid && active[i] && spans[i].lo < lo + bytes && spans[i].hi > lo;
        if (counts[i] != expected) {
            fprintf(stderr, "span %u: got %u hits, expected %u, query %#llx + %#llx\n",
                    i, counts[i], expected, (unsigned long long)lo, (unsigned long long)bytes);
            return false;
        }
    }
    return true;
}

static bool checkIndex(void) {
    G3PhysicalIndex index = {0};
    CHECK(!g3IndexInit(&index, 0));
    CHECK(!g3IndexInit(&index, (1ull << 40) + 1));
    CHECK(g3IndexInit(&index, 256 * Cell));
    G3Span spans[N] = {
        {.lo = Cell - 64, .hi = Cell + 64, .guest = 0x100000},
        {.lo = Cell + 16, .hi = Cell + 48, .guest = 0x200000},
        {.lo = Cell + 16, .hi = Cell + 48, .guest = 0x300000},
        {.lo = Cell + 64, .hi = Cell + 128, .guest = 0x400000},
        {.lo = 20 * Cell, .hi = 90 * Cell, .guest = 0x500000},
        {.lo = 30 * Cell + 32, .hi = 30 * Cell + 96, .guest = 0x600000},
        {.lo = 100 * Cell, .hi = 164 * Cell, .guest = 0x700000},
        {.lo = 170 * Cell, .hi = 235 * Cell, .guest = 0x800000},
    };
    bool active[N] = {0};
    G3Span invalid = {.lo = 2, .hi = 2};
    CHECK(!g3IndexUpdate(&index, &invalid, 1));
    invalid.lo = 255 * Cell;
    invalid.hi = 257 * Cell;
    CHECK(!g3IndexUpdate(&index, &invalid, 1));
    for (unsigned i = 0; i < N; ++i) {
        CHECK(g3IndexUpdate(&index, &spans[i], 1));
        active[i] = true;
    }
    CHECK(!g3IndexUpdate(&index, &spans[0], 1)); // same object and range, no duplicate

    CHECK(matches(&index, spans, active, Cell - 8, 16)); // crosses a cell edge
    CHECK(matches(&index, spans, active, Cell + 20, 8)); // both physical aliases
    CHECK(matches(&index, spans, active, Cell + 64, 64)); // adjacent is not overlap
    CHECK(matches(&index, spans, active, 30 * Cell + 48, 8)); // large item plus small item
    CHECK(matches(&index, spans, active, 100 * Cell, 64 * Cell)); // 64-cell item, once
    CHECK(matches(&index, spans, active, 175 * Cell, 8)); // 65-cell item
    CHECK(matches(&index, spans, active, 0, 256 * Cell)); // large query path, once each
    CHECK(matches(&index, spans, active, Cell, 0));
    CHECK(matches(&index, spans, active, UINT64_MAX - 3, 8)); // overflow is rejected

    CHECK(g3IndexUpdate(&index, &spans[1], 0));
    active[1] = false;
    CHECK(!g3IndexUpdate(&index, &spans[1], 0));
    CHECK(matches(&index, spans, active, Cell + 20, 8)); // second alias survives
    CHECK(g3IndexUpdate(&index, &spans[4], 0));
    active[4] = false;
    CHECK(matches(&index, spans, active, 30 * Cell + 48, 8)); // small item survives

    // Updating an existing object moves it out of every old cell.
    spans[2].lo = 8 * Cell + 32;
    spans[2].hi = 8 * Cell + 64;
    CHECK(g3IndexUpdate(&index, &spans[2], 1));
    CHECK(matches(&index, spans, active, Cell + 20, 8));
    CHECK(matches(&index, spans, active, 8 * Cell + 40, 8));

    const unsigned removal[] = {0, 7, 3, 2, 6, 5};
    for (unsigned i = 0; i < sizeof(removal) / sizeof(removal[0]); ++i) {
        unsigned n = removal[i];
        CHECK(g3IndexUpdate(&index, &spans[n], 0));
        active[n] = false;
        CHECK(matches(&index, spans, active, 0, 256 * Cell));
    }
    CHECK(index.table.n == 0);
    g3IndexDestroy(&index);
    CHECK(index.capacity == 0);
    return true;
}

int main(void) {
    if (!checkIndex()) return 1;
    puts("PASS: iOS physical index");
    return 0;
}
