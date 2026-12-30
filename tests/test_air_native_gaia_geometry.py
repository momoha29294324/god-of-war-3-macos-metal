import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging"/"ios"))
from air_native_gaia_geometry import compare

class NativeGeometry(unittest.TestCase):
    def landmarks(self,mode,scale=1):
        dx,dy=(200,0) if mode=="horplus" else (0,120)
        coords=((100,160),(600,180),(180,520),(800,590),(300,280),(900,300))
        return [dict(name=str(i),reference=[x,y],
                     candidate=[640+((x+.5)*1.25-.5-640)*scale+dx,
                                360+((y-96+.5)*1.25-.5-360)*scale+dy])
                for i,(x,y) in enumerate(coords)]
    def test_native_camera(self):
        for mode,edges in (("horplus",[[100,300],[1580,300]]),("vertplus",[[640,60],[640,900]])):
            edge=[dict(name=f"edge{i}",candidate=p) for i,p in enumerate(edges)]
            self.assertTrue(compare(mode,self.landmarks(mode),edge)["geometry_candidate"])
            self.assertFalse(compare(mode,self.landmarks(mode,0.96),edge)["geometry_candidate"])
            self.assertFalse(compare(mode,self.landmarks(mode),edge[:1])["geometry_candidate"])
    def test_crop_and_duplicate_do_not_supply_proof(self):
        pairs=self.landmarks("horplus")
        with self.assertRaises(ValueError):compare("horplus",pairs,[dict(name="middle",candidate=[300,300])])
        with self.assertRaises(ValueError):compare("horplus",pairs+[pairs[0]],[])
