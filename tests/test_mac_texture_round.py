# SPDX-License-Identifier: GPL-2.0-or-later
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from mac_texture_round import checkout, record, sequence
from mac_texture_display_gate import reasons


class Round(unittest.TestCase):
    def test_sequence(self):
        self.assertEqual([m for m,_ in sequence()],["fixed","legacy","exact-color","exact-color","legacy","fixed",
                                                    "exact-color","legacy","legacy","exact-color","fixed"])
        self.assertEqual(len(set(n for _,n in sequence())),11)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"manifest";record(p,1)
            with self.assertRaises(FileExistsError): record(p,2)
            self.assertEqual(p.read_text().strip(),"1")

    def test_checkout(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t).resolve()
            subprocess.run(["git","init","-q",r],check=True)
            subprocess.run(["git","-C",r,"-c","user.name=test","-c","user.email=t@example.invalid","commit","--allow-empty","-qm","t"],check=True)
            sha=subprocess.check_output(["git","-C",r,"rev-parse","HEAD"],text=True).strip()
            checkout(r,sha)
            with self.assertRaises(ValueError): checkout(r,sha[:8])
            (r/"untracked").touch()
            with self.assertRaises(ValueError): checkout(r,sha)

    def test_virtual_or_unattributed(self):
        self.assertTrue(reasons({"display":{"presented_per_second":60}} ,65,60,"f"*64))
        self.assertTrue(reasons({},1,30,"f"*64))


if __name__ == "__main__":
    unittest.main()
