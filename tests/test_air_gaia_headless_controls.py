import tempfile
import unittest
from pathlib import Path
from unittest import mock
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging"/"ios"))
import air_gaia_headless_controls as qa

class HeadlessControls(unittest.TestCase):
    def test_action_requires_exact_visual_sequence_and_load(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve()
            out=root/"capture43-gaia-headless-test"
            out.mkdir()
            (out/"headless-control-ready.json").write_text("{}")
            log=out/"play.log"
            log.touch()
            def picture(i):
                with log.open("a") as f:f.write(f"AIR_GAIA_PREVIEW id={i} frame={i*100} diagnostic_only=1\n")
                (out/f"gaia-observe-{i:02}.png").touch()
            with mock.patch.object(qa,"stage_dirs",return_value=(root,root/"_build")):
                qa.issue(out,"preview")
                with self.assertRaises(FileExistsError):qa.issue(out,"preview")
                with self.assertRaises(ValueError):qa.issue(out,"skip-credits",1)
                for i,op in enumerate(qa.ORDER[:-1],1):
                    picture(i)
                    if i>1:
                        with self.assertRaises(ValueError):qa.issue(out,op,i-1)
                    qa.issue(out,op,i)
                    self.assertEqual((out/"pad.txt").read_text(),qa.PAD[op]+"\n")
                    (out/"pad.txt").unlink()
                picture(4)
                with self.assertRaises(ValueError):qa.issue(out,"capture-scene",4)
                with log.open("a") as f:f.write(qa.CHECKPOINT+"\n")
                qa.issue(out,"capture-scene",4)
                self.assertTrue((out/"gaia-fit43-after-scene.request").is_file())
                self.assertFalse((out/"pad.txt").exists())

if __name__=="__main__":
    unittest.main()
