import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging"/"ios"))
from air_native_gaia_run import deadline_status

class NativeGaiaDeadlines(unittest.TestCase):
    def test_pre_ready_and_original(self):
        self.assertIsNone(deadline_status(209,0,None,True))
        self.assertEqual(deadline_status(210,0,None,True),"pre_ready_timeout")
        self.assertEqual(deadline_status(240,0,None,False),"timeout")
    def test_real_ready_keeps_actual_240_but_no_more(self):
        self.assertIsNone(deadline_status(448,0,209,True))
        self.assertEqual(deadline_status(449,0,209,True),"post_ready_timeout")
        self.assertEqual(deadline_status(451,0,300,True),"post_ready_timeout")
