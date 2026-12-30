import sys
from pathlib import Path
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging/ios"))
from air_wide_aot_objects import key_for_source,reusable
class Recovery(unittest.TestCase):
    def test_exact_only(self):
        p=dict(toolchain="a",source_pins={"recomp.c":"s"},object_pins={"recomp.o":"o"})
        self.assertEqual(reusable(p,"recomp.c","s","a"),"o")
        self.assertIsNone(reusable(p,"recomp.c","t","a"))
        self.assertIsNone(reusable(p,"recomp.c","s","b"))
    def test_header_change(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);p=d/"header.h";p.write_text("one")
            a=key_for_source([d],["flags"]);p.write_text("two")
            self.assertNotEqual(a,key_for_source([d],["flags"]))
