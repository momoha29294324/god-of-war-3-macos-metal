from dataclasses import replace
import unittest
from tools.wide_air_recovery import Range, SPAN, registered_slots, first_rectangle

class Recovery(unittest.TestCase):
    def setUp(self):
        self.r=[Range(v,v+SPAN,p,p,p+SPAN,3)
                for v,p in [(0x1000000,0),(0x2000000,0x1000000),(0x3000000,0x2000000)]]
        self.k=dict(address=self.r[0].base,physical=0,width=1560,height=720,pitch=1664,
          rows=768,tile=10,vs=0x2bde139b2d7fe5be,ps=0x2bde139bde4ef56e,
          primitive=17,vertices=3,indexed=False,instances=1,samples=1,color_mask=15,
          db_control=0x772,db_clear=3,db_bound=False,generation_before=6,generation_after=6,
          fragment_sha256="374708fff7719dd5979ec875d56cd2286f6d3cf7ec317a3b25632aab28ec37bb")

    def test_correct(self):
        self.assertTrue(first_rectangle(self.r,**self.k))

    def test_backing(self):
        for patch in (dict(physical=0,block_base=0),dict(end=self.r[1].end-1),dict(gpu_access=1)):
            self.assertFalse(registered_slots(1560,720,1664,[self.r[0],replace(self.r[1],**patch),self.r[2]]))

    def test_no_alias_or_other_packet(self):
        for patch in (dict(address=self.r[1].base),dict(physical=1),dict(tile=14),
                      dict(db_bound=True),dict(samples=2),dict(generation_after=8),
                      dict(fragment_sha256=""),dict(width=1440,pitch=1536)):
            self.assertFalse(first_rectangle(self.r,**(self.k|patch)))
