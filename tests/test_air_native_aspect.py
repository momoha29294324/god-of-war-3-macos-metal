import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging"/"ios"))
from air_wide_preflight import geometry

class NativeAspect(unittest.TestCase):
    def test_vertical_and_horizontal_are_not_the_same_scale(self):
        base=1280/720
        for size,axis,ratio in [((1280,960),"vert-plus",4/3),((1680,720),"hor-plus",21/16)]:
            w,h=size
            selected,f=geometry(w,h)
            self.assertEqual(selected,axis)
            horizontal=f
            vertical=f*base/(w/h)
            self.assertTrue(math.isclose(horizontal,ratio if axis=="hor-plus" else 1))
            self.assertTrue(math.isclose(vertical,ratio if axis=="vert-plus" else 1))
        with self.assertRaises(ValueError):geometry(1280,720)
        with self.assertRaises(ValueError):geometry(1680,960)
        with self.assertRaises(ValueError):geometry(1024,768)

if __name__=="__main__":
    unittest.main()
