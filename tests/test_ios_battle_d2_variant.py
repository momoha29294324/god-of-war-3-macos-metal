import pathlib
import subprocess
import tempfile
import unittest

IOS = pathlib.Path(__file__).resolve().parents[1] / "packaging/ios"

class CompactD2(unittest.TestCase):
    def test_exact_draw_predicate_and_reject_shapes(self):
        src = r'''
#include "BattleD2Variant.h"
#include <assert.h>
int main(void) {
  uint64_t v=0x3ea8243d8634f5c0ULL,p=0x3ea8243dc299f63dULL;
  assert(g3D2Eligible(true,v,p,1280,720,2,0x28e28,0x22,15));
  assert(!g3D2Eligible(false,v,p,1280,720,2,0x28e28,0x22,15));
  assert(!g3D2Eligible(true,v+1,p,1280,720,2,0x28e28,0x22,15));
  assert(!g3D2Eligible(true,v,p+1,1280,720,2,0x28e28,0x22,15));
  assert(!g3D2Eligible(true,v,p,1280,720,1,0x28e28,0x22,15));
  assert(!g3D2Eligible(true,v,p,1280,720,2,0x28e28,0x26,15));
  assert(!g3D2Eligible(true,v,p,1280,720,2,0x28e28,0x22,255));
  assert(g3D2PlainGuestTexture(9,0));
  assert(g3D2PlainGuestTexture(13,0));
  assert(!g3D2PlainGuestTexture(13,1));
  assert(!g3D2PlainGuestTexture(11,0));
  assert(!g3D2PlainGuestTexture(10,0));
  assert(!g3D2PlainGuestTexture(0,0));
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            binary = pathlib.Path(tmp)/"selection"
            subprocess.run(["cc","-std=c11","-Wall","-Wextra","-Werror","-I",IOS,"-x","c","-","-o",binary],
                           input=src,text=True,check=True)
            subprocess.run([binary],check=True)

    def test_actual_contract_has_fragment_stage_and_material_type_checks(self):
        screen = (IOS/"Screen.m").read_text()
        geometry = (IOS/"Geometry.inc").read_text()
        self.assertIn("openingD2.functionType==MTLFunctionTypeFragment",screen)
        self.assertIn("texture.textureType==MTLTextureType2D && texture.sampleCount==1",geometry)
        self.assertIn(".variant=variantIndex|(fragmentVariant<<8)",geometry)
