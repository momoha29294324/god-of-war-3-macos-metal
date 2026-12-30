import pathlib
import subprocess
import tempfile
import unittest


class CombatPhaseStats(unittest.TestCase):
    def test_accounting_default_off_cap_and_collision(self):
        ios=pathlib.Path(__file__).resolve().parents[1]/"packaging/ios"
        source=r'''
#define G3_PHASE_TEST 1
#define clock_gettime_nsec_np fixture_clock
#include "PerfPhases.h"
#include <assert.h>
_Atomic bool g3PhaseEnabled;
_Thread_local G3PhaseJob g3PhaseJob;
static unsigned calls;
uint64_t fixture_clock(clockid_t clock) { (void)clock; return ++calls; }
int main(void) {
    g3PhaseJob=(G3PhaseJob){.active=true,.sampled=true};
    G3_PHASE_COUNT(GPDraws,1);
    { G3_PHASE_SCOPE(scope,GTLayout); }
    assert(calls==0 && g3PhaseJob.metrics[GPDraws]==0);
    g3PhaseEnabled=true;
    G3_PHASE_COUNT(GPDraws,3);
    for (unsigned i=0;i<4096;i++) { G3_PHASE_SCOPE(scope,GTLayout); }
    assert(calls==2*G3PhaseTimersPerKind);
    assert(g3PhaseJob.metrics[GPDraws]==3 && g3PhaseJob.timed[GTLayout]==24 && g3PhaseJob.cpu[GTLayout]==24);
    assert(g3PhaseJob.timed[GTBind]==0);
    G3PhaseMaterial id={.words={1,2,3,4,5,6,7,8},.generation=12,.set=true,.tracked=true};
    uint32_t other[]={1,2,3,4,5,6,7,8};
    assert(g3PhaseMaterialExact(&id,other,12));
    assert(!g3PhaseMaterialExact(&id,other,14)); // remapping generation changed
    assert(!g3PhaseMaterialExact(&id,other,0));
    uint32_t first=g3PhaseMaterialIndex(other,12);
    do { ++other[7]; } while (g3PhaseMaterialIndex(other,12)!=first);
    assert(!g3PhaseMaterialExact(&id,other,12)); // same slot, unequal descriptor
    assert(!g3PhaseFreshWindow(0) && !g3PhaseFreshWindow(59));
    assert(g3PhaseFreshWindow(60)==60 && !g3PhaseFreshWindow(61) && g3PhaseFreshWindow(120)==120);
    return 0;
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            binary=pathlib.Path(tmp)/"phase"
            subprocess.run(["cc","-std=c11","-Wall","-Wextra","-Werror","-I",ios,
                            "-x","c","-","-o",binary],input=source,text=True,check=True)
            subprocess.run([binary],check=True)

    def test_capture_attached_only_after_successful_new_game_output(self):
        ios=pathlib.Path(__file__).resolve().parents[1]/"packaging/ios"
        screen=(ios/"Screen.m").read_text()
        i=screen.index("BOOL rendered=g3TakeRenderedSlot")
        j=screen.index("g3FirstBattleDidFlip",i)
        self.assertIn("if (rendered) {",screen[i:j])
        self.assertIn("g3PhaseRendered();",screen[i:j])
        replay=(ios/"MetalReplay.m").read_text()
        self.assertIn("g3PhaseEvicted();",replay)
        # ea207f9 decoupled the cache budget from the number of in-flight jobs.
        self.assertIn('const char *cacheLimit=options.textureMB;',replay)
        self.assertIn('if (!cacheLimit && budget<G3ReplayLargeBudget) cacheLimit="192";',replay)
        self.assertNotIn("_materialImages",screen)
        vendor=ios/"third_party/ps4-native-mac"
        expected=b"".join((vendor/"ps4_gnm_membudget.c").read_bytes().splitlines(keepends=True)[13:150])
        self.assertTrue((vendor/"gpu_cache_policy.inc").read_bytes().endswith(expected))
