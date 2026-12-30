import importlib.util
from collections import Counter
from pathlib import Path
import tempfile
import subprocess
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("preflight",ROOT/"packaging/ios/internal_profile_preflight.py")
P=importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
XML=ROOT/"patches/God_of_War_III_Remastered.xml"

class InternalProfile(unittest.TestCase):
    def test_authored_full_half_and_retained_arena(self):
        node=next(x for x in P.derive(XML).getroot().iter("Metadata") if x.get("Name")==P.CANDIDATE)
        self.assertEqual(Counter(int.from_bytes(bytes.fromhex(x.get("Value")),"little")
                                 for x in node.iter("Line")),Counter({960:5,540:7,480:1,270:1,0x90000000:1}))

    def test_unreviewed_operand_or_missing_signature_rejects(self):
        for attr,value in [("Value","abcd"),("Pattern",None)]:
            with self.subTest(attr=attr), tempfile.TemporaryDirectory() as tmp:
                tree=P.ET.parse(XML)
                node=next(x for x in tree.getroot().iter("Metadata") if x.get("Name")==P.TEMPLATE)
                line=next(node.iter("Line"))
                if value is None: del line.attrib[attr]
                else: line.set(attr,value)
                dest=Path(tmp)/"case.xml"
                tree.write(dest)
                with self.assertRaises(ValueError): P.derive(dest)


    def test_dual_color_padded_source_is_narrow_and_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe=Path(tmp)/"dual"
            subprocess.run(["cc","-std=c11","-Wall","-Wextra","-Werror","-I",str(ROOT/"packaging/ios"),"-x","c","-","-o",str(exe)],check=True,text=True,input=r"""
#include "DualColorLayout.h"
#include <assert.h>
int main(void) {
    assert(g3DualColorBytes(1280,720,1280,false)==1280*768*8);
    assert(g3DualColorBytes(960,540,1024,true)==4718592);
    assert(!g3DualColorBytes(960,540,1024,false));
    assert(!g3DualColorBytes(960,540,960,true));
    assert(!g3DualColorBytes(960,540,2048,true));
    assert(!g3DualColorBytes(960,541,1024,true));
    assert(!g3DualColorBytes(4097,720,4097,true));
    assert(!g3DualColorBytes(1,0,1,true));
}
""")
            subprocess.run([exe],check=True)
