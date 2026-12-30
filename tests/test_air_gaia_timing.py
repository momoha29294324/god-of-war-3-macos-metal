import sys
from pathlib import Path
import threading
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"packaging"/"ios"))
from air_fit43_gaia_visible import observe_line, observe_log

class GaiaTiming(unittest.TestCase):
    def test_exact_lines_no_loading_substitution(self):
        host, obs = {}, {}
        lines = [
            b"AIR_GAIA_TIMING stage=main_entry ns=10",
            b"AIR_GAIA_TIMING stage=main_entry ns=11",
            b"AIR_GAIA_TIMING stage=invalid ns=12",
            b"Runtime: SaveDataDialog list (Load game): 1 entries shown",
            b"Runtime: SaveDataDialog list: chose AUTOSAVE",
            b"AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278527 complete=1",
            b"AIR_GAIA_CHECKPOINT source=existing-exact-inode positive_read_bytes=278528 complete=1",
            b"WAD_STATS: WAD Pos050               alloc  48234496 bytes  46.0 mb",
            b"WAD_STATS: WAD Pos050               fSize 341946576 bytes 326.1 mb",
            b"AIR_FIT43_PNG source_frame=4000 gaia_load_anchor=3300 exact_fit=0",
            b"AIR_FIT43_PNG source_frame=4001 gaia_load_anchor=3300 exact_fit=1",
        ]
        for seq,line in enumerate(lines):
            observe_line(line,host,obs,seq)
        self.assertEqual(host,{"main_entry":10})
        self.assertEqual(obs,{"load_selected":4,"checkpoint_read":6,"pos050_size_observed":8,"first_verified_fit_png":10})

    def test_regular_file_buffers_and_cap_end(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/"transcript"
            f.write_bytes(b"a"*4097+b"AIR_GAIA_TIMING stage=main_entry ns=1\n"
                          b"AIR_GAIA_TIMING stage=mount_begin ns=2\n"
                          b"AIR_GAIA_TIMING stage=screen_ready ns=3")
            ended=threading.Event(); ended.set()
            host,obs={},{}
            observe_log(f,ended,host,obs)
            self.assertEqual(host,{"mount_begin":2})
            self.assertEqual(obs,{})

if __name__=="__main__":
    unittest.main()
