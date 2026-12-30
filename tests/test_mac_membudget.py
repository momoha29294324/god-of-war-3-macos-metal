"""Check the unmodified PS4 memory-budget policy on macOS, without a game or GPU."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "packaging/ios/third_party/ps4-native-mac"

# Copied from ps4-native-mac at 40062a1a9fb4dfa06d14e2a4447f8800ec963181.
EXPECTED = {
    "ps4_gnm_membudget.h": "42dca27d586ff769f08d27c48efd8299caa2eb573e9183edc83430fd33452703",
    "ps4_gnm_membudget.c": "232391a8b056119395f6f2e2d5e16108916b62adac93fbfa637e65d71d71e7c4",
    "tex_evict_policy_test.inc": "0619359c96cab954f475f67757535c37cbbee605002e86ae8dd62f7a44311566",
}

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "ps4_gnm_membudget.h"
#include "tex_evict_policy_test.inc"
#include "CachePressure.h"

static void test_cache_pressure() {
    G3CachePressure s{};
    s.windowLimit=G3WindowNormal;
    uint64_t now=0;
    auto tick=[&](uint64_t available=4096,G3MemoryLevel level=G3MemoryNormal,uint64_t charged=512) {
        now+=100*MS;
        return g3CacheSweep(&s,now,available<<20,level,charged<<20,1024ull<<20);
    };
    check(!tick() && s.windowLimit==G3WindowNormal, "abundant headroom leaves defaults alone");
    check(tick(511)==(257ull<<20) && s.windowLimit==G3WindowTight, "trim toward goal");
    check(!tick(450), "no repeated scan while low");
    check(tick(0)==G3HeadroomGoal, "headroom collapse bypasses the normal trim cooldown");
    check(!tick(0), "no repeated scans at zero headroom");
    check(tick(4096,G3MemoryCritical)==(512ull<<20), "system escalation with large entitlement");
    check(!tick(4096,G3MemoryCritical), "do not repeat a single pressure event");
    for (unsigned i=0;i<9;i++) tick();
    check(s.windowLimit==G3WindowTight, "short recovery does not grow");
    tick(767);
    for (unsigned i=0;i<9;i++) tick();
    tick(4096,G3MemoryNormal,930);
    now+=60000*MS;
    tick();
    check(s.windowLimit==G3WindowTight && s.healthy==1, "GPU high water and suspension reset recovery");
    for (unsigned i=0;i<9;i++) tick();
    check(s.windowLimit==G3WindowTight+G3WindowStep, "grow one step");
    g3ConstrainWindows(&s);
    for (unsigned i=0;i<9;i++) tick();
    g3ConstrainWindows(&s);
    tick();
    check(s.windowLimit==G3WindowTight && s.healthy==1, "repeated allocation failure restarts recovery");
    for (unsigned i=0;i<49;i++) tick(768);
    check(s.windowLimit==G3WindowNormal, "sustained recovery restores but never exceeds normal limit");
    check(tick(0)==G3HeadroomGoal && s.windowLimit==G3WindowTight, "zero iOS headroom is real pressure");
}

static void test_boundaries() {
    const ps4_texcache_policy p = small_policy(100);
    const uint64_t now = 10000 * MS;
    check(!ps4_texcache_evict_due(&p, 100, 0), "exactly at budget: no eviction");
    check(ps4_texcache_evict_due(&p, 101, 0), "one byte over budget: eviction due");
    check(ps4_texcache_evict_due(&p, 0, 1), "GPU pressure overrides cache budget");

    // Equal timestamps sort by sequence, then by ID, independent of input order.
    ps4_texcache_item tie[] = {
        {1000 * MS, 4, 30, 1}, {1000 * MS, 2, 30, 9},
        {1000 * MS, 2, 30, 4}, {1000 * MS, 3, 30, 2},
    };
    uint64_t freed = 0;
    uint64_t n = ps4_texcache_select(tie, 4, 120, &p, 0, now, 4, &freed);
    check(n == 1 && freed == 30 && tie[0].id == 4,
          "LRU tie uses sequence and ID, stopping at low water");
    unsigned seen = 0;
    for (unsigned i = 0; i < 4; ++i) {
        if (tie[i].id == 1) seen |= 1;
        if (tie[i].id == 9) seen |= 2;
        if (tie[i].id == 4) seen |= 4;
        if (tie[i].id == 2) seen |= 8;
    }
    check(seen == 15, "partition and sort preserve all caller handles");

    ps4_texcache_item ages[] = {
        {now - p.keep_ns, 5, 30, 1}, {now - p.keep_ns + 1, 5, 30, 2},
        {now - p.keep_ns, 6, 30, 3}, {now + 1, 5, 30, 4},
    };
    n = ps4_texcache_select(ages, 4, 120, &p, 0, now, 5, &freed);
    check(n == 1 && freed == 30 && ages[0].id == 1,
          "only completed use at the exact age boundary is selected");

    ps4_texcache_item empty[1] = {};
    freed = 123;
    n = ps4_texcache_select(empty, 0, 101, &p, 0, now, 5, &freed);
    check(n == 0 && freed == 0, "empty candidate list is safe");

    ps4_gpumem_sample sample = {};
    sample.device = 300;
    sample.nocopy_sum = 200;
    sample.nocopy_distinct = 80;
    check(ps4_gpumem_charged(&sample) == 180,
          "memory accounting counts overlapping no-copy windows once");
    sample.device = 100;
    check(ps4_gpumem_charged(&sample) == 80, "accounting avoids subtraction underflow");
}

int main() {
    test_policy_init();
    test_select();
    test_boundaries();
    test_cache_pressure();
    puts(g_fail ? "mac_membudget: FAIL" : "mac_membudget: PASS");
    return g_fail;
}
"""


@unittest.skipUnless(sys.platform == "darwin", "Mac-only policy test")
class MacMemoryBudget(unittest.TestCase):
    def test_vendored_sources_are_unchanged(self):
        for name, digest in EXPECTED.items():
            with self.subTest(name=name):
                self.assertEqual(hashlib.sha256((VENDOR / name).read_bytes()).hexdigest(), digest)

    @unittest.skipUnless(shutil.which("xcrun"), "requires Xcode command-line tools")
    def test_c_and_cpp_policy_with_sanitizers(self):
        def run(*args, **kwargs):
            result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                                    timeout=60, **kwargs)
            self.assertEqual(result.returncode, 0,
                             f"command failed: {args!r}\n{result.stdout}\n{result.stderr}")
            return result

        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            harness = temp / "policy_test.cpp"
            harness.write_text(HARNESS)
            flags = ("-Wall", "-Wextra", "-Werror", "-O1", "-g", "-fsanitize=address,undefined",
                     "-fno-omit-frame-pointer", "-I", str(VENDOR), "-I", str(VENDOR.parent.parent))
            run("xcrun", "--sdk", "macosx", "clang", "-std=c11", *flags,
                "-c", str(VENDOR / "ps4_gnm_membudget.c"), "-o", str(temp / "policy.o"))
            run("xcrun", "--sdk", "macosx", "clang++", "-std=c++17", *flags,
                str(harness), str(temp / "policy.o"), "-o", str(temp / "policy_test"))
            env = dict(os.environ, ASAN_OPTIONS="detect_leaks=0")
            result = run(str(temp / "policy_test"), env=env)
            self.assertIn("mac_membudget: PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
