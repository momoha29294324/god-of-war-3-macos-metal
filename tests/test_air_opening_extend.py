import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging/ios"))
import compact
from air_opening_extend import extend
from air_opening_route_manifest import AMBIENT,HORSE

@unittest.skipUnless(os.getenv("GOW3_TOUCHNX") and sys.platform=="darwin","needs local packer and Apple compression")
class Roundtrip(unittest.TestCase):
    def test_chinese_opening(self):
        import hashlib
        tn=Path(os.environ["GOW3_TOUCHNX"])
        sys.path.insert(0,str(tn))
        from tools import dmromfs
        with tempfile.TemporaryDirectory() as path:
            d=Path(path)
            root="romfs/EXEC/WAD/PS4_LE/"
            start={root+"REGION.TXT":b"BCAS25003 \r\n",
                   root+"LANGS_BCAS25003.TXT":b"1 en ENGLISH\r\n10 zh CHINESE\r\n",
                   root+"R_LANG_EN.WAD":b"e"*200000}
            expected=start|{root+"R_LANG_ZH.WAD":b"z"*700000}
            for name,files in (("raw",start),("full",expected|{root+"OTHER.WAD":b"unrelated"})):
                Path(dmromfs.write(compact.rows(files),str(d/name),lambda k,f:f.write(files[k]))).rename(d/name)
            compact.pack(d/"raw",d/"base",d/"work",tn)
            with self.assertRaisesRegex(ValueError,"Extended opening missing"):
                extend(d/"base",d/"full",None,None,d/"short",tn,chinese=True,require_extended=True)
            self.assertFalse((d/"short").exists())
            result=extend(d/"base",d/"full",None,None,d/"out",tn,chinese=True)
            self.assertEqual(result["member_digests"],{k:hashlib.sha256(v).hexdigest() for k,v in expected.items()})
            with self.assertRaisesRegex(ValueError,"already includes"):
                extend(d/"out",d/"full",None,None,d/"duplicate",tn,chinese=True)
            with self.assertRaisesRegex(ValueError,"Missing Chinese"):
                extend(d/"base",d/"raw",None,None,d/"missing",tn,chinese=True)
            later={root+"POS225.WAD":b"level",root+"R_POSHORSE20.WAD":b"horse",
                   "romfs/EXEC/CINEMATICS/PSDNINT.BSF":b"cinematic"}
            expanded=start|later
            Path(dmromfs.write(compact.rows(expanded),str(d/"long"),lambda k,f:f.write(expanded[k]))).rename(d/"long")
            compact.pack(d/"long",d/"rom-opening-extended.img",d/"work-long",tn)
            result=extend(d/"rom-opening-extended.img",d/"full",None,None,d/"demo",tn,
                          chinese=True,require_extended=True)
            self.assertEqual(result["member_digests"],
                             {k:hashlib.sha256(v).hexdigest() for k,v in (expected|later).items()})

    def test_originals_preserved(self):
        tn=Path(os.environ["GOW3_TOUCHNX"])
        sys.path.insert(0,str(tn))
        from tools import dmromfs
        with tempfile.TemporaryDirectory() as path:
            d=Path(path)
            start={"romfs/"+HORSE:b'h'*600000,"romfs/EXEC/UNCHANGED.TXT":b'base'}
            original=start|{"romfs/"+AMBIENT:b'x'*550000}
            def image(out,files):
                Path(dmromfs.write(compact.rows(files),str(out),lambda k,f:f.write(files[k]))).rename(out)
            image(d/"raw",start);image(d/"full",original)
            compact.pack(d/"raw",d/"base",d/"work",tn)
            scene=dict(seen_dodge_tutorial=True,stock_source_verified=True,sea_horse_anchor_line=3)
            trace="\n".join([f"DIAG ROMFS lookup /{HORSE}: found",f"DIAG ROMFS read {HORSE} offset=0 result=32 logical=600000",
                    f"DIAG ROMFS lookup /{AMBIENT}: found",f"DIAG ROMFS read {AMBIENT} offset=0 result=32 logical=550000"])
            result=extend(d/"base",d/"full",trace,scene,d/"out",tn)
            self.assertEqual((result["retained"],result["additions"]),(2,1))
            import hashlib
            self.assertEqual(result["member_digests"],{k:hashlib.sha256(v).hexdigest() for k,v in original.items()})
