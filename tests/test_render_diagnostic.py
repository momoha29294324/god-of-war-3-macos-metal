# SPDX-License-Identifier: GPL-2.0-or-later
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RenderDiagnostic(unittest.TestCase):
    def test_shared_typed_report_and_explicit_probe_gate(self):
        ios = ROOT / "packaging" / "ios"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "render_diag"
            subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-pthread", "-I", str(ios),
                            str(ROOT / "tests/render_diagnostic.c"), str(ios / "RenderDiagnostic.c"),
                            "-o", str(exe)], check=True, timeout=30)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == "__main__":
    unittest.main()
