"""Exercise the real serial PM4 stop path and per-launch Darwin log on ARM64."""
from pathlib import Path
from itertools import product
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
import unittest


TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
IOS = ROOT / "packaging/ios"


class GnmStopLog(unittest.TestCase):
    def test_host_static_failure_labels_have_unique_stable_codes(self):
        reasons = (IOS / "GnmStopReasons.inc").read_text()
        pairs = re.findall(r'^G3_GNM_REASON\(([A-Z0-9_]+), "([^"]+)"\)$', reasons, re.M)
        codes, labels = map(set, zip(*pairs))
        self.assertEqual(len(codes), len(labels))
        self.assertEqual(len(codes), len(pairs))
        originals = "".join((IOS / name).read_text() for name in ("Submit.c", "CommandStream.cpp"))
        required = set(re.findall(r'"((?:GNM|Metal(?: 4)?) [^"\n]+)"', originals))
        required = {name for name in required if not re.search(r"[%=]", name)}
        self.assertEqual(required, labels)

    @unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                         "requires Darwin pthread QoS")
    def test_pm4_worker_order_and_synchronous_boundaries(self):
        with tempfile.TemporaryDirectory(prefix="g3-pm4-") as tmp:
            binary = Path(tmp) / "test"
            subprocess.run(["xcrun", "--sdk", "macosx", "clang", "-arch", "arm64", "-std=gnu11",
                            "-Wall", "-Wextra", "-Werror", "-O2", "-I", IOS, TESTS / "pm4_worker.c",
                            "-o", binary], check=True, timeout=30)
            subprocess.run([binary], check=True, timeout=10)

    @unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64",
                         "requires Apple Silicon and Darwin stdio")
    def test_live_default_app_sink_records_fatal_packet_and_preserves_privacy(self):
        cases = {
            "packet": "gnm-stop site=packet code=GNM_REGISTER_RANGE job=2 ibDepth=0 packetWord=1 opcode=0x69",
            "indirect": "gnm-stop site=packet code=GNM_REGISTER_RANGE job=2 ibDepth=1 packetWord=1 opcode=0x69",
            "walk": "gnm-stop site=walk code=GNM_TRUNCATED_DCB job=2 ibDepth=0 packetWord=1",
            "query": "gnm-stop site=query-finalize code=GNM_UNFINISHED_VISIBILITY_QUERY job=2",
            "submit": "gnm-stop site=submit code=METAL_4_SUBMISSION_COMPLETION job=2",
            "writeback": "gnm-stop site=writeback code=GNM_COMPLETION_WRITEBACK",
            "privacy": "gnm-stop site=packet code=UNKNOWN job=77",
            "exposure": None,
            **{f"exposure-{name}": ("gnm-stop site=packet code=GNM_PRIMITIVE_COUNT job=2 ibDepth=0 "
                                    f"packetWord={40 if name=='query' else 36} opcode=0x2d")
               for name in ("msaa", "stage", "gs", "depth", "streamout", "query")},
        }
        with tempfile.TemporaryDirectory(prefix="g3-gnm-stop-") as tmp:
            root = Path(tmp)
            compiler = ["xcrun", "--sdk", "macosx"]
            flags = ["-arch", "arm64", "-Wall", "-Wextra", "-Werror", "-DG3_MOBILE_TEST",
                     "-DGOW3_HOST_COMPONENT_TEST", "-I", IOS, "-I", ROOT / "src"]
            objects = []
            for filename in (TESTS / "ios_gnm_stop_log.c", IOS / "Submit.c", IOS / "CommandStream.cpp", IOS / "MobileLog.c"):
                cpp = filename.suffix == ".cpp"
                obj = root / (filename.stem + ".o")
                # Existing application source has optional arguments used only
                # by configurations not enabled in this host fixture.
                subprocess.run([*compiler, "clang++" if cpp else "clang",
                                "-std=c++17" if cpp else "-std=gnu11",
                                *flags, "-Wno-unused-parameter", "-c", filename, "-o", obj],
                               check=True, timeout=30)
                objects.append(obj)
            binary = root / "test"
            subprocess.run([*compiler, "clang++", *objects, "-o", binary], check=True, timeout=30)
            for dedicated, (case, expected) in product(("0", "1"), cases.items()):
                with self.subTest(case=case, dedicated=dedicated):
                    docs = root / f"{case}-{dedicated}"
                    docs.mkdir()
                    env = {**os.environ, "G3_METAL_STATS": "0", "G3_PM4_THREAD": dedicated}
                    child = subprocess.Popen([binary, docs, case], env=env)
                    try:
                        deadline = time.monotonic() + 3
                        text = ""
                        while time.monotonic() < deadline and child.poll() is None:
                            log = docs / "log.txt"
                            text = log.read_text() if log.exists() else ""
                            if "fixture stop observed" in text:
                                break
                            time.sleep(0.015)
                        self.assertIsNone(child.poll(), text)
                        self.assertEqual([line.split(" ", 1)[1] for line in text.splitlines()
                                          if " gnm-stop " in line], [expected] if expected else [])
                        self.assertNotIn("12345678", text)
                        self.assertNotIn("/private", text)
                        self.assertNotIn("token", text)
                        if case in {"packet", "indirect", "walk", "query", "submit"}:
                            self.assertIn("gnm-worker-stop reason=", text)
                            self.assertLess(text.index(expected), text.index("gnm-worker-stop reason="))
                    finally:
                        if child.poll() is None:
                            child.terminate()
                        child.wait(timeout=3)


if __name__ == "__main__":
    unittest.main()
