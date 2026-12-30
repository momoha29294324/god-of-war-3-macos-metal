import re
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SCREEN=(ROOT/"packaging/ios/Screen.m").read_text()
BUILDER=(ROOT/"packaging/ios/air_fit43_link.py").read_text()

class AirWide1680Adapter(unittest.TestCase):
    def test_adapter_exposes_only_stock_allocation_callbacks(self):
        section=SCREEN.split("- (G3Display)airWide1680MetadataDisplay {",1)[1].split(
            "- (BOOL)airWide1680AllocationProof",1)[0]
        self.assertIn(".width=1680,.height=720",section)
        self.assertIn(".resize=resizeOutput,.targets=registerTargets",section)
        self.assertNotRegex(section,r"\.(flush|dma|query)=")
        self.assertIn("#if G3_AIR_WIDE_1680_FIRST_DRAW\n        .drawGuest=airWide1680Draw,\n#endif",section)
        self.assertIn("#if G3_AIR_NATIVE_REGISTERED_FLIP\n        .flip=flip,\n#endif",section)
        self.assertIn("#if G3_AIR_WIDE_1680_STOCK_SIGNAL || G3_AIR_NATIVE_43_STOCK_SIGNAL\n        .release=releaseGuest,\n#endif",section)

    def test_allocates_before_stock_publication(self):
        stock=SCREEN.split("static int registerTargets(",1)[1].split("// The bootstrap rectangle",1)[0]
        self.assertLess(stock.index("if (!pending[i]) return 0"),stock.index("_targets[first+i] = pending[i]"))
        self.assertNotIn("a->pitch",stock)
        proof=SCREEN.split("- (BOOL)airWide1680AllocationProof {",1)[1].split("#endif",1)[0]
        self.assertLess(proof.index("&invalid"),proof.index("&exact"))
        self.assertNotRegex(proof,r"\b(?:drawGuest|flip|release|flush|query)\s*\(")
        self.assertIn("t==_targets[j]",proof)

    def test_standalone_fixture_has_no_fallthrough(self):
        self.assertIn('strcmp(allocation,"exclusive-resource-allocation-no-guest")',BUILDER)
        self.assertRegex(BUILDER,re.compile(r"airWide1680AllocationProof\];.+?return allocated \? 0 : 6;",re.S))

if __name__=="__main__":
    unittest.main()
