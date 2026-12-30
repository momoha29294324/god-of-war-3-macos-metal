"""Source-level parity for stock and separately linked blank encoding."""
from pathlib import Path
import re
import unittest

source=(Path(__file__).resolve().parents[1]/"packaging/ios/Screen.m").read_text()
def block(start,end):
    return source.split(start,1)[1].split(end,1)[0]

class BlankParity(unittest.TestCase):
    def test_stock_encoder_exact(self):
        b=block("static BOOL encodeVideoOutBlank(", "- (G3FlipResult)scanout:")
        b=b.split("{",1)[1].rsplit("}",1)[0]
        expected="""
            MTL4RenderPassDescriptor *pass = [MTL4RenderPassDescriptor new];
            pass.colorAttachments[0].texture = output;
            pass.colorAttachments[0].loadAction = MTLLoadActionClear;
            pass.colorAttachments[0].storeAction = MTLStoreActionStore;
            id<MTL4RenderCommandEncoder> clear = [commands renderCommandEncoderWithDescriptor:pass];
            if (!clear) return NO;
            orderedRender(clear);
            [clear endEncoding];
            return YES;
        """
        self.assertEqual(re.sub(r"\s","",b),re.sub(r"\s","",expected))

    def test_shared_encoder_keeps_production_cleanup_and_order(self):
        b=block("- (G3FlipResult)scanout:", "static G3FlipResult flip(")
        self.assertIn("if (!encodeVideoOutBlank(commands,output)) { [commands endCommandBuffer]; return G3_FLIP_FAILED; }",b)
        self.assertLess(b.index("encodeVideoOutBlank"),b.index("[self submit:"))
        self.assertLess(b.index("[self submit:"),b.index("g3_host_frame(output,rendered)"))

    def test_offscreen_no_callbacks_or_guest_state(self):
        b=block("- (BOOL)airWideBlankProof:", "- (G3Display)airWideOffscreenDisplay")
        for forbidden in ("g3_host_frame","gow3_ios_",".flip","publishOn","_targets[","_renderedSlots"):
            self.assertNotIn(forbidden,b)
        self.assertLess(b.index("encodeVideoOutBlank"),b.index("[self submit:"))
        self.assertLess(b.index("[self submit:"),b.rindex("[self readTexture:"))
        self.assertIn("equal==count && !unchanged",b)
