"""No game data required: host parity, pad acknowledgement and timing boundaries."""
import re
from pathlib import Path
import subprocess
import tempfile
import unittest
import mac_battle
ROOT = Path(__file__).resolve().parents[1]

class FirstBattle(unittest.TestCase):
    def test_schedule_matches_existing_macos_scenarios(self):
        header = (ROOT / 'packaging/ios/FirstBattleSchedule.h').read_text()
        for name, rows in [('intro', mac_battle.INTRO), ('prelude', mac_battle.PRELUDE), ('battle', mac_battle.BATTLE)]:
            body = re.search(r'g3_' + name + r'\[\] = \{(.*?)\};', header, re.S).group(1)
            actual = [tuple(int(x, 0) for x in raw.split(',')) for raw in re.findall(r'\{([^}]+)\}', body)]
            self.assertEqual(actual, [(n, int(button, 16), hold, x, y) for n, button, hold, x, y in rows])
    def test_first_combat_state_machine(self):
        with tempfile.TemporaryDirectory() as work:
            binary = Path(work) / 'check'
            subprocess.run(['cc', '-Wall', '-Werror', ROOT / 'tests/ios_first_battle.c',
                            ROOT / 'packaging/ios/FirstBattleReplay.c', '-o', binary], check=True)
            subprocess.run([binary], check=True)
