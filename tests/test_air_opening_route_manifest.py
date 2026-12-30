import sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging/ios"))
from air_opening_route_manifest import derive,AMBIENT,HORSE

class Route(unittest.TestCase):
    def setUp(self):
        self.r=dict(seen_dodge_tutorial=True,stock_source_verified=True,sea_horse_anchor_line=4)
        self.s={HORSE:100,AMBIENT:88}
        self.t="\n".join(["DIAG ROMFS lookup /"+HORSE+": found","DIAG ROMFS read R_POSHORSE00.WAD offset=0 result=4 logical=100","checkpoint","DIAG ROMFS lookup /"+AMBIENT+": found","DIAG ROMFS read "+AMBIENT+" offset=0 result=4 logical=88"])

    def test_qualified(self):
        self.assertEqual(set(derive(self.t,self.s,[HORSE],self.r)),{AMBIENT})

    def test_lookup_does_not_count(self):
        for trace,receipt in [(self.t.rsplit("\n",1)[0],self.r),(self.t,self.r|{"seen_dodge_tutorial":False}),
                              (self.t,self.r|{"sea_horse_anchor_line":6}),(self.t.replace("logical=88","logical=89"),self.r)]:
            with self.assertRaises(ValueError):
                derive(trace,self.s,[],receipt)

    def test_trace_overflow_rejected(self):
        with self.assertRaises(ValueError):
            derive(self.t+"\nDIAG ROMFS route trace overflow",self.s,[],self.r)

    def test_ambiguous_basename_rejected(self):
        other=HORSE.replace("/WAD/PS4_LE/","/OTHER/")
        trace="DIAG ROMFS lookup /"+other+": found\n"+self.t
        with self.assertRaises(ValueError):
            derive(trace,self.s|{other:100},[],self.r)
