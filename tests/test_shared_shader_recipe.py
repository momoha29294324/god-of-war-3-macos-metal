"""Synthetic invalidation and order checks. No game program, GPU, or shipping claim."""
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'packaging/ios'))
from shader_recipe import TRIPLES,entry_key,key,linked_key,recipe

class Recipes(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        for n in ('supplement.py','shaders.py','vertex_fetch.py','shader_layout.py','metal','metallib','spirv-cross','SDK.json','first.air','second.air'):
            (self.root/n).write_bytes(('fixture:'+n).encode())
    def recipe(self,sdk='macosx',stage='supplement',flag=None):
        opts=['-target',TRIPLES[sdk],'-std=metal4.0','-fno-fast-math', '-c']
        if flag:opts.append(flag)
        return recipe(self.root,sdk,stage,opts,{n:self.root/n for n in ('metal','metallib','spirv-cross')},self.root/'SDK.json')
    def closure(self,r):
        a=entry_key(r,'first',{'MSL':b'neutral A'},{'clip':False})
        b=entry_key(r,'second',{'MSL':b'neutral B'},{'clip':True})
        return [('first',a,self.root/'first.air'),('second',b,self.root/'second.air')]
    def test_generator_mutation_propagates_to_entry_and_link(self):
        before=self.recipe(); closure=self.closure(before)
        old=linked_key(before,closure,b'metadata')
        self.assertEqual(key(before),key(self.recipe()))
        (self.root/'vertex_fetch.py').write_text('# changed precise-fetch producer')
        after=self.recipe(); new=self.closure(after)
        self.assertNotEqual(key(before),key(after)); self.assertNotEqual(closure[0][1],new[0][1])
        self.assertNotEqual(old,linked_key(after,new,b'metadata'))
        (self.root/'shader_layout.py').write_text('# changed layout validator')
        self.assertNotEqual(key(after),key(self.recipe()))
    def test_sdk_options_tools_and_msl_are_independent_operands(self):
        r=self.recipe()
        self.assertNotEqual(key(r),key(self.recipe('iphoneos')))
        self.assertNotEqual(key(r),key(self.recipe(flag='-gline-tables-only')))
        (self.root/'metal').write_text('different compiler'); self.assertNotEqual(key(r),key(self.recipe()))
        self.assertNotEqual(entry_key(r,'first',{'MSL':b'a'},{}),entry_key(r,'first',{'MSL':b'b'},{}))
    def test_actual_member_order_content_metadata_and_required_inputs(self):
        r=self.recipe(); seq=self.closure(r); a=linked_key(r,seq,b'layout')
        self.assertNotEqual(a,linked_key(r,seq[::-1],b'layout'))
        self.assertNotEqual(a,linked_key(r,seq,b'changed layout'))
        (self.root/'first.air').write_bytes(b'new artifact')
        self.assertNotEqual(a,linked_key(r,seq,b'layout'))
        with self.assertRaises(ValueError): linked_key(r,seq+seq,b'layout')
        with self.assertRaises(ValueError): self.recipe(flag='-ffast-math')
        (self.root/'vertex_fetch.py').unlink()
        with self.assertRaises(FileNotFoundError): self.recipe()

if __name__=='__main__':unittest.main()
