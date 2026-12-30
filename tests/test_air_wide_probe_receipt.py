from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging/ios"))
from air_wide_probe_run import receipt

class Recovery(unittest.TestCase):
    def test_receipt(self):
        log=("air-wide-registration width=1560 height=720 pitch=1664 slots=3 span=5111808 render=0\n"
             "air-wide-final draws=0 flips=0 targets=0 result=Air wide registration accepted; no dispatch")
        self.assertTrue(receipt(0,log,1560,True)["registered"])
        for status,case,width,ok in [(5,log,1560,True),(0,log,1440,True),(0,log,1560,False),
          (0,log.replace("draws=0","draws=1"),1560,True),(0,log.replace("pitch=1664","pitch=1536"),1560,True),
          (0,log+"\n"+log,1560,True)]:
            self.assertFalse(receipt(status,case,width,ok)["registered"])
