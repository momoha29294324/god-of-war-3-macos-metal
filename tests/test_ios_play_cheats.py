# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the Play AOT edits without a game image or generated sources."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

IOS = Path(__file__).resolve().parents[1] / "packaging/ios"
sys.path.insert(0, str(IOS))
import play_cheats


class PlayCheats(unittest.TestCase):
    def test_reject_unqualified_functions_and_units(self):
        site, _ = play_cheats.edit("Health")
        body = "void f_11(BbCpu *c) {\n" + site + "\n}"
        digest = hashlib.sha256(body.encode()).hexdigest()
        for source in ("", body + body, body.replace("r[13]", "r[12]")):
            with self.assertRaises(ValueError):
                play_cheats.bind_site(source, "11", digest, "Health")
        for source in (body.replace(site, ""), body.replace(site, site + site)):
            with self.assertRaises(ValueError):
                play_cheats.bind_site(source, "11", hashlib.sha256(source.encode()).hexdigest(), "Health")
        units = list(map(Path, play_cheats.SITES))
        for sources in (units[:-1], units + units[:1]):
            with self.assertRaises(ValueError):
                play_cheats.bind_sources(sources, None)

    def test_switches_and_guest_values(self):
        cheats = [name for sites in play_cheats.SITES.values() for _, _, name in sites]
        self.assertCountEqual(cheats, ["Health", "Magic", "Item", "Rage", "Rage", "Orbs", "VeryHard", "Jumps"])
        source = FIXTURE
        for name in sorted(set(cheats)):
            site, _ = play_cheats.edit(name)
            # Bind inside a stand-in function and leave the same store outside it alone.
            body = "void f_11(BbCpu *c) {\n" + site + "\n}"
            bound = play_cheats.bind_site(body + site, "11", hashlib.sha256(body.encode()).hexdigest(), name)
            self.assertTrue(bound.endswith("\n}" + site))
            edit = bound.split("\n", 1)[1].split("\n}", 1)[0]
            source = source.replace("@" + name + "@", edit)
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "cheats"
            subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Werror", "-I", IOS,
                            "-x", "c", "-", "-o", binary], input=source, text=True, check=True)
            subprocess.run([binary], check=True)


FIXTURE = r"""
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "PlayCheats.h"
_Atomic unsigned g3PlayCheats;
typedef union { float f[8]; } BbVec;
static uint64_t r[16];
static BbVec vr[2];
static unsigned char memory[0x500];
static uint64_t rc_ld(unsigned address, int n) {
    uint64_t v=0;
    memcpy(&v,memory+address,n);
    return v;
}
static BbVec rc_vld(unsigned address, int n) {
    BbVec v={0};
    memcpy(&v,memory+address,n);
    return v;
}
static void rc_vst(unsigned address, int n, BbVec v) { memcpy(memory+address,&v,n); }
#define rc_vset(dst,v,width,zero) (*(dst)=(v))

static void check(unsigned mask, int enemy) {
    #define active(name) (mask & (1u << G3Cheat##name))
    memory[0x298]=enemy;
    vr[0].f[0]=11;
    vr[1].f[0]=73;
    rc_vst(0x1d0,4,(BbVec){.f={127}});
    @Health@
    assert(rc_vld(0x1cc,4).f[0]==(active(Health) && !enemy ? 127 : 11));
    vr[0].f[0]=12;
    @Magic@
    assert(rc_vld(0x1d0,4).f[0]==(active(Magic) ? 73 : 12));
    vr[0].f[0]=13;
    vr[1].f[0]=46;
    @Item@
    assert(rc_vld(0x1d4,4).f[0]==(active(Item) ? 46 : 13));
    vr[0].f[0]=14;
    @Rage@
    @Orbs@
    assert(rc_vld(0x1d8,4).f[0]==(active(Rage) ? 100 : 46));
    assert(rc_vld(0x1e8,4).f[0]==(active(Orbs) ? 999999 : 14));
    assert(vr[0].f[0]==14 && vr[1].f[0]==46);
    memory[0x4ac]=0x85;
    {
        @Jumps@
        assert((a & b)==(active(Jumps) && !enemy ? 0 : 4));
        assert(memory[0x4ac]==0x85);
    }
    for (unsigned flags=3;flags<=11;flags+=8) {
        r[1]=flags;
        @VeryHard@
        assert((a & b)==(active(VeryHard) || flags==11 ? 8 : 0));
        assert(r[1]==flags);
    }
    #undef active
}

int main(void) {
    check(0,0);
    for (unsigned i=0;i<G3CheatCount;++i) {
        g3SetCheat(i,true);
        check(1u<<i,0);
        g3SetCheat(i,false);
    }
    check(0,0);
    for (unsigned i=0;i<G3CheatCount;++i) g3SetCheat(i,true);
    check((1u<<G3CheatCount)-1,0);
    check((1u<<G3CheatCount)-1,1);
    g3DisableCheats();
    check(0,0);
}
"""
