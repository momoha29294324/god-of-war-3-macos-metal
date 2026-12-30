import pathlib
import subprocess
import tempfile
import unittest


class BattleCalibration(unittest.TestCase):
    def test_c1_requires_success_and_exact_order_and_cannot_drive_game(self):
        ios=pathlib.Path(__file__).resolve().parents[1]/"packaging/ios"
        data=r'''
#include "BattleCalibration.h"
#include <assert.h>
int main(void) {
    G3BattleC1 s={.intro=1412,.skip=1957};
    assert(!g3C1Candidate(&s,1900,1200000));
    assert(!g3C1Candidate(&s,1974,999999));
    assert(g3C1Candidate(&s,1974,1200000));
    assert(!g3C1Candidate(&s,2700,1300000));
    s.transfer=1973;
    g3C1Record(&s,(G3BattleC1Flight){.volumeFlip=1965},8,true);
    g3C1Record(&s,(G3BattleC1Flight){.volumeFlip=1965},8,false);
    g3C1Record(&s,(G3BattleC1Flight){.d2Flip=1979},11,false);
    assert(!g3C1Verified(&s)); // no successful feedback on D2 flight
    g3C1Record(&s,(G3BattleC1Flight){.d2Flip=1980},12,true);
    assert(!g3C1Verified(&s)); // different flight cannot prove committed draw
    g3C1Record(&s,(G3BattleC1Flight){.d2Flip=1979},11,true);
    assert(g3C1Verified(&s));
    s.intro=0; assert(!g3C1Verified(&s)); s.intro=1412;
    s.transfer=1964; assert(!g3C1Verified(&s)); s.transfer=1973;
    s.d2Flip=2095; assert(!g3C1Verified(&s)); s.d2Flip=1979;
    s.volumeGPU=0; assert(!g3C1Verified(&s));
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe=pathlib.Path(tmp)/"c1"
            subprocess.run(["cc","-std=c11","-Wall","-Wextra","-Werror","-I",ios,"-x","c","-","-o",exe],
                           input=data,text=True,check=True)
            subprocess.run([exe],check=True)
        source=(ios/"FirstBattleReplay.c").read_text()
        self.assertIn("g3BattleSubmit(&battle,bytes);",source)
        self.assertNotIn("battle.anchor=c1",source)
