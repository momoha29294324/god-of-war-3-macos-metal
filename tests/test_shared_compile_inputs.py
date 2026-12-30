"""Small compiler fixtures only. No game, Metal submission or product build."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'packaging/ios'))
import compiler_deps
from native import compiler, renderer_sources

class Inputs(unittest.TestCase):
    def test_invalid_receipt_or_escaped_name(self):
        self.assertEqual(compiler_deps.dependencies('obj: /tmp/a\\ b.inc /tmp/$$name.h'), ['/tmp/$name.h','/tmp/a b.inc'])
        for malformed in ('obj:','other: a'):
            with self.assertRaises(ValueError): compiler_deps.dependencies(malformed)

    @unittest.skipUnless(sys.platform=='darwin' and shutil.which('xcrun'), 'requires both Apple SDKs')
    def test_two_sdk_nested_generator_and_option_invalidation(self):
        with tempfile.TemporaryDirectory(prefix='g3 build inputs ') as folder:
            d=Path(folder)
            nested=d/'third party.inc'; nested.write_text('#define G3_NESTED 3\n')
            header=d/'dispatch.inc'; header.write_text('#include "third party.inc"\n')
            src=d/'probe.c'; src.write_text('#include "dispatch.inc"\nint g3_probe(void){return G3_NESTED+G3_OPTION;}\n')
            gen=d/'producer.py'; gen.write_text('# revision 1')
            originals=subprocess.run
            for sdk in ('macosx','iphoneos'):
                f=[*compiler(sdk),'-DG3_OPTION=1']; target=d/(sdk+'.o')
                stamp=target.with_suffix('.inputs.json')
                compiler_deps.compiler_version(f[0])
                with mock.patch.object(compiler_deps.subprocess,'run',wraps=originals) as calls:
                    compiler_deps.compile_object(f,src,target,[gen]); self.assertEqual(calls.call_count,1)
                    first=target.read_bytes()
                    compiler_deps.compile_object(f,src,target,[gen]); self.assertEqual(calls.call_count,1)
                    saved=json.loads(stamp.read_text())
                    self.assertIn(str(nested),saved['dependencies'])
                    self.assertIn(str(gen),saved['inputs']['files'])
                    before=nested.stat(); nested.write_text('#define G3_NESTED 4\n')
                    os.utime(nested,ns=(before.st_atime_ns,before.st_mtime_ns))
                    compiler_deps.compile_object(f,src,target,[gen]); self.assertEqual(calls.call_count,2)
                    self.assertNotEqual(first,target.read_bytes())
                    gen.write_text(gen.read_text()+'\n# next')
                    compiler_deps.compile_object(f,src,target,[gen]); self.assertEqual(calls.call_count,3)
                    f[-1]='-DG3_OPTION=2'; compiler_deps.compile_object(f,src,target,[gen]); self.assertEqual(calls.call_count,4)
                    nested.unlink()
                    with self.assertRaises(subprocess.CalledProcessError): compiler_deps.compile_object(f,src,target,[gen])
                    nested.write_text('#define G3_NESTED 3\n')

    def test_play_and_boot_use_the_same_production_core(self):
        for script in ('play.py','build.py'):
            s=(ROOT/'packaging/ios'/script).read_text()
            self.assertIn('renderer_sources()',s); self.assertIn('renderer_objects(sdk',s)
        self.assertEqual(sum(p.name=='Screen.m' for p in renderer_sources()),1)

if __name__=='__main__': unittest.main()
